import asyncio
import base64
import json
import logging
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any, Iterator
from uuid import UUID


from cassandra import DriverException
from cassandra.cluster import NoHostAvailable
from coodie.exceptions import DocumentNotFound
from coodie.aio import Document

from argus.backend.error_handlers import DataValidationError
from argus.backend.models.pytest import PytestResultTable, PytestSubmitData, PytestUserField
from argus.backend.models.result import ArgusGenericResultMetadata, ArgusGenericResultData
from argus.backend.models.run_config import (
    NAME_BUCKET,
    RunConfigParam,
    RunConfigParamByRun,
    RunConfigParamName,
    RunConfigParamValueIndex,
    RunConfiguration,
)
from argus.backend.models.release_summary import mark_release_summary_stale
from argus.backend.models.web import ArgusEvent, ArgusTestRunComment, ArgusTest, ArgusGroup, ArgusRelease
from argus.backend.plugins.core import PluginModelBase
from argus.backend.plugins.generic.model import GenericRun
from argus.backend.plugins.loader import AVAILABLE_PLUGINS
from argus.backend.events.event_processors import EVENT_PROCESSORS
from argus.backend.service.cost_rollup_service import CostRollupService
from argus.backend.service.monitored_jobs import MonitoredJobsService
from argus.backend.service.results_service import ResultsService, Cell
from argus.backend.service.run_cost_service import RunCostService
from argus.backend.util.common import save_in_batches
from argus.common.enums import TestStatus

LOGGER = logging.getLogger(__name__)

_INDEXED_NAMES: set[str] = set()


class ClientException(Exception):
    pass


