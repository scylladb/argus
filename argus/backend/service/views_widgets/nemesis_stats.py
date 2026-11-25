import asyncio
from collections import defaultdict
from uuid import UUID

from argus.backend.util.common import chunk
from argus.backend.plugins.sct.testrun import SCTNemesis, SCTPackage, SCTTestRun
from argus.backend.util.nemesis_map import get_nemesis_name


class NemesisStatsService:
    async def get_nemesis_data(self, test_id: UUID):
        rows = await SCTTestRun.find(test_id=test_id).only(
            "id", "investigation_status", "build_id", "build_number").all()
        nemesis_data = []

        run_ids = {r.id for r in rows}
        nemesis_chunks, packages = await asyncio.gather(
            asyncio.gather(*(SCTNemesis.find(run_id__in=batch).all() for batch in chunk(run_ids))),
            SCTPackage.for_runs(run_ids),
        )
        nemesis_rows = [row for rows_chunk in nemesis_chunks for row in rows_chunk]

        nemesis_runs_data = defaultdict(list)
        for row in nemesis_rows:
            nemesis_runs_data[row.run_id].append(row)

        for run in [row for row in rows if row.investigation_status.lower() != "ignored"]:
            try:
                version = [package.version for package in packages.get(run.id, [])
                           if package.name == "scylla-server"][0]
            except (IndexError, TypeError):
                continue
            if not (nems := nemesis_runs_data.get(run.id)):
                continue
            for nemesis in [nemesis for nemesis in nems if nemesis.status in ("succeeded", "failed")]:
                nemesis_data.append(
                    {
                        "version": version,
                        "name": get_nemesis_name(nemesis.name),
                        "start_time": nemesis.start_time,
                        "duration": nemesis.end_time - nemesis.start_time,
                        "status": nemesis.status,
                        "run_id": run.id,
                        "build_id": run.build_id,
                        "build_number": run.build_number,
                        "stack_trace": nemesis.stack_trace,
                    }
                )
        return nemesis_data
