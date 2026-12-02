"""Drop the columns of ``sct_test_run`` that the model no longer declares, then the types only they named.

The columns: the performance results (ARGUS-9), the events, nemeses and
allocated resources that moved to their own tables (ARGUS-56), the packages
that moved to ``sct_package`` (ARGUS-8), and two older leftovers. The script
reads ``system_schema`` first and drops only what is present, so a re-run
does nothing. It refuses before any change while ``sct_package`` or
``sct_event`` is empty and the column they replace is still present.

Rollout order:

1. ARGUS-8 is deployed and its copy script has run, both passes.
2. The release that no longer declares these columns runs on every worker.
   A worker that still declares one fails on its next run save once it is gone.
3. This script runs once.

    uv run python scripts/migration/migration_2026-12-02_drop_sct_test_run_columns.py
"""

import logging
import re

from argus.backend.db import ScyllaCluster
from argus.backend.plugins.sct.testrun import SCTEvent, SCTPackage, SCTTestRun
from argus.backend.util.logsetup import setup_application_logging


setup_application_logging(log_level=logging.INFO)
LOGGER = logging.getLogger(__name__)
DB = ScyllaCluster.get()

COLUMNS_TO_DROP = [
    "perf_op_rate_average",
    "perf_op_rate_total",
    "perf_avg_latency_99th",
    "perf_avg_latency_mean",
    "perf_total_errors",
    "stress_cmd",
    "histograms",
    "test_name",
    "packages",
    "events",
    "nemesis_data",
    "allocated_resources",
    "spot_terminated",
    "stress_commands",
]
TYPES_TO_DROP = [
    "performance_hdrhistogram",
    "packageversion_v2",
    "eventsbyseverity",
    "nemesisruninfo",
    "cloudresource_v3",
    "stress_command",
]
REPLACEMENT_TABLES = {
    "packages": SCTPackage,
    "events": SCTEvent,
}


def existing_columns(keyspace: str, table: str) -> set[str]:
    rows = DB.session.execute(
        "SELECT column_name FROM system_schema.columns WHERE keyspace_name = %s AND table_name = %s",
        (keyspace, table),
    )
    return {row["column_name"] for row in rows}


def existing_types(keyspace: str) -> dict[str, list[str]]:
    """Each type of the keyspace with the CQL types of its fields."""
    rows = DB.session.execute(
        "SELECT type_name, field_types FROM system_schema.types WHERE keyspace_name = %s", (keyspace,)
    )
    return {row["type_name"]: list(row["field_types"] or []) for row in rows}


def type_references(keyspace: str, types: dict[str, list[str]]) -> dict[str, list[str]]:
    """Where each listed type is named: a column as ``table.column``, a type by its name."""
    usages = []
    for row in DB.session.execute(
        "SELECT table_name, column_name, type FROM system_schema.columns WHERE keyspace_name = %s", (keyspace,)
    ):
        usages.append((f"{row['table_name']}.{row['column_name']}", row["type"]))
    for type_name, field_types in types.items():
        usages.extend((type_name, field_type) for field_type in field_types)

    references = {}
    for name in TYPES_TO_DROP:
        pattern = re.compile(rf"\b{re.escape(name)}\b")
        references[name] = [where for where, cql_type in usages if where != name and pattern.search(cql_type)]
    return references


def table_has_rows(keyspace: str, table: str) -> bool:
    return DB.session.execute(f"SELECT run_id FROM {keyspace}.{table} LIMIT 1").one() is not None


def drop_columns(keyspace: str, table: str) -> list[str]:
    present = existing_columns(keyspace, table)
    targets = [column for column in COLUMNS_TO_DROP if column in present]

    for column, replacement in REPLACEMENT_TABLES.items():
        if column in targets and not table_has_rows(keyspace, replacement.table_name()):
            raise SystemExit(
                f"Refusing to drop {table}.{column}: {replacement.table_name()} is empty. "
                "Copy the column into it first."
            )

    for column in targets:
        query = f"ALTER TABLE {keyspace}.{table} DROP {column}"
        LOGGER.info("Executing: %s", query)
        DB.session.execute(query)
    return targets


def drop_types(keyspace: str) -> list[str]:
    types = existing_types(keyspace)
    references = type_references(keyspace, types)
    dropped = []
    for name in TYPES_TO_DROP:
        if name not in types:
            continue
        if references[name]:
            LOGGER.warning("Keeping type %s: still named by %s", name, ", ".join(references[name]))
            continue
        query = f"DROP TYPE {keyspace}.{name}"
        LOGGER.info("Executing: %s", query)
        DB.session.execute(query)
        dropped.append(name)
    return dropped


def migrate():
    keyspace = DB.config["SCYLLA_KEYSPACE_NAME"]
    table = SCTTestRun.table_name()

    columns = drop_columns(keyspace, table)
    types = drop_types(keyspace)

    if not columns and not types:
        LOGGER.warning("Nothing dropped from %s.%s or its types", keyspace, table)
        return
    LOGGER.warning("Done. Dropped columns %s from %s.%s and types %s", columns, keyspace, table, types)


if __name__ == "__main__":
    migrate()
