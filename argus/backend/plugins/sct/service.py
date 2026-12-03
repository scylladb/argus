import asyncio
import base64
from dataclasses import dataclass
import functools
import hashlib
import inspect
import itertools
from datetime import UTC, datetime
import logging
import math
import re
from time import time
from typing import TypedDict
from uuid import UUID
from xml.etree import ElementTree
from cassandra import DriverException, InvalidRequest
from cassandra.cluster import NoHostAvailable, Session
from cassandra.query import PreparedStatement
from cassandra.util import uuid_from_time
from coodie.batch import AsyncBatchQuery
from coodie.exceptions import DocumentNotFound

from argus.backend.models.github_issue import GithubIssue, IssueLink
from argus.backend.models.jira import JiraIssue
from argus.backend.models.release_summary import mark_release_summary_stale
from argus.backend.db import ScyllaCluster, await_all_pages
from argus.backend.error_handlers import APIException, DataValidationError
from argus.backend.models.web import ArgusEventTypes, ArgusTest, CriticalEventEmbeddings, ErrorEventEmbeddings, User
from argus.backend.models.argus_ai import SCTErrorEventEmbedding, SCTCriticalEventEmbedding
from argus.backend.plugins.sct.events.processor import QueuedEvent
from argus.backend.plugins.sct.testrun import (
    SPOT_TERMINATION_EVENT,
    SCTEvent,
    SCTEventSeverity,
    SCTJunitReports,
    SCTNemesis,
    SCTNemesisDescription,
    SCTPackage,
    SCTResource,
    SCTTestRun,
    SCTUnprocessedEvent,
    StressCommand,
    SubtestType,
)
from argus.common.sct_types import GeminiResultsRequest, PerformanceResultsRequest, RawEventPayload, ResourceUpdateRequest
from argus.backend.plugins.sct.udt import (
    CloudInstanceDetails,
    NodeDescription,
    PerformanceHDRHistogram,
)
from argus.backend.service.cost_rollup_service import CostRollupService
from argus.backend.service.event_service import EventService
from argus.backend.util.common import chunk, gather_limited, select_rows
from argus.common.enums import NemesisStatus, ResourceState, TestStatus
from argus.common.utils import clamp_ts_to_milliseconds

LOGGER = logging.getLogger(__name__)
MAX_SIMILARS = 20
CONDITIONAL_WRITE_ATTEMPTS = 5


SEARCH_MAX_TERMS = 256
SEARCH_COLUMNS = ("run_id", "severity", "ts", "event_id", "event_type", "message", "duplicate_id")
SEARCH_RUN_COLUMNS = ("id", "test_id", "build_id", "build_number", "status", "start_time", "scylla_version")


class SCTServiceException(Exception):
    pass


def query_words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def fulltext_query(query: str, phrase: bool) -> str:
    """Turn free text into a full-text query made of its lowercased words."""
    terms = query_words(query)
    if not terms:
        raise DataValidationError("The query holds no word to search for")
    if phrase:
        return f'"{" ".join(terms)}"'
    return " ".join(list(dict.fromkeys(terms))[:SEARCH_MAX_TERMS])


def word_match(terms: list[str], message: str) -> dict:
    words = set(query_words(message))
    return {"words": sum(term in words for term in terms), "of": len(terms)}


@functools.cache
def search_statement(session: Session) -> PreparedStatement:
    table = f"{SCTEvent._get_keyspace()}.{SCTEvent.table_name()}"
    return session.prepare(
        f"SELECT {', '.join(SEARCH_COLUMNS)} FROM {table} "
        "WHERE BM25(message, ?) > 0 ORDER BY BM25(message, ?) LIMIT ?"
    )


async def search_run_summaries(run_ids: list[UUID]) -> dict[UUID, dict]:
    found = await gather_limited(select_rows(SCTTestRun.find(id=run_id), *SEARCH_RUN_COLUMNS) for run_id in run_ids)
    runs = {rows[0]["id"]: rows[0] for rows in found if rows}
    test_names = {}
    for batch in chunk({run["test_id"] for run in runs.values()}):
        test_names.update({test.id: test.name for test in await ArgusTest.find(id__in=batch).only("id", "name").all()})
    return {
        run_id: {
            "run_id": run_id,
            "test_id": run["test_id"],
            "test_name": test_names.get(run["test_id"]),
            "status": run["status"],
            "build_id": run["build_id"],
            "build_number": run["build_number"],
            "start_time": run["start_time"],
            "scylla_version": run["scylla_version"],
        }
        for run_id, run in runs.items()
    }


@dataclass(init=True, repr=True)
class NemesisSubmissionRequest:
    name: str
    class_name: str
    start_time: int
    node_name: str
    node_ip: str
    node_shards: int
    description: str | None = None


@dataclass(init=True, repr=True)
class NemesisFinalizationRequest:
    name: str
    start_time: int
    status: str
    message: str


@dataclass(init=True, repr=True)
class EventSubmissionRequest:
    severity: str
    total_events: int
    messages: list[str]


@dataclass(init=True, repr=True)
class EventSubmitRequest:
    run_id: str
    severity: str
    ts: float
    message: str
    event_type: str
    received_timestamp: str | None = None
    nemesis_name: str | None = None
    duration: float | None = None
    node: str | None = None
    target_node: str | None = None
    known_issue: str | None = None
    nemesis_status: str | None = None


