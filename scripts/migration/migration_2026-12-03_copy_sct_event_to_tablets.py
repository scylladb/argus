"""Copy the SCT events from ``sct_event`` in the main keyspace into ``argus_tablets.sct_event``.

The full-text index on the event message needs a tablets keyspace, so the
``SCTEvent`` model now lives in ``argus_tablets`` (ARGUS-50).

Each row is written with the write time of its message in the old table, and
only its non-null columns. A value the new release has already written in the
new table, such as a summary or a duplicate link from the event processor, is
newer, so a re-run never overwrites it. A batch of writes that fails is logged
and the copy continues; the summary reports how many rows failed, and a re-run
retries them. The script does nothing when the main keyspace already is
``argus_tablets``.

The deploy runs it twice:

1. Run ``sync-models`` with the new release, then the first pass.
2. Pause the ``process-event-queue`` timer: the processor drops a queued event
   whose row it cannot find.
3. Flip to the new release.
4. Run the second pass, for the rows the old release wrote in between.
5. Resume the timer.

The old ``sct_event`` stays in place; drop it by hand once the new table is
verified.

    uv run python scripts/migration/migration_2026-12-03_copy_sct_event_to_tablets.py
    uv run python scripts/migration/migration_2026-12-03_copy_sct_event_to_tablets.py --run-id <uuid>
"""

import argparse
import logging
from uuid import UUID

from cassandra.concurrent import execute_concurrent
from cassandra.query import PreparedStatement, SimpleStatement

from argus.backend.db import ScyllaCluster
from argus.backend.plugins.sct.testrun import SCTEvent, SCTEventSeverity
from argus.backend.util.logsetup import setup_application_logging


setup_application_logging(log_level=logging.INFO)
LOGGER = logging.getLogger(__name__)
DB = ScyllaCluster.get()

COLUMNS = tuple(SCTEvent.model_fields)
CHUNK_SIZE = 500
CONCURRENCY = 64
FETCH_SIZE = 1000
PROGRESS_EVERY = 5000


def source_table() -> str:
    return f"{DB.config['SCYLLA_KEYSPACE_NAME']}.{SCTEvent.table_name()}"


def target_table() -> str:
    return f"{SCTEvent._get_keyspace()}.{SCTEvent.table_name()}"


def source_rows(run_id: UUID | None):
    select = f"SELECT {', '.join(COLUMNS)}, WRITETIME(message) AS written FROM {source_table()}"
    if not run_id:
        yield from DB.session.execute(SimpleStatement(select, fetch_size=FETCH_SIZE))
        return
    for severity in SCTEventSeverity:
        yield from DB.session.execute(f"{select} WHERE run_id = %s AND severity = %s", (run_id, severity.value))


class Writer:
    """Writes rows to the target table in concurrent chunks, one prepared insert per column set."""

    def __init__(self, counts: dict[str, int]):
        self.counts = counts
        self.inserts: dict[tuple[str, ...], PreparedStatement] = {}
        self.pending: list[tuple[PreparedStatement, tuple]] = []

    def insert_for(self, columns: tuple[str, ...]) -> PreparedStatement:
        if columns not in self.inserts:
            self.inserts[columns] = DB.session.prepare(
                f"INSERT INTO {target_table()} ({', '.join(columns)}) "
                f"VALUES ({', '.join('?' for _ in columns)}) USING TIMESTAMP ?"
            )
        return self.inserts[columns]

    def add(self, row: dict) -> None:
        columns = tuple(column for column in COLUMNS if row[column] is not None)
        values = tuple(row[column] for column in columns)
        self.pending.append((self.insert_for(columns), (*values, row["written"])))
        if len(self.pending) >= CHUNK_SIZE:
            self.flush()

    def flush(self) -> None:
        if not self.pending:
            return
        results = execute_concurrent(DB.session, self.pending, concurrency=CONCURRENCY, raise_on_first_error=False)
        for (_, params), (success, outcome) in zip(self.pending, results):
            if success:
                self.counts["copied"] += 1
            else:
                LOGGER.error("Failed to copy run %s ts %s: %s", params[0], params[2], outcome)
                self.counts["failed"] += 1
        self.pending = []


def copy_rows(run_id: UUID | None = None) -> dict[str, int]:
    counts = {"copied": 0, "skipped": 0, "failed": 0}
    writer = Writer(counts)
    for index, row in enumerate(source_rows(run_id), start=1):
        if row["written"] is None:
            LOGGER.warning("Skipping run %s ts %s: no message.", row["run_id"], row["ts"])
            counts["skipped"] += 1
            continue
        writer.add(row)
        if index % PROGRESS_EVERY == 0:
            LOGGER.info("Processed %s rows...", index)
    writer.flush()
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run-id", type=UUID, default=None, help="copy the events of one run instead of every run")
    args = parser.parse_args()

    if source_table() == target_table():
        LOGGER.info("The main keyspace already holds %s, nothing to copy.", target_table())
        return
    counts = copy_rows(args.run_id)
    LOGGER.info("Done. %(copied)s rows copied, %(skipped)s skipped, %(failed)s failed.", counts)
    if counts["failed"]:
        LOGGER.warning("Re-run the script to retry the %s failed rows.", counts["failed"])


if __name__ == "__main__":
    main()