class ClientService:
    PLUGINS = {name: plugin.model for name, plugin in AVAILABLE_PLUGINS.items()}

    def get_model(self, run_type: str) -> PluginModelBase:
        cls = self.PLUGINS.get(run_type)
        if not cls:
            raise ClientException(f"Unsupported run type: {run_type}", run_type)
        return cls

    async def submit_run(self, run_type: str, request_data: dict) -> str:
        model = self.get_model(run_type)
        await model.submit_run(request_data=request_data)
        return "Created"

    async def submit_pytest_result(self, request_data: PytestSubmitData) -> dict[str, str | UUID]:

        new_result = PytestResultTable.model_construct()
        new_result.name = request_data["name"]
        new_result.id = datetime.fromtimestamp(request_data["timestamp"], tz=UTC)
        new_result.status = request_data["status"]
        new_result.test_type = request_data["test_type"]
        new_result.run_id = request_data["run_id"]
        new_result.message = request_data.get("message", "")
        new_result.duration = request_data.get("duration")
        new_result.test_timestamp = datetime.fromtimestamp(request_data["timestamp"])
        new_result.session_timestamp = datetime.fromtimestamp(request_data["session_timestamp"])
        new_result.markers = request_data["markers"]
        fields: list[PytestUserField] = []
        for field, value in request_data.get("user_fields", {}).items():
            f = PytestUserField.model_construct()
            f.name = new_result.name
            f.id = new_result.id
            f.field_name = field
            f.field_value = value
            fields.append(f)

        try:
            run: GenericRun = await AVAILABLE_PLUGINS.get("generic").model.find(
                id=new_result.run_id).only("id", "release_id", "test_id").first()
            if run is None:
                raise DocumentNotFound(f"Run {new_result.run_id} not found")
            new_result.release_id = run.release_id
            new_result.test_id = run.test_id
        except DocumentNotFound:
            LOGGER.warning("RunId %s does not exist - result will be not be indexed for a release/view", new_result.run_id)

        await new_result.save()
        for f in fields:
            await f.save()
        return {
            "name": new_result.name,
            "id": new_result.id,
        }

    async def get_run(self, run_type: str, run_id: UUID):
        model = self.get_model(run_type)
        try:
            run = await model.get(id=run_id)
        except DocumentNotFound:
            return None
        return run

    async def heartbeat(self, run_type: str, run_id: UUID) -> int:
        model = self.get_model(run_type)
        run = await model.load_test_run(run_id)
        run.update_heartbeat()
        await run.save()
        return run.heartbeat

    async def get_run_status(self, run_type: str, run_id: UUID) -> str:
        model = self.get_model(run_type)
        run = await model.load_test_run(run_id)
        return run.status

    async def update_run_status(self, run_type: str, run_id: UUID, new_status: str) -> str:
        model = self.get_model(run_type)
        run = await model.load_test_run(run_id)
        run.change_status(new_status=TestStatus(new_status))
        await run.save()
        await mark_release_summary_stale(run.release_id)
        await RunCostService().refresh_rollup_guarded(run_id)

        return run.status

    async def submit_product_version(self, run_type: str, run_id: UUID, version: str) -> str:
        model = self.get_model(run_type)
        run = await model.load_test_run(run_id)
        await run.submit_product_version(version)
        await run.save()
        await mark_release_summary_stale(run.release_id)

        return "Submitted"

    async def submit_logs(self, run_type: str, run_id: UUID, logs: list[dict]) -> str:
        model = self.get_model(run_type)
        run = await model.load_test_run(run_id)
        await run.submit_logs(logs)
        await run.save()

        return "Submitted"

    async def finish_run(self, run_type: str, run_id: UUID, payload: dict | None = None) -> str:
        model = self.get_model(run_type)
        run = await model.load_test_run(run_id)
        await run.finish_run(payload)
        await run.save()
        await mark_release_summary_stale(run.release_id)
        try:
            await RunCostService().recompute_actual_cost(run_id)
            await CostRollupService().refresh(run)
        except (DriverException, NoHostAvailable):
            LOGGER.exception("Could not recompute the cost of run %s, the run is finalized", run_id)
        try:
            await MonitoredJobsService().queue_run(run)
        except (DriverException, NoHostAvailable):
            LOGGER.exception("Could not queue run %s for Zeus, the run is finalized", run_id)

        return "Finalized"

    async def submit_results(self, run_type: str, run_id: UUID, results: dict) -> dict[str, str]:
        model = self.get_model(run_type)
        try:
            run = await model.load_test_run(run_id)
        except DocumentNotFound:
            return {"status": "error", "response": {
                "exception": "DoesNotExist",
                "arguments": [run_id]
            }}
        table_name = results["meta"]["name"]
        results_service = ResultsService()
        cells = [Cell(**cell) for cell in results["results"]]
        table_metadata = await results_service.get_table_metadata(test_id=run.test_id, table_name=table_name)
        if table_metadata:
            table_metadata = await table_metadata.update_if_changed(results["meta"])
        else:
            table_metadata = ArgusGenericResultMetadata(test_id=run.test_id, **results["meta"])
            await table_metadata.save()
        if results.get("sut_timestamp", 0) == 0:
            results["sut_timestamp"] = await run.sut_timestamp(results.get(
                'sut_package_name', 'scylla-server'))  # automatic sut_timestamp
        results["sut_timestamp"] = datetime.fromtimestamp(results["sut_timestamp"])
        best_results = await results_service.update_best_results(test_id=run.test_id, table_name=table_name,
                                                                 table_metadata=table_metadata, cells=cells,
                                                                 run_id=run_id)
        table_name = results["meta"]["name"]
        sut_timestamp = results["sut_timestamp"]
        result_failed = False
        for cell in cells:
            cell.update_cell_status_based_on_rules(table_metadata, best_results)
            if cell.status == "ERROR":
                result_failed = True
            await ArgusGenericResultData(test_id=run.test_id,
                                         run_id=run.id,
                                         name=table_name,
                                         sut_timestamp=sut_timestamp,
                                         **asdict(cell)
                                         ).save()
        if result_failed:
            raise DataValidationError()
        return {"status": "ok", "message": "Results submitted"}

    async def get_run_info(self, run_id: UUID) -> dict:
        """Search all plugin models for a test run by run_id and return full details.

        Returns the test run itself, test info (test, group, release), comments, and activity.
        """
        runs = await asyncio.gather(*(plugin.model.find_one(id=run_id) for plugin in AVAILABLE_PLUGINS.values()))
        plugin_name, run = next(((name, run) for name, run in zip(AVAILABLE_PLUGINS, runs) if run), (None, None))

        if not run:
            raise ClientException(f"Test run {run_id} not found in any plugin model")

        run_data = run.model_dump()

        test_info, comments, all_events = await asyncio.gather(
            self._get_run_test_info(run_id, run.test_id),
            ArgusTestRunComment.find(test_run_id=run_id).all(),
            ArgusEvent.find(run_id=run_id).all(),
        )
        comments_data = [c.model_dump() for c in sorted(comments, key=lambda c: c.posted_at)]

        all_events = sorted(all_events, key=lambda ev: ev.created_at)
        activity = {
            "run_id": run_id,
            "raw_events": [event.model_dump() for event in all_events],
            "events": {
                str(event.id): EVENT_PROCESSORS.get(event.kind)(json.loads(event.body))
                for event in all_events
            },
        }

        return {
            "plugin_name": plugin_name,
            "test_run": run_data,
            "test_info": test_info,
            "comments": comments_data,
            "activity": activity,
        }

    @staticmethod
    async def _get_run_test_info(run_id: UUID, test_id: UUID | None) -> dict:
        if not test_id:
            return {}
        try:
            test = await ArgusTest.get(id=test_id)
            group, release = await asyncio.gather(ArgusGroup.get(id=test.group_id), ArgusRelease.get(id=test.release_id))
            return {
                "test": test.model_dump(),
                "group": group.model_dump(),
                "release": release.model_dump(),
            }
        except Exception:
            LOGGER.warning("Failed to fetch test info for run %s (test_id=%s)", run_id, test_id)
            return {}

    @staticmethod
    async def get_config_property(name: str, value: Any | str, run_id: str = None) -> list[RunConfigParam]:
        dml = RunConfigParam.find(name=name, value=str(value))
        if run_id:
            dml = dml.filter(run_id=str(run_id))

        return await dml.all()

    @staticmethod
    async def get_config_store(run_id: UUID, config_name: str) -> RunConfiguration:
        try:
            config_store = await RunConfiguration.get(run_id=run_id, name=config_name)
        except DocumentNotFound:
            config_store = RunConfiguration.model_construct()
            config_store.run_id = run_id
            config_store.name = config_name

        return config_store

    @staticmethod
    async def get_all_configs(run_id: UUID) -> list[RunConfiguration]:
        return await RunConfiguration.find(run_id=run_id).all()

    @staticmethod
    def _legacy_row(param: tuple[UUID, str, str]) -> Iterator[Document]:
        run_uuid, name, value = param
        row = RunConfigParam.model_construct()
        row.name = name
        row.value = value
        row.run_id = str(run_uuid)
        yield row

    @staticmethod
    def _by_run_row(param: tuple[UUID, str, str]) -> Iterator[Document]:
        run_uuid, name, value = param
        row = RunConfigParamByRun.model_construct()
        row.run_id = run_uuid
        row.name = name
        row.value = value
        yield row

    @staticmethod
    def _value_index_row(param: tuple[UUID, str, str]) -> Iterator[Document]:
        _, name, value = param
        row = RunConfigParamValueIndex.model_construct()
        row.name = name
        row.value = value
        yield row

    @staticmethod
    def _catalogue_row(name: str) -> Iterator[Document]:
        row = RunConfigParamName.model_construct()
        row.bucket = NAME_BUCKET
        row.name = name
        yield row

    @staticmethod
    def flatten_config(name: str, loaded: dict) -> list[tuple[str, str]]:
        def is_scalar(value: Any):
            match (value):
                case list():
                    return False
                case dict():
                    return False
                case _:
                    return True

        loaded_items = [[f"{name.replace(".", "_").replace(" ", "_")}.", k, v] for k, v in list(loaded.items())]
        scalars: list[tuple[str, str]] = []
        for level, key, value in loaded_items:
            if is_scalar(value):
                scalars.append((f"{level}{key}", str(value) or "null"))
            elif isinstance(value, dict):
                loaded_items.extend([f"{level}{key}.", inner_key, value] for inner_key, value in value.items())
            elif isinstance(value, list):
                loaded_items.extend([f"{level}{key}.", str(idx), value] for idx, value in enumerate(value))
        return scalars

    @classmethod
    async def parse_config_values(cls, name: str, config: str, run_id: UUID | str):
        try:
            loaded: dict = json.loads(config)
        except json.JSONDecodeError:
            LOGGER.info("Received a non-json config for run %s, skipping param parsing...", run_id)
            return

        if not isinstance(loaded, dict):
            LOGGER.warning("JSON Config for run %s does not begin with a top-level mapping, cannot continue parsing...", run_id)
            return

        run_uuid = UUID(run_id) if isinstance(run_id, str) else run_id
        scalars = cls.flatten_config(name, loaded)
        params = [(run_uuid, key, value) for key, value in scalars]

        for to_row in (cls._legacy_row, cls._by_run_row, cls._value_index_row):
            await save_in_batches(params, to_row)

        fresh = [key for key, _ in scalars if key not in _INDEXED_NAMES]
        if fresh:
            await save_in_batches(fresh, cls._catalogue_row)
            _INDEXED_NAMES.update(fresh)
        LOGGER.debug("Indexed %s config parameters for run %s", len(scalars), run_id)

    @classmethod
    async def submit_config(cls, run_id: UUID, config_name: str, config_content: str) -> bool:
        config_store = await cls.get_config_store(run_id, config_name)
        decoded_config = str(base64.decodebytes(bytes(config_content, encoding="utf-8")), encoding="utf-8")

        config_store.content = decoded_config
        await cls.parse_config_values(config_name, decoded_config, run_id)
        await config_store.save()
        return True