class CoredumpLink(TypedDict):
    log_name: str
    log_link: str


class SCTService:

    @staticmethod
    async def submit_packages(run_id: UUID, packages: list[dict]) -> str:
        try:
            run: SCTTestRun = await SCTTestRun.get(id=run_id)
        except DocumentNotFound as exception:
            LOGGER.error("Run %s not found for SCTTestRun", run_id)
            raise SCTServiceException("Run not found", run_id) from exception
        submitted = [SCTPackage(**package_dict, run_id=run_id) for package_dict in packages]
        batch = AsyncBatchQuery(logged=False)
        for package in {package.name: package for package in submitted}.values():
            await package.save(batch=batch)
        await batch.execute()

        targets = [package for package in submitted if "target" in package.name]
        for package in targets:
            SCTService.process_target_version(run, package)
        if targets:
            await run.update(version_source=run.version_source, scylla_version=run.scylla_version)
            await run.index_version()
            await mark_release_summary_stale(run.release_id)
        return "added"

    @staticmethod
    async def get_packages(run_id: UUID) -> list[SCTPackage]:
        return await SCTPackage.find(run_id=run_id).all()

    @staticmethod
    def process_target_version(run: SCTTestRun, package: SCTPackage):
        if run.version_source and "upgrade-target" in run.version_source and package.name == "scylla-server-target":
            return
        run.version_source = package.name
        run.scylla_version = package.version

    @staticmethod
    async def set_sct_runner(run_id: UUID, public_ip: str, private_ip: str, region: str, backend: str, name: str = None):
        try:
            run: SCTTestRun = await SCTTestRun.get(id=run_id)
            details = CloudInstanceDetails(
                public_ip=public_ip,
                private_ip=private_ip,
                provider=backend,
                region=region,
            )
            run.sct_runner_host = details
            await run.save()
            resource_name = name or "sct-runner"
            if not await SCTResource.find(run_id=run_id, name=resource_name).count():
                await SCTResource.create(
                    run_id=run_id,
                    name=resource_name,
                    resource_type="sct-runner",
                    instance_info=details,
                )
        except DocumentNotFound as exception:
            LOGGER.error("Run %s not found for SCTTestRun", run_id)
            raise SCTServiceException("Run not found", run_id) from exception

        return "updated"

    @staticmethod
    async def submit_screenshots(run_id: UUID, screenshot_links: list[str]) -> str:
        try:
            run: SCTTestRun = await SCTTestRun.get(id=run_id)
            for link in screenshot_links:
                if link not in run.screenshots:
                    run.add_screenshot(link)
            await run.save()
        except DocumentNotFound as exception:
            LOGGER.error("Run %s not found for SCTTestRun", run_id)
            raise SCTServiceException("Run not found", run_id) from exception

        return "submitted"

    @staticmethod
    async def submit_gemini_results(run_id: UUID, gemini_data: GeminiResultsRequest, user: User) -> str:
        try:
            run: SCTTestRun = await SCTTestRun.get(id=run_id)
            run.subtest_name = SubtestType.GEMINI.value
            run.oracle_nodes_count = gemini_data.get("oracle_nodes_count")
            run.oracle_node_ami_id = gemini_data.get("oracle_node_ami_id")
            run.oracle_node_instance_type = gemini_data.get(
                "oracle_node_instance_type")
            run.oracle_node_scylla_version = gemini_data.get(
                "oracle_node_scylla_version")
            run.gemini_command = gemini_data.get("gemini_command")
            run.gemini_version = gemini_data.get("gemini_version")
            run.gemini_status = gemini_data.get("gemini_status")
            run.gemini_seed = str(gemini_data.get("gemini_seed"))
            run.gemini_write_ops = gemini_data.get("gemini_write_ops")
            run.gemini_write_errors = gemini_data.get("gemini_write_errors")
            run.gemini_read_ops = gemini_data.get("gemini_read_ops")
            run.gemini_read_errors = gemini_data.get("gemini_read_errors")
            await run.save()

            if run.gemini_status != "PASSED":
                run.status = TestStatus.FAILED.value
                await EventService.create_run_event(kind=ArgusEventTypes.TestRunStatusChanged, body={
                    "message": "[{username}] Setting run status to {status} due to Gemini reporting following status: {gemini_status}",
                    "username": user.username,
                    "status": TestStatus.FAILED.value,
                    "gemini_status": run.gemini_status,
                }, user_id=user.id, run_id=run_id, release_id=run.release_id, test_id=run.test_id)
                await run.save()
                await mark_release_summary_stale(run.release_id)
        except DocumentNotFound as exception:
            LOGGER.error("Run %s not found for SCTTestRun", run_id)
            raise SCTServiceException("Run not found", run_id) from exception

        return "submitted"

    @staticmethod
    async def submit_performance_results(run_id: UUID, performance_results: PerformanceResultsRequest, user: User):
        try:
            run: SCTTestRun = await SCTTestRun.get(id=run_id)
            run.subtest_name = SubtestType.PERFORMANCE.value
            run.perf_op_rate_average = performance_results.get(
                "perf_op_rate_average")
            run.perf_op_rate_total = performance_results.get(
                "perf_op_rate_total")
            run.perf_avg_latency_99th = performance_results.get(
                "perf_avg_latency_99th")
            run.perf_avg_latency_mean = performance_results.get(
                "perf_avg_latency_mean")
            run.perf_total_errors = performance_results.get(
                "perf_total_errors")
            run.stress_cmd = performance_results.get("stress_cmd")
            run.test_name = performance_results.get("test_name")
            await run.save()

            is_latency_test = "latency" in run.test_name
            threshold_negative = -10

            def cmp(lhs, rhs):
                delta = rhs - lhs
                change = int(math.fabs(delta) * 100 / rhs)
                return change if delta >= 0 else change * -1

            previous_runs = await SCTTestRun.get_perf_results_for_test_name(
                run.build_id, run.start_time, run.test_name)
            metrics_to_check = ["perf_avg_latency_99th",
                                "perf_avg_latency_mean"] if is_latency_test else ["perf_op_rate_total"]

            older_runs_by_version = {}
            for prev_run in previous_runs:
                if not older_runs_by_version.get(prev_run["scylla_version"]):
                    older_runs_by_version[prev_run["scylla_version"]] = []
                older_runs_by_version[prev_run["scylla_version"]].append(
                    prev_run)

            regression_found = False
            regression_info = {
                "version": None,
                "delta": None,
                "id": None,
                "metric": None,
                "job_url": None,
                "build_number": None,
            }

            if performance_results["histograms"]:
                for histogram in performance_results["histograms"]:
                    run.histograms = {k: PerformanceHDRHistogram(
                        **v) for k, v in histogram.items()}

            for version, runs in older_runs_by_version.items():
                for metric in metrics_to_check:
                    best_run = sorted(runs, reverse=(
                        not is_latency_test), key=lambda v: v[metric])[0]
                    last_run = runs[0]

                    metric_to_best = cmp(getattr(run, metric), best_run[metric])
                    metric_to_last = cmp(getattr(run, metric), last_run[metric])
                    if metric_to_last < threshold_negative:
                        regression_found = True
                        regression_info["metric"] = metric
                        regression_info["version"] = version
                        regression_info["job_url"] = last_run["build_job_url"]
                        regression_info["id"] = str(last_run["id"])
                        regression_info["delta"] = metric_to_last
                        regression_info["build_number"] = last_run["build_number"]
                        break

                    if metric_to_best < threshold_negative:
                        regression_found = True
                        regression_info["metric"] = metric
                        regression_info["version"] = version
                        regression_info["job_url"] = best_run["build_job_url"]
                        regression_info["id"] = str(best_run["id"])
                        regression_info["delta"] = metric_to_best
                        regression_info["build_number"] = best_run["build_number"]
                        break

                if regression_found:
                    break

            if regression_found:
                run.status = TestStatus.FAILED.value
                await run.save()
                await mark_release_summary_stale(run.release_id)
                await EventService.create_run_event(kind=ArgusEventTypes.TestRunStatusChanged, body={
                    "message": "[{username}] Setting run status to {status} due to performance metric '{metric}' falling "
                    "below allowed threshold ({threshold_negative}): {delta}% compared to "
                    "<a href='/test/{test_id}/runs?additionalRuns[]={base_run_id}&additionalRuns[]={previous_run_id}'>This {version} (#{build_number}) run</a>",
                    "username": user.username,
                    "status": TestStatus.FAILED.value,
                    "metric": regression_info["metric"],
                    "threshold_negative": threshold_negative,
                    "delta": regression_info["delta"],
                    "test_id": str(run.test_id),
                    "base_run_id": str(run.id),
                    "previous_run_id": regression_info["id"],
                    "version": regression_info["version"],
                    "build_number": regression_info["build_number"]
                }, user_id=user.id, run_id=run_id, release_id=run.release_id, test_id=run.test_id)
            else:
                # NOTE: This will override status set by SCT Events.
                run.status = TestStatus.PASSED.value
                await run.save()
                await mark_release_summary_stale(run.release_id)

        except DocumentNotFound as exception:
            LOGGER.error("Run %s not found for SCTTestRun", run_id)
            raise SCTServiceException("Run not found", run_id) from exception

        return "submitted"

    @staticmethod
    async def get_performance_history_for_test(run_id: UUID):
        try:
            run: SCTTestRun = await SCTTestRun.get(id=run_id)
            rows = await run.get_perf_results_for_test_name(
                build_id=run.build_id, start_time=run.start_time, test_name=run.test_name)
            return await SCTTestRun.with_packages(rows)
        except DocumentNotFound as exception:
            LOGGER.error("Run %s not found for SCTTestRun", run_id)
            raise SCTServiceException("Run not found", run_id) from exception

    @staticmethod
    async def get_resources(run_id: UUID):
        return await SCTResource.find(run_id=run_id).all()

    @staticmethod
    async def get_resource(run_id: UUID, name: str):
        return await SCTResource.get(run_id=run_id, name=name)

    @staticmethod
    async def create_resource(run_id: UUID, resource_details: dict) -> str:
        instance_details = CloudInstanceDetails(
            **resource_details.pop("instance_details"))
        resource_name = resource_details.get("name")
        try:
            run: SCTTestRun = await SCTTestRun.get(id=run_id)
            if not await SCTResource.find(run_id=run_id, name=resource_name).count():
                await SCTResource.create(
                    run_id=run_id,
                    name=resource_name,
                    state=resource_details.get(
                        "state", ResourceState.RUNNING.value),
                    resource_type=resource_details.get("resource_type"),
                    instance_info=instance_details,
                )
                if await run.sync_db_node_setup_from_resources():
                    await run.save()
        except DocumentNotFound as exception:
            LOGGER.error("Run %s not found for SCTTestRun", run_id)
            raise SCTServiceException("Run not found", run_id) from exception

        return "created"

    @staticmethod
    async def update_resource_shards(run_id: UUID, resource_name: str, new_shards: int) -> str:
        try:
            resource = await SCTResource.get(run_id=run_id, name=resource_name)
            info = resource.instance_info.model_copy() if resource.instance_info else CloudInstanceDetails()
            info.shards_amount = new_shards
            resource.instance_info = info
            await resource.save()
        except DocumentNotFound as exception:
            LOGGER.error("Resource %s not found in run %s",
                         resource_name, run_id)
            raise SCTServiceException(
                "Resource not found", resource_name) from exception

        return "updated"

    @staticmethod
    async def update_resource(run_id: UUID, resource_name: str, update_data: ResourceUpdateRequest) -> str:
        try:
            fields_updated = {}
            resource = await SCTResource.get(run_id=run_id, name=resource_name)
            instance_info = update_data.pop("instance_info", None)
            resource.state = ResourceState(
                update_data.get("state", resource.state)).value
            if instance_info:
                resource_instance_info = (resource.instance_info.model_copy()
                                          if resource.instance_info else CloudInstanceDetails())
                for k, v in instance_info.items():
                    if k in CloudInstanceDetails.model_fields:
                        setattr(resource_instance_info, k, v)
                        fields_updated[k] = v
                await resource.update(instance_info=resource_instance_info)
            await resource.save()
        except DocumentNotFound as exception:
            LOGGER.error("Resource %s not found in run %s",
                         resource_name, run_id)
            raise SCTServiceException(
                "Resource not found", resource_name) from exception

        return {
            "state": "updated",
            "fields": fields_updated
        }

    @staticmethod
    async def terminate_resource(run_id: UUID, resource_name: str, reason: str) -> str:
        try:
            if "sct-runner" in resource_name:  # FIXME: Temp solution until sct-runner name is propagated on submit
                resources = await SCTResource.find(run_id=run_id).all()
                resource = next(
                    res for res in resources if "sct-runner" in res.name)
            else:
                resource = await SCTResource.get(
                    run_id=run_id, name=resource_name)
            info = resource.instance_info.model_copy() if resource.instance_info else CloudInstanceDetails()
            info.termination_reason = reason
            info.termination_time = int(time())
            resource.state = ResourceState.TERMINATED.value
            await resource.update(instance_info=info)
            await resource.save()
        except (StopIteration, DocumentNotFound) as exception:
            LOGGER.error("Resource %s not found in run %s",
                         resource_name, run_id)
            raise SCTServiceException(
                "Resource not found", resource_name) from exception

        return "terminated"

    @staticmethod
    async def get_nemesis(run_id: UUID) -> list[dict]:
        return await SCTNemesis.with_descriptions(await SCTNemesis.find(run_id=run_id).all())

    @staticmethod
    async def store_nemesis_description(raw: str | None) -> str | None:
        if not raw:
            return None
        text = inspect.cleandoc(raw).strip()
        if not text:
            return None
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        await SCTNemesisDescription(digest=digest, description=text).save()
        return digest

    @staticmethod
    async def _add_nemesis_stat(run: SCTTestRun, key: str) -> None:
        for _ in range(CONDITIONAL_WRITE_ATTEMPTS):
            stored = dict(run.nemesis_stats or {})
            counted = {**stored, key: stored.get(key, 0) + 1}
            # An empty map reads back as null, so the condition compares against null.
            result = await run.update(if_conditions={"nemesis_stats": stored or None}, nemesis_stats=counted)
            if result.applied:
                return
            LOGGER.info("Run %s nemesis stats changed during the update, retrying", run.id)
            run = await SCTTestRun.get(id=run.id)
        raise SCTServiceException("Concurrent nemesis updates did not settle", str(run.id))

    @staticmethod
    async def submit_nemesis(run_id: UUID, nemesis_details: dict) -> str:
        nem_req = NemesisSubmissionRequest(**nemesis_details)
        node_desc = NodeDescription(
            name=nem_req.node_name, ip=nem_req.node_ip, shards=nem_req.node_shards)
        nemesis_info = SCTNemesis(
            run_id=run_id,
            start_time=int(nem_req.start_time),
            class_name=nem_req.class_name,
            name=nem_req.name,
            end_time=0,
            duration=0,
            stack_trace="",
            status=NemesisStatus.RUNNING.value,
            target_node=node_desc,
        )
        duplicate = await SCTNemesis.find(
            run_id=run_id, start_time=nemesis_info.start_time, name=nemesis_info.name).first()
        if duplicate is not None:
            return "created"
        try:
            run: SCTTestRun = await SCTTestRun.get(id=run_id)
            nemesis_info.description_digest = await SCTService.store_nemesis_description(nem_req.description)
            await nemesis_info.save()
            await SCTService._add_nemesis_stat(run, "total")
        except DocumentNotFound as exception:
            LOGGER.error("Run %s not found for SCTTestRun", run_id)
            raise SCTServiceException("Run not found", run_id) from exception

        return "created"

    @staticmethod
    async def finalize_nemesis(run_id: UUID, nemesis_details: dict) -> str:
        nem_req = NemesisFinalizationRequest(**nemesis_details)
        try:
            run: SCTTestRun = await SCTTestRun.get(id=run_id)
        except DocumentNotFound as exception:
            LOGGER.error("Run %s not found for SCTTestRun", run_id)
            raise SCTServiceException("Run not found", run_id) from exception
        try:
            nemesis = await SCTNemesis.get(run_id=run_id, start_time=int(nem_req.start_time), name=nem_req.name)
        except DocumentNotFound as exception:
            LOGGER.error("Nemesis %s (%s) not found for run %s",
                         nem_req.name, nem_req.start_time, run_id)
            raise SCTServiceException(
                "Nemesis not found", (nem_req.name, nem_req.start_time)) from exception
        # Idempotency (e.g. the same replay archive uploaded twice): once a
        # nemesis is finalized its status leaves RUNNING. Re-finalizing would
        # re-increment ``nemesis_stats`` and recompute end_time/duration, so
        # skip when it is already in a terminal state.
        if nemesis.status != NemesisStatus.RUNNING.value:
            return "updated"
        nemesis.status = NemesisStatus(nem_req.status).value
        nemesis.stack_trace = nem_req.message
        nemesis.end_time = int(time())
        nemesis.duration = nemesis.end_time - nemesis.start_time
        await nemesis.save()
        await SCTService._add_nemesis_stat(run, NemesisStatus(nem_req.status).value)

        return "updated"

    @classmethod
    async def submit_events(
        cls, run_id: UUID, raw_events: list[RawEventPayload]
    ) -> tuple[list[QueuedEvent], Exception | None]:
        async def submit_one(raw_event: RawEventPayload) -> tuple[CoredumpLink | None, QueuedEvent | None] | Exception:
            try:
                return await cls.submit_event(run_id=run_id, raw_event=raw_event)
            except Exception as exc:  # noqa: BLE001 - re-raised below once the stored links are written
                return exc

        outcomes = await gather_limited(submit_one(raw_event) for raw_event in raw_events)
        failures = [outcome for outcome in outcomes if isinstance(outcome, Exception)]
        submitted = [outcome for outcome in outcomes if not isinstance(outcome, Exception)]
        coredump_links = [link for link, _ in submitted if link]
        if coredump_links:
            try:
                run: SCTTestRun = await SCTTestRun.get(id=run_id)
                await run.submit_logs(coredump_links)
                await run.save()
            except Exception:
                LOGGER.warning("Unable to attach coredump links to run %s.", run_id, exc_info=True)
        return [queued for _, queued in submitted if queued], failures[0] if failures else None

    @classmethod
    async def submit_event(
        cls, run_id: UUID, raw_event: RawEventPayload
    ) -> tuple[CoredumpLink | None, QueuedEvent | None]:
        req = EventSubmitRequest(**raw_event)

        event = SCTEvent.model_construct()
        event.run_id = run_id
        event.severity = SCTEventSeverity(req.severity.upper()).value
        event.ts = datetime.fromtimestamp(req.ts, tz=UTC)
        event.message = req.message
        event.event_type = req.event_type

        # DB related events
        event.node = req.node
        if req.received_timestamp:
            event.received_timestamp = datetime.fromisoformat(
                req.received_timestamp)

        # Nemesis related events
        event.nemesis_name = req.nemesis_name
        event.nemesis_status = req.nemesis_status
        event.target_node = req.target_node
        event.duration = req.duration

        event.known_issue = req.known_issue

        await event.save()
        coredump_link = None
        try:
            if event.event_type.lower() == "coredumpevent":
                coredump_link = cls.create_coredump_link(event.message, event.ts)
        except Exception:
            LOGGER.warning(
                "Unable to parse event for coredump links.", exc_info=True)
        if (event.event_type or "").lower() == SPOT_TERMINATION_EVENT:
            await cls._refresh_cost_rollup(run_id)
        if event.severity not in (SCTEventSeverity.ERROR.value, SCTEventSeverity.CRITICAL.value):
            return coredump_link, None
        try:
            unprocessed_event = SCTUnprocessedEvent.model_construct()
            unprocessed_event.run_id = event.run_id
            unprocessed_event.severity = event.severity
            unprocessed_event.ts = event.ts
            unprocessed_event.queued_at = datetime.now(tz=UTC)
            await unprocessed_event.save()
            LOGGER.debug(f"Added event to unprocessed queue: run_id={
                         run_id}, severity={event.severity}, ts={event.ts}")
        except Exception as e:
            LOGGER.error(f"Failed to add event to unprocessed queue: {
                         e}", exc_info=True)

        return coredump_link, QueuedEvent(run_id=event.run_id, severity=event.severity, ts=event.ts)

    @staticmethod
    async def get_events(run_id: UUID, limit: int, severities: list[str], before: str | None,
                         after: str | None = None) -> list[dict]:
        before_dt = datetime.fromtimestamp(
            int(before), tz=UTC) if before else None
        after_dt = datetime.fromtimestamp(
            int(after), tz=UTC) if after else None

        return await SCTTestRun.get_events_limited(
            run_id=run_id, before=before_dt, after=after_dt, severities=severities, per_partition_limit=limit)

    @staticmethod
    async def count_events_by_severity(run_id: UUID, severity: SCTEventSeverity) -> int:
        return await SCTEvent.find(run_id=run_id, severity=SCTEventSeverity(severity).value).count()

    @staticmethod
    async def _refresh_cost_rollup(run_id: UUID) -> None:
        try:
            run = await SCTTestRun.find(id=run_id).only(*SCTTestRun.cost_rollup_columns()).first()
            if not run:
                LOGGER.warning("Spot termination event for unknown run %s", run_id)
                return
            await CostRollupService().refresh(run)
        except (DriverException, NoHostAvailable):
            LOGGER.exception("Could not refresh the cost rollup of run %s, the event is stored", run_id)

    @staticmethod
    def create_coredump_link(event_message: str, event_ts: datetime | None = None) -> CoredumpLink | None:
        core_pattern = r"corefile_url=(?P<url>.+)$"
        ts_pattern = r"^(?P<ts>\d{4}-\d{2}-\d{2} ([\d:]*)\.\d{3})"
        node_name_pattern = r"node=(?P<name>.+)$"
        core_url_match = re.search(core_pattern, event_message, re.MULTILINE)
        node_name_match = re.search(
            node_name_pattern, event_message, re.MULTILINE)
        ts_match = re.search(ts_pattern, event_message)
        timestamp = datetime.now(UTC)
        if core_url_match:
            url = core_url_match.group("url")
            ext = url.rsplit(".", maxsplit=1)[-1]
            # Default to .zst if URL doesn't conform
            ext = ext if len(ext) <= 5 else "zst"
            timestamp_component = ""
            if event_ts:
                timestamp_component = event_ts.strftime("-%Y-%m-%d_%H-%M-%S")
            elif ts_match:
                try:
                    timestamp = datetime.fromisoformat(ts_match.group("ts"))
                    timestamp_component = timestamp.strftime(
                        "-%Y-%m-%d_%H-%M-%S")
                except ValueError:
                    pass
            else:
                timestamp_component = timestamp.strftime("-%Y-%m-%d_%H-%M-%S")
            node_name = (
                node_name_match.group("name")
                if node_name_match
                else f"unknown-node-{uuid_from_time(event_ts or timestamp, node=1000, clock_seq=128)}"
            )
            split_name = node_name.split(" ")
            node_name = split_name[1] if len(split_name) >= 2 else node_name
            log_link = {
                "log_name": f"core.scylla-{node_name}{timestamp_component}.{ext}",
                "log_link": url
            }
            return log_link
        return None

    @staticmethod
    async def get_similar_events(run_id: UUID) -> list[dict]:
        """Get similar events for each event in a test run

        Args:
            run_id: The test run ID to get similar events for

        Returns:
            List of dictionaries containing event_index, severity and similars_set for each event
        """
        error_embeddings = await ErrorEventEmbeddings.find(run_id=run_id).only(
            "event_index", "similars_map", "duplicates_list").all()
        critical_embeddings = await CriticalEventEmbeddings.find(run_id=run_id).only(
            "event_index", "similars_map", "duplicates_list").all()

        result = []
        # Process ERROR embeddings
        for embedding in error_embeddings:
            result.append(
                {
                    "event_index": embedding.event_index,
                    "severity": "ERROR",
                    "similars_set": [str(similar_run_id) for similar_run_id in embedding.similars_map],
                    "duplicates_list": list(embedding.duplicates_list) if embedding.duplicates_list is not None else [],
                }
            )

        # Process CRITICAL embeddings
        for embedding in critical_embeddings:
            result.append(
                {
                    "event_index": embedding.event_index,
                    "severity": "CRITICAL",
                    "similars_set": [str(similar_run_id) for similar_run_id in embedding.similars_map],
                    "duplicates_list": list(embedding.duplicates_list) if embedding.duplicates_list is not None else [],
                }
            )

        return result

    @staticmethod
    async def get_similar_events_realtime(run_id: UUID, severity: str, ts: str, limit: int = 100) -> list[dict]:
        """Get similar events for a specific event using real-time vector search
        Fetching more than we show to account for possible duplicates and the event itself.

        Args:
            run_id: The test run ID
            severity: Event severity (ERROR or CRITICAL)
            ts: Event timestamp (ISO format string)
            limit: Maximum number of similar events to return (default: 50)
        Returns:
            List of similar events with their details and similarity scores
        """
        try:
            # Convert timestamp to datetime if needed
            event_ts = datetime.fromisoformat(ts)
            event: SCTEvent = await SCTEvent.get(
                run_id=run_id, severity=severity, ts=event_ts)
            if event.duplicate_id:
                real_event: SCTEvent = await SCTEvent.get(
                    event_id=event.duplicate_id)
                run_id = real_event.run_id
                severity = real_event.severity
                event_ts = real_event.ts

            # Get the embedding for the query event
            if severity == "ERROR":
                embedding_model = SCTErrorEventEmbedding
            elif severity == "CRITICAL":
                embedding_model = SCTCriticalEventEmbedding
            else:
                raise SCTServiceException(
                    f"Unsupported severity for similarity search: {severity}")

            # Fetch the embedding for the query event
            query_embedding_result = await embedding_model.find(run_id=run_id, ts=event_ts).first()

            if not query_embedding_result:
                LOGGER.warning(f"No embedding found for event: run_id={
                               run_id}, severity={severity}, ts={event_ts}")
                return []

            result_rows = await (
                embedding_model.find()
                .order_by_ann("embedding", query_embedding_result.embedding)
                .limit(limit + 1)
                .only("run_id", "ts")
                .all()
            )

            similar_events = []
            visited_run_ids = {str(run_id)}  # Skip current run_id
            for row in result_rows:
                if str(row.run_id) in visited_run_ids:
                    continue

                similar_events.append({
                    "run_id": str(row.run_id),
                    "severity": severity,
                    "ts": row.ts,
                })
                visited_run_ids.add(str(row.run_id))

            return similar_events

        except Exception as e:
            LOGGER.error(f"Error fetching similar events: {e}", exc_info=True)
            raise SCTServiceException(
                f"Failed to fetch similar events: {str(e)}")

    @staticmethod
    async def search_events(query: str, phrase: bool = False, limit: int = 200) -> dict:
        search = fulltext_query(query, phrase)
        session = ScyllaCluster.get().session
        try:
            rows = await await_all_pages(session.execute_async(search_statement(session), (search, search, limit)))
        except InvalidRequest as exc:
            if "still being constructed" in str(exc):
                raise APIException("The event search index is still being built") from exc
            raise SCTServiceException(f"Failed to search events: {exc}") from exc
        terms = list(dict.fromkeys(query_words(query)))[:SEARCH_MAX_TERMS]
        events_by_run: dict[UUID, list[dict]] = {}
        for row in rows:
            events_by_run.setdefault(row["run_id"], []).append({**row, "match": word_match(terms, row["message"])})
        runs = await search_run_summaries(list(events_by_run))
        return {
            "runs": [
                {"run": runs[run_id], "events": events}
                for run_id, events in events_by_run.items()
                if run_id in runs
            ]
        }

    @staticmethod
    async def get_similar_runs_info(run_ids: list[UUID]):
        """Get build IDs and issues for a list of run IDs

        Args:
            run_ids: List of run IDs to fetch information for

        Returns:
            Dictionary mapping run IDs to their information (build_id, start_time, and issues)
        """
        result = {}

        async def fetch_run(run_id: UUID, label: str) -> SCTTestRun | None:
            try:
                return await SCTTestRun.get(id=run_id)
            except Exception as e:
                LOGGER.debug(f"Failed to fetch {label} {run_id}: {str(e)}")
                return None

        # Step 1: Get issue links for all run_ids in batches
        all_issue_links = {}

        link_chunks = await asyncio.gather(*(
            IssueLink.find(run_id__in=batch_run_ids).all()
            for batch_run_ids in chunk(run_ids)
        ))
        for link in itertools.chain.from_iterable(link_chunks):
            all_issue_links.setdefault(link.run_id, []).append(link)

        # Step 2: Fetch all unique issue details and the test runs that have issue links (limiting to MAX_SIMILARS runs)
        all_issue_ids = list(dict.fromkeys(link.issue_id for links in all_issue_links.values() for link in links))
        runs_with_issues = list(all_issue_links.keys())

        issue_chunks = list(chunk(all_issue_ids))
        github_chunks, jira_chunks, fetched_runs = await asyncio.gather(
            asyncio.gather(*(GithubIssue.find(id__in=batch_issue_ids).all() for batch_issue_ids in issue_chunks)),
            asyncio.gather(*(JiraIssue.find(id__in=batch_issue_ids).all() for batch_issue_ids in issue_chunks)),
            asyncio.gather(*(fetch_run(run_id, "test run") for run_id in runs_with_issues[:MAX_SIMILARS])),
        )

        issues_by_id = {}
        for issue in itertools.chain.from_iterable(jira_chunks):
            issues_by_id[issue.id] = issue
        for issue in itertools.chain.from_iterable(github_chunks):
            issues_by_id[issue.id] = issue

        # Step 3: Keep the test runs that were found
        test_runs = {
            run_id: test_run
            for run_id, test_run in zip(runs_with_issues[:MAX_SIMILARS], fetched_runs)
            if test_run is not None
        }
        packages = await SCTPackage.for_runs(test_runs)

        # Step 4: Assign run and issue details to result for runs with issues
        for run_id in runs_with_issues:
            try:
                test_run = test_runs.get(run_id)
                if not test_run:
                    continue

                links = all_issue_links.get(run_id, [])
                issues = [issues_by_id[link.issue_id]
                          for link in links if link.issue_id in issues_by_id]

                try:
                    build_number = int(
                        test_run.build_job_url[:-1].split("/")[-1]
                    )
                except Exception as e:
                    LOGGER.error(
                        f"Error parsing build number for run {run_id}: {test_run.build_job_url[:-1].split('/')} - {str(e)}")
                    build_number = -1

                for pkg_name in ["scylla-server-upgraded", "scylla-server", "scylla-server-target"]:
                    sut_version = next(
                        (f"{pkg.version}-{pkg.date}" for pkg in packages.get(run_id, []) if pkg.name == pkg_name), None)
                    if sut_version:
                        break

                result[str(run_id)] = {
                    "build_id": f"{test_run.build_id}#{build_number}",
                    "build_job": test_run.build_id,
                    "build_number": test_run.build_number,
                    "start_time": test_run.start_time.isoformat(),
                    "version": sut_version or "unknown",
                    "issues": [
                        {
                            "subtype": "github",
                            "number": issue.number,
                            "state": issue.state,
                            "title": issue.title,
                            "url": issue.url,
                            "owner": issue.owner,
                            "repo": issue.repo,
                        } if isinstance(issue, GithubIssue) else {
                            "subtype": "jira",
                            "key": issue.key,
                            "state": issue.state,
                            "summary": issue.summary,
                            "permalink": issue.permalink,
                        }
                        for issue in issues
                    ],
                }
            except Exception as e:
                LOGGER.error(f"Error fetching info for run {run_id}: {str(e)}")
                result[str(run_id)] = {"build_id": None,
                                  "start_time": None, "issues": []}

        # Step 5: If less than MAX_SIMILARS results, fetch MAX_SIMILARS more run details
        if len(result) < MAX_SIMILARS:
            remaining_run_ids = [
                run_id for run_id in run_ids if str(run_id) not in result]
            additional_needed = min(
                MAX_SIMILARS - len(result), len(remaining_run_ids))

            if additional_needed > 0:
                additional_run_ids = remaining_run_ids[:additional_needed]

                additional_test_runs = {
                    run_id: test_run
                    for run_id, test_run in zip(additional_run_ids, await asyncio.gather(*(
                        fetch_run(run_id, "additional test run") for run_id in additional_run_ids
                    )))
                    if test_run is not None
                }
                packages = await SCTPackage.for_runs(additional_test_runs)

                for run_id in additional_run_ids:
                    try:
                        test_run = additional_test_runs.get(run_id)
                        if not test_run:
                            continue

                        try:
                            build_number = int(
                                test_run.build_job_url[:-1].split("/")[-1]
                            )
                        except Exception as e:
                            LOGGER.error(
                                f"Error parsing build number for run {run_id}: {test_run.build_job_url[:-1].split('/')} - {str(e)}")
                            build_number = -1

                        for pkg_name in ["scylla-server-upgraded", "scylla-server", "scylla-server-target"]:
                            sut_version = next(
                                (f"{pkg.version}-{pkg.date}" for pkg in packages.get(run_id, []) if pkg.name == pkg_name), None)
                            if sut_version:
                                break

                        result[str(run_id)] = {
                            "build_id": f"{test_run.build_id}#{build_number}",
                            "build_job": test_run.build_id,
                            "build_number": test_run.build_number,
                            "start_time": test_run.start_time.isoformat(),
                            "version": sut_version or "unknown",
                            "issues": [],
                        }
                    except Exception as e:
                        LOGGER.error(f"Error fetching info for run {
                                     run_id}: {str(e)}")
                        result[str(run_id)] = {"build_id": None,
                                          "start_time": None, "issues": []}

        return result

    @staticmethod
    async def get_scylla_version_kernels_report(release_name: str):
        all_release_runs = await SCTTestRun.get_version_data_for_release(
            release_name=release_name)
        kernels_by_version = {}
        kernel_metadata = {}
        for run in all_release_runs:
            packages = run["packages"]
            if not packages:
                continue
            scylla_pkgs = {
                p.name: p for p in packages if "scylla-server" in p.name}
            scylla_pkg = scylla_pkgs["scylla-server-upgraded"] if scylla_pkgs.get(
                "scylla-server-upgraded") else scylla_pkgs.get("scylla-server")
            version = f"{scylla_pkg.version}-{scylla_pkg.date}.{scylla_pkg.revision_id}" if scylla_pkg else "unknown"
            kernel_packages = [p for p in packages if "kernel" in p.name]
            kernel_package = kernel_packages[0] if len(
                kernel_packages) > 0 else None
            if not kernel_package:
                continue
            version_list = set(kernels_by_version.get(version, []))
            version_list.add(kernel_package.version)
            kernels_by_version[version] = list(version_list)
            metadata = kernel_metadata.get(
                kernel_package.version,
                {
                    "passed": 0,
                    "failed": 0,
                    "aborted": 0,
                    "test_error": 0,
                }
            )
            if run["status"] in ["passed", "failed", "aborted", "test_error"]:
                metadata[run["status"]] += 1
            kernel_metadata[kernel_package.version] = metadata

        return {
            "versions": kernels_by_version,
            "metadata": kernel_metadata
        }

    @staticmethod
    async def junit_submit(run_id: UUID, file_name: str, content: str) -> bool:
        xml_content = str(base64.decodebytes(
            bytes(content, encoding="utf-8")), encoding="utf-8")
        try:
            _ = ElementTree.fromstring(xml_content)
        except Exception:
            raise SCTServiceException(f"Malformed JUnit report submitted")

        try:
            report = await SCTJunitReports.get(
                test_id=run_id, file_name=file_name)
        except DocumentNotFound:
            report = SCTJunitReports.model_construct()
            report.test_id = run_id
            report.file_name = file_name

        report.report = xml_content
        await report.save()

        return True

    @staticmethod
    async def get_stress_commands(run_id: UUID) -> list[StressCommand]:
        return await SCTTestRun.get_stress_commands(run_id)

    @staticmethod
    async def add_stress_command(run_id: UUID, cmd: str, ts: float, loader_name: str, log_name: str):
        try:
            run: SCTTestRun = await SCTTestRun.get(id=run_id)
            await run.add_stress_command(cmd=cmd, ts=clamp_ts_to_milliseconds(
                ts), loader_name=loader_name, log_name=log_name)
            await run.save()
        except DocumentNotFound as exception:
            LOGGER.error("Run %s not found for SCTTestRun", run_id)
            raise SCTServiceException("Run not found", run_id) from exception

        return "added"
