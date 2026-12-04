import asyncio
from enum import Enum
import logging
from datetime import UTC, datetime, timezone
from dataclasses import dataclass, field
from typing import Annotated, ClassVar, Iterable, Optional
from uuid import UUID, uuid4

from cassandra.cluster import Session
from pydantic import Field
from coodie import Ascii, ClusteringKey, Double, Frozen, Indexed, PrimaryKey
from coodie.exceptions import DocumentNotFound
from coodie.aio import Document

from argus.backend.models.run_config import RunConfigParamByRun
from argus.backend.models.web import ArgusRelease, ArgusTest, ReleaseDistinctVersions, ReleaseDistinctImages
from argus.backend.plugins.core import ROLLUP_COLUMNS, PluginModelBase
from argus.backend.plugins.sct.resource_setup import (
    RESOURCE_DERIVED_DB_NODE_BACKENDS,
    SCT_CONFIG_NAME,
    XCLOUD_BACKEND,
    ResourceSetup,
    is_db_resource,
    xcloud_details_from_config_params,
)
from argus.backend.plugins.sct.udt import (
    CloudInstanceDetails,
    CloudNodesInfo,
    CloudSetupDetails,
    NodeDescription,
    PerformanceHDRHistogram
)
from argus.backend.util.common import chunk, gather_limited, get_build_number, select_rows
from argus.common.enums import ResourceState

LOGGER = logging.getLogger(__name__)
SPOT_TERMINATION_EVENT = "spotterminationevent"
SCT_REGION_PROPERTY_MAP = {
    "aws": "region_name",
    "aws-siren": "region_name",
    "k8s-eks": "region_name",
    "gce": "gce_datacenter",
    "gce-siren": "gce_datacenter",
    "k8s-gke": "gce_datacenter",
    "azure": "azure_region_name",
    "oci": "oci_region_name",
    "default": "region_name",
}


def get_region_property(backend: str | None, sct_config: dict) -> str:
    """Config key holding the region list. xcloud runs keep it under the underlying provider's key."""
    if backend == XCLOUD_BACKEND:
        backend = str(sct_config.get("xcloud_provider") or "").lower()
    return SCT_REGION_PROPERTY_MAP.get(backend, SCT_REGION_PROPERTY_MAP["default"])


class SubtestType(str, Enum):
    GEMINI = "gemini"
    PERFORMANCE = "performance"


@dataclass(init=True, repr=True, frozen=True)
class SCTTestRunSubmissionRequest():
    schema_version: str
    run_id: str
    job_name: str
    job_url: str
    started_by: str
    commit_id: str
    sct_config: dict | None
    origin_url: Optional[str] = field(default=None)
    branch_name: Optional[str] = field(default=None)
    runner_public_ip: Optional[str] = field(default=None)
    runner_private_ip: Optional[str] = field(default=None)


class SCTEventSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    ERROR = "ERROR"
    WARNING = "WARNING"
    NORMAL = "NORMAL"
    DEBUG = "DEBUG"


class StressCommand(Document):
    run_id: Annotated[UUID, PrimaryKey()]
    ts: Annotated[datetime, ClusteringKey(order="DESC")] = Field(
        default_factory=lambda: datetime.now(tz=UTC))
    cmd: str
    log_name: str
    node_name: str

    class Settings:
        name = "stress_command"


class SCTEvent(Document):
    run_id: Annotated[UUID, PrimaryKey(partition_key_index=0)]
    severity: Annotated[str, PrimaryKey(partition_key_index=1)]
    ts: Annotated[datetime, ClusteringKey()]
    event_id: Annotated[UUID, Indexed()] = Field(default_factory=uuid4)
    event_type: Optional[str] = None
    message: str
    duplicate_id: Optional[UUID] = None
    summary: Optional[str] = None  # LLM-generated summary; null until/unless summarized (see events/)

    # DB Log columns
    node: Optional[str] = None
    received_timestamp: Optional[datetime] = None  # SCT DB message timestamp

    # Nemesis columns
    nemesis_name: Optional[str] = None
    duration: Optional[float] = None
    target_node: Optional[str] = None
    nemesis_status: Optional[str] = None

    # Misc
    known_issue: Optional[str] = None

    class Settings:
        name = "sct_event"
        keyspace = "argus_tablets"

    @classmethod
    def _sync_additional_rules(cls, session: Session):
        table = f"{cls._get_keyspace()}.{cls.table_name()}"
        session.execute(
            f"CREATE CUSTOM INDEX IF NOT EXISTS {cls.table_name()}_message_fts_idx ON {table} (message) "
            "USING 'fulltext_index'")


