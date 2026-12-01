"""Copy the package lists from ``sct_test_run.packages`` into ``sct_package``.

``sct_package`` holds one row per run and package name (ARGUS-8). Every name of
every run's list goes into it with ``INSERT ... IF NOT EXISTS``, so a re-run
never overwrites a row the new release already wrote. When a list holds one
name more than once, the last entry is copied, as a submission on the new
release keeps the last value of a name.

A conditional write cannot be batched across names without risking all of
them, so each row is its own statement; the runs are copied
``RUNS_IN_FLIGHT`` at a time. A row that fails is logged and the copy
continues; the summary reports how many rows failed, the script exits non-zero
when any did, and a re-run retries them.

Run it twice per deploy: once after ``sync-models`` has created
``sct_package``, right before the release flip, and once right after the flip
for the packages the old release wrote in between. A third run is harmless.
``sct_test_run.packages`` stays in place until a later script drops it.

    uv run python scripts/migration/migration_2026-11-25_copy_packages_to_sct_package.py
    uv run python scripts/migration/migration_2026-11-25_copy_packages_to_sct_package.py --run-id <uuid>
"""

import argparse
import asyncio
import logging
import sys
from uuid import UUID

from argus.backend.db import ScyllaCluster
from argus.backend.plugins.sct.testrun import SCTPackage
from argus.backend.util.logsetup import setup_application_logging


setup_application_logging(log_level=logging.INFO)
LOGGER = logging.getLogger(__name__)
DB = ScyllaCluster.get()

LEGACY_TABLE = "sct_test_run"
PACKAGE_FIELDS = ("version", "date", "revision_id", "build_id")
RUNS_IN_FLIGHT = 64
PROGRESS_EVERY = 5000


def legacy_rows(run_id: UUID | None):
    table = f"{DB.config['SCYLLA_KEYSPACE_NAME']}.{LEGACY_TABLE}"
    if run_id:
        return DB.session.execute(f"SELECT id, packages FROM {table} WHERE id = %s", (run_id,))
    return DB.session.execute(f"SELECT id, packages FROM {table}")


def package_rows(run_id: UUID, packages) -> list[SCTPackage]:
    rows = {}
    for package in packages:
        if package.name:
            rows[package.name] = SCTPackage.model_construct(
                run_id=run_id, name=package.name, **{field: getattr(package, field) for field in PACKAGE_FIELDS}
            )
    return list(rows.values())


async def copy_run(run_id: UUID, packages, counts: dict[str, int]) -> None:
    for package in package_rows(run_id, packages):
        try:
            result = await package.insert()
        except Exception:
            LOGGER.exception("Failed to copy run %s package %s, continuing", run_id, package.name)
            counts["failed"] += 1
            continue
        counts["inserted" if result.applied else "kept"] += 1


async def copy_rows(run_id: UUID | None = None) -> dict[str, int]:
    counts = {"runs": 0, "inserted": 0, "kept": 0, "failed": 0}
    in_flight = []
    for index, row in enumerate(legacy_rows(run_id), start=1):
        if row["packages"]:
            counts["runs"] += 1
            in_flight.append(copy_run(row["id"], row["packages"], counts))
        if len(in_flight) >= RUNS_IN_FLIGHT:
            await asyncio.gather(*in_flight)
            in_flight = []
        if index % PROGRESS_EVERY == 0:
            LOGGER.info("Processed %s runs...", index)
    await asyncio.gather(*in_flight)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", type=UUID, default=None, help="copy the packages of one run instead of every run")
    args = parser.parse_args()

    counts = asyncio.run(copy_rows(args.run_id))
    LOGGER.info(
        "Done. Packages of %(runs)s runs: %(inserted)s rows inserted, %(kept)s already present, %(failed)s failed.",
        counts,
    )
    if counts["failed"]:
        LOGGER.error("Re-run the script to retry the %s failed rows.", counts["failed"])
        sys.exit(1)


if __name__ == "__main__":
    main()