class SCTUnprocessedEvent(Document):
    """ERROR and CRITICAL events the event processor has not handled yet."""
    run_id: Annotated[UUID, PrimaryKey()]
    severity: Annotated[str, ClusteringKey(clustering_key_index=0)]
    ts: Annotated[datetime, ClusteringKey(order="DESC", clustering_key_index=1)]
    queued_at: Optional[datetime] = None

    class Settings:
        name = "sct_unprocessed_events"


class SCTNemesisDescription(Document):
    digest: Annotated[str, PrimaryKey(), Ascii()]
    description: str

    class Settings:
        name = "sct_nemesis_description"


class SCTNemesis(Document):
    run_id: Annotated[UUID, PrimaryKey()]
    start_time: Annotated[int, ClusteringKey(clustering_key_index=0)]
    name: Annotated[str, ClusteringKey(clustering_key_index=1)]
    class_name: str
    duration: int
    target_node: NodeDescription
    status: str
    end_time: int
    stack_trace: str
    description_digest: Annotated[Optional[str], Ascii()] = None

    class Settings:
        name = "sct_nemesis_v2"

    @classmethod
    async def with_descriptions(cls, nemeses: list["SCTNemesis"]) -> list[dict]:
        digests = {nemesis.description_digest for nemesis in nemeses if nemesis.description_digest}
        chunks = await asyncio.gather(
            *(SCTNemesisDescription.find(digest__in=batch).all() for batch in chunk(digests)))
        text_by_digest = {row.digest: row.description for rows in chunks for row in rows}
        return [{**nemesis.model_dump(), "description": text_by_digest.get(nemesis.description_digest)}
                for nemesis in nemeses]


class SCTResource(Document):
    run_id: Annotated[UUID, PrimaryKey()]
    name: Annotated[str, ClusteringKey()]
    state: str = Field(default=ResourceState.RUNNING.value)
    resource_type: Optional[str] = None
    instance_info: CloudInstanceDetails

    class Settings:
        name = "sct_resource"


class SCTPackage(Document):
    run_id: Annotated[UUID, PrimaryKey()]
    name: Annotated[str, ClusteringKey()]
    version: Optional[str] = None
    date: Optional[str] = None
    revision_id: Optional[str] = None
    build_id: Optional[str] = None

    class Settings:
        name = "sct_package"

    @classmethod
    async def for_runs(cls, run_ids: Iterable[UUID]) -> dict[UUID, list["SCTPackage"]]:
        batches = await gather_limited(cls.find(run_id__in=batch).all() for batch in chunk(run_ids))
        packages = {}
        for rows in batches:
            for row in rows:
                packages.setdefault(row.run_id, []).append(row)
        return packages


class SCTTestRun(PluginModelBase):
    _plugin_name: ClassVar[str] = "scylla-cluster-tests"
    _resolves_assignee_from_jenkins: ClassVar[bool] = True

    class Settings:
        name = "sct_test_run"

    @classmethod
    async def delete_run_data(cls, run_id: UUID) -> None:
        for severity in SCTEventSeverity:
            await SCTEvent.find(run_id=run_id, severity=severity.value).delete()
        for table in (SCTUnprocessedEvent, SCTNemesis, SCTResource, SCTPackage, StressCommand):
            await table.find(run_id=run_id).delete()
        await SCTJunitReports.find(test_id=run_id).delete()

    # Test Details
    test_name: Optional[str] = None
    stress_duration: Optional[float] = None
    scm_revision_id: Optional[str] = None
    branch_name: Optional[str] = None
    origin_url: Optional[str] = None
    started_by: Optional[str] = None
    config_files: list[str] = Field(default_factory=list)
    version_source: Optional[str] = None
    yaml_test_duration: Optional[int] = None

    # Test Preset Resources
    sct_runner_host: Optional[CloudInstanceDetails] = None
    region_name: list[str] = Field(default_factory=list)
    cloud_setup: Optional[CloudSetupDetails] = None

    # Test Results
    nemesis_stats: dict[str, int] = Field(default_factory=dict)
    screenshots: list[str] = Field(default_factory=list)

    # Subtest
    subtest_name: Optional[str] = None

    # Gemini-related fields
    oracle_nodes_count: Optional[int] = None
    oracle_node_ami_id: Optional[str] = None
    oracle_node_instance_type: Optional[str] = None
    oracle_node_scylla_version: Optional[str] = None
    gemini_command: Optional[str] = None
    gemini_version: Optional[str] = None
    gemini_status: Optional[str] = None
    gemini_seed: Optional[str] = None
    gemini_write_ops: Optional[int] = None
    gemini_write_errors: Optional[int] = None
    gemini_read_ops: Optional[int] = None
    gemini_read_errors: Optional[int] = None

    # Performance fields
    perf_op_rate_average: Annotated[Optional[float], Double()] = None
    perf_op_rate_total: Annotated[Optional[float], Double()] = None
    perf_avg_latency_99th: Annotated[Optional[float], Double()] = None
    perf_avg_latency_mean: Annotated[Optional[float], Double()] = None
    perf_total_errors: Annotated[Optional[float], Double()] = None
    stress_cmd: Optional[str] = None

    histograms: list[Annotated[dict[str, PerformanceHDRHistogram], Frozen()]] = Field(default_factory=list)
    test_method: Annotated[Optional[str], Ascii()] = None

    @classmethod
    def _stats_columns(cls) -> tuple[str, ...]:
        return ("id", "test_id", "group_id", "release_id", "status", "start_time", "build_job_url", "build_id",
                "nemesis_stats", "assignee", "end_time", "investigation_status", "heartbeat", "build_number",
                "scylla_version", "cloud_setup")

    @classmethod
    def cost_rollup_columns(cls) -> tuple[str, ...]:
        return ROLLUP_COLUMNS + ("cloud_setup", "sct_runner_host", "region_name", "started_by")

    async def cost_rollup_fields(self, item_names: set[str]) -> dict:
        resources, critical_events = await asyncio.gather(
            SCTResource.find(run_id=self.id).only("name", "resource_type").all(),
            SCTEvent.find(run_id=self.id, severity=SCTEventSeverity.CRITICAL.value)
            .only("event_type").values_list("event_type").all(),
        )
        nodes = {res.name for res in resources if res.resource_type != "sct-runner" and "sct-runner" not in res.name}
        backend = (self.cloud_setup.backend if self.cloud_setup else None) \
            or (self.sct_runner_host.provider if self.sct_runner_host else None)
        return {
            "backend": backend,
            "region": self.region_name[0] if self.region_name else None,
            "spot_terminated": any((kind or "").lower() == SPOT_TERMINATION_EVENT for (kind,) in critical_events),
            "resource_count": len(nodes),
            "priced_count": len(nodes & item_names),
            "started_by": self.started_by,
        }

    @classmethod
    async def load_test_run(cls, run_id: UUID) -> 'SCTTestRun':
        return await cls.get(id=run_id)

    @classmethod
    async def submit_run(cls, request_data: dict) -> 'SCTTestRun':
        req = SCTTestRunSubmissionRequest(**request_data)
        run = await cls.from_sct_config(req=req)
        await run.invalidate_release_snapshot()
        await run.index_image(run)
        return run

    @classmethod
    async def get_distinct_product_versions(cls, release: ArgusRelease) -> list[str]:
        rows = await ReleaseDistinctVersions.find(release_id=release.id).all()
        if rows:
            return sorted([r.version for r in rows], reverse=True)
        # Fallback: index not yet populated — scan GSI directly
        versions = await cls.find(release_id=release.id).only("scylla_version").values_list("scylla_version").all()
        return sorted({version for (version,) in versions if version}, reverse=True)

    @classmethod
    async def get_version_data_for_release(cls, release_name: str) -> list[dict]:
        release = await ArgusRelease.get(name=release_name)
        rows = await select_rows(cls.find(release_id=release.id), "id", "scylla_version", "status")
        return await cls.with_packages(rows)

    @staticmethod
    async def with_packages(rows: list[dict]) -> list[dict]:
        packages = await SCTPackage.for_runs(row["id"] for row in rows)
        for row in rows:
            row["packages"] = packages.get(row["id"], [])
        return rows

    @staticmethod
    def get_image(cloud_setup) -> str | None:
        return cloud_setup.db_node.image_id if cloud_setup else None

    @classmethod
    async def get_distinct_cloud_images_for_release(cls, release: ArgusRelease) -> list[str]:
        rows = await ReleaseDistinctImages.find(release_id=release.id).all()
        if rows:
            return sorted([r.image_id for r in rows], reverse=True)
        # Fallback: index not yet populated — scan GSI + deserialize UDTs directly
        setups = await cls.find(release_id=release.id).only("cloud_setup").values_list("cloud_setup").all()
        return sorted({image for (setup,) in setups if (image := cls.get_image(setup))}, reverse=True)

    @classmethod
    async def get_distinct_cloud_images_for_view(cls, tests: list[ArgusTest]) -> list[str]:
        queries = [
            cls.find(build_id__in=[t.build_system_id for t in batch])
            .only("cloud_setup").values_list("cloud_setup").all()
            for batch in chunk(tests)
        ]
        rows = [row for batch_rows in await asyncio.gather(*queries) for row in batch_rows]
        unique_images = {image for (setup,) in rows if (image := cls.get_image(setup))}

        return sorted(unique_images, reverse=True)

    @classmethod
    async def get_perf_results_for_test_name(cls, build_id: str, start_time: datetime, test_name: str) -> list[dict]:
        columns = ("build_id", "scylla_version", "test_name", "perf_op_rate_average", "perf_op_rate_total",
                   "perf_avg_latency_99th", "perf_avg_latency_mean", "perf_total_errors", "id", "start_time",
                   "build_job_url", "build_number")
        query = cls.find(build_id=build_id, start_time__lt=start_time, test_name=test_name).allow_filtering()
        return await select_rows(query, *columns)

    @classmethod
    async def init_sct_run(cls, req: SCTTestRunSubmissionRequest):
        run = cls.model_construct()
        run.build_id = req.job_name
        run.build_job_url = req.job_url
        run.build_number = get_build_number(req.job_url)
        await run.assign_categories()
        run.assignee = await run.get_assignee(req.started_by)
        run.start_time = datetime.now(timezone.utc)
        run.id = UUID(req.run_id)
        run.scm_revision_id = req.commit_id
        if req.origin_url:
            run.origin_url = req.origin_url
            run.branch_name = req.branch_name
        run.started_by = req.started_by

        return run

    @classmethod
    async def from_sct_config(cls, req: SCTTestRunSubmissionRequest):
        try:
            run = await cls.get(id=UUID(req.run_id) if isinstance(req.run_id, str) else req.run_id)
        except DocumentNotFound:
            run = await cls.init_sct_run(req)
            await run.save()

        if req.sct_config:
            backend = req.sct_config.get("cluster_backend")
            if duration_override := req.sct_config.get("stress_duration"):
                run.stress_duration = float(duration_override)
            region_key = get_region_property(backend, req.sct_config)
            raw_regions = req.sct_config.get(region_key) or "undefined_region"
            regions = raw_regions.split() if isinstance(raw_regions, str) else raw_regions
            primary_region = regions[0]
            if req.runner_public_ip:  # NOTE: Legacy support, not needed otherwise
                run.sct_runner_host = CloudInstanceDetails(
                    public_ip=req.runner_public_ip,
                    private_ip=req.runner_private_ip,
                    provider=backend,
                    region=primary_region,
                )
            run.cloud_setup = ResourceSetup.get_resource_setup(
                backend=backend, sct_config=req.sct_config)

            run.config_files = req.sct_config.get("config_files")
            run.region_name = regions
            run.test_method = req.sct_config.get("test_method")
            await run.save()

        return run

    async def get_resources(self) -> list[SCTResource]:
        return await SCTResource.find(run_id=self.id).all()

    async def sync_db_node_setup_from_resources(self) -> bool:
        """Derive ``cloud_setup.db_node`` instance type and node amount from registered DB resources.

        Only applies to backends where SCT cannot know these up front (Scylla Cloud picks them from
        the scaling policy). Returns True when ``cloud_setup`` changed and the run needs saving.
        """
        if not self.cloud_setup or self.cloud_setup.backend not in RESOURCE_DERIVED_DB_NODE_BACKENDS:
            return False
        db_resources = [res for res in await self.get_resources() if is_db_resource(res.resource_type)]
        if not db_resources:
            return False

        instance_types = sorted({
            res.instance_info.instance_type
            for res in db_resources
            if res.instance_info and res.instance_info.instance_type
        })
        db_node = self.cloud_setup.db_node.model_copy() if self.cloud_setup.db_node else CloudNodesInfo()
        db_node.instance_type = ", ".join(instance_types) or db_node.instance_type
        db_node.node_amount = len(db_resources)

        current = self.cloud_setup.db_node
        if current and current.instance_type == db_node.instance_type and current.node_amount == db_node.node_amount:
            return False
        self.cloud_setup = self.cloud_setup.model_copy(update={"db_node": db_node})
        return True

    async def get_nemeses(self) -> list[SCTNemesis]:
        return await SCTNemesis.find(run_id=self.id).all()

    async def get_packages(self) -> list[SCTPackage]:
        return await SCTPackage.find(run_id=self.id).all()

    async def get_config_params(self) -> dict[str, str]:
        params = await RunConfigParamByRun.find(run_id=self.id).all()
        return {param.name: param.value for param in params}

    async def get_xcloud_details(self) -> dict[str, str | None]:
        return xcloud_details_from_config_params(await self.get_config_params())

    @classmethod
    async def get_stress_commands(cls, run_id: UUID) -> list[StressCommand]:
        return await StressCommand.find(run_id=run_id).all()

    async def add_stress_command(self, cmd: str, ts: float, log_name: str, loader_name: str):
        s = StressCommand.model_construct()
        s.run_id = self.id
        s.ts = datetime.fromtimestamp(ts)
        s.cmd = cmd
        s.log_name = log_name
        s.node_name = loader_name

        await s.save()
        return True

    @classmethod
    async def get_events_limited(cls, run_id: UUID, before: datetime | None = None, after: datetime | None = None,
                                 severities: list[SCTEventSeverity] = None,
                                 per_partition_limit: int = 100) -> list[dict]:
        severity_filter = [s.value for s in (severities or SCTEventSeverity)]
        query = SCTEvent.find(run_id=run_id, severity__in=severity_filter)
        if before:
            query = query.filter(ts__lte=before)
        if after:
            query = query.filter(ts__gte=after)
        events = await query.per_partition_limit(per_partition_limit).all()

        return sorted((event.model_dump() for event in events), key=lambda evt: evt["ts"])

    async def get_all_events(self):
        return await SCTEvent.find(run_id=self.id, severity__in=[s.value for s in list(SCTEventSeverity)]).all()

    async def get_events_by_severity(self, severity: SCTEventSeverity | list[SCTEventSeverity]):
        if isinstance(severity, list):
            return await SCTEvent.find(run_id=self.id, severity__in=[s.value for s in severity]).all()
        else:
            return await SCTEvent.find(run_id=self.id, severity=severity.value).all()

    async def submit_product_version(self, version: str):
        if not self.version_source:
            self.scylla_version = version
        try:
            new_assignee = await self.get_assignment(version)
        except DocumentNotFound:
            new_assignee = None
        if new_assignee:
            self.assignee = new_assignee
        await self.index_version()

    async def finish_run(self, payload: dict = None):
        end_time = payload.get("end_time") if payload else None
        if end_time is not None:
            self.end_time = datetime.utcfromtimestamp(end_time)
        else:
            self.end_time = datetime.utcnow()
        await self.invalidate_release_snapshot()
        await self.index_version()
        await self.index_image(self)

    async def submit_logs(self, logs: list[dict]):
        for log in logs:
            if any(existing[0] == log["log_name"] for existing in self.logs):
                continue
            self.logs.append((log["log_name"], log["log_link"]))

    def add_screenshot(self, screenshot_link: str):
        self.screenshots.append(screenshot_link)

    async def sut_timestamp(self, sut_package_name) -> float:
        """converts scylla-server date to timestamp and adds revision in sub-seconds precision to differentiate
        scylla versions from the same day. It's not perfect, but we don't know exact version time."""

        packages = await self.get_packages()
        for sut_name in [f"{sut_package_name}-upgraded",
                         f"{sut_package_name}-upgrade-target",
                         sut_package_name,
                         f"{sut_package_name}-target"
                         ]:
            scylla_package = next(
                (pkg for pkg in packages if pkg.name == sut_name), None)
            if scylla_package:
                break

        if scylla_package:
            return (datetime.strptime(scylla_package.date, '%Y%m%d').replace(tzinfo=timezone.utc).timestamp()
                    + int(scylla_package.revision_id, 16) % 1000000 / 1000000)
        else:
            raise ValueError(
                f"{sut_package_name} package not found in packages - cannot determine SUT timestamp")

    @classmethod
    async def get_run_response(cls, run_id: UUID) -> dict | None:
        try:
            run, junit_reports, nemesis_data, allocated_resources, packages, minicloud_param = await asyncio.gather(
                cls.get(id=run_id),
                SCTJunitReports.find(test_id=run_id).all(),
                SCTNemesis.find(run_id=run_id).all(),
                SCTResource.find(run_id=run_id).all(),
                SCTPackage.find(run_id=run_id).all(),
                RunConfigParamByRun.find(run_id=run_id, name=f"{SCT_CONFIG_NAME}.minicloud_endpoint_url").first(),
            )
        except DocumentNotFound:
            return None
        response = run.model_dump()
        if run.cloud_setup and run.cloud_setup.backend == XCLOUD_BACKEND and response.get("cloud_setup"):
            response["cloud_setup"].update(await run.get_xcloud_details())
        # flatten_config stores "" as "null" and None as "None"
        response["minicloud"] = bool(minicloud_param) and minicloud_param.value not in ("", "null", "None")
        response["junit_reports"] = junit_reports
        response["nemesis_data"] = await SCTNemesis.with_descriptions(nemesis_data)
        response["allocated_resources"] = allocated_resources
        response["packages"] = packages
        return response

    @staticmethod
    async def index_image(run: 'SCTTestRun') -> None:
        if not run.release_id:
            return
        try:
            image_id = run.cloud_setup and run.cloud_setup.db_node and run.cloud_setup.db_node.image_id
            if not image_id:
                return
            await ReleaseDistinctImages.create(release_id=run.release_id, image_id=image_id)
        except Exception:
            LOGGER.warning("Failed to index image for release %s", run.release_id, exc_info=True)


class SCTJunitReports(Document):
    test_id: Annotated[UUID, PrimaryKey()]
    file_name: Annotated[str, ClusteringKey()]
    report: str

    class Settings:
        # cqlengine collapsed the consecutive capitals when deriving the name
        name = "sctjunit_reports"
