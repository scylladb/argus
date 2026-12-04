# ARGUS-9 — Drop the unneeded columns of the SCT run row

## Overview

The performance submission goes away end to end: the eight perf columns on
the SCT run model, the submit and history routes, the client method and its
types, the run page's Performance tab, and the perf fields of the CLI run
model. One dated script then makes the live table match the model. It drops
the perf columns, plus the six columns that ARGUS-56, ARGUS-8 and earlier
work took off the model. It then drops the six user-defined types that only
those columns named. The Gemini columns and their submission stay.

## Constraints

- SCT keeps submitting Gemini results (`sdcm/tester.py:4481` on SCT master),
  so the Gemini columns, `subtest_name`, the route and the client method stay.
- Zero downtime across the four workers. coodie's `save()` writes every
  declared column, so a worker that still declares a dropped column fails on
  its next run save. The drop runs only after every worker runs this code.
- The production keyspace may already lack some of these columns, for example
  if `migration_2026-05-08_drop_columns.py` ran. The script must not assume
  any column or type exists.
- No change to SCT or its vendored client.

## Design

**Components**

- The SCT run model drops the perf fields and `test_name`. `SubtestType` keeps
  `GEMINI` only.
- The SCT API loses `POST /{run_id}/performance/submit` and
  `GET /{run_id}/performance/history`. Both are client routes.
- The client loses `submit_performance_results` and the request types it took.
- The run page loses the Performance tab. A run whose `subtest_name` is
  `performance` shows no subtest tab, which is what the page already does for
  an unknown subtest.
- The CLI run model loses the perf fields, the histogram type and `test_name`.
  The `argus run get` table loses its `Test` row, which only a perf
  submission ever filled.
- The dev seed scripts stop setting `test_name`.
- The drop script reads `system_schema` and drops what is present.

```mermaid
flowchart TD
    A[Start] --> B[Read the live columns of sct_test_run]
    B --> C{Column on the drop list and present?}
    C -->|no| D[Skip]
    C -->|yes| E{packages or events, and its table empty?}
    E -->|yes| F[Exit non-zero before any DDL]
    E -->|no| G[ALTER TABLE ... DROP column]
    D --> H[Read the live types and every type reference in the keyspace]
    G --> H
    H --> I{Type on the drop list, present, and named by no column or type?}
    I -->|yes| J[DROP TYPE]
    I -->|no| K[Log and skip]
```

The guards run before any statement, so a refused run changes nothing.

| Condition | Behavior |
|---|---|
| A column or a type is already gone | Skipped. A second run logs that there is nothing to do |
| `sct_package` holds no rows and `packages` is present | Refuse, exit non-zero: run the ARGUS-8 copy script first |
| `sct_event` holds no rows and `events` is present | Refuse, exit non-zero: run the ARGUS-56 backfill first |
| A type is still named by some column or type | Skip it and log what names it |
| An old client posts to `/performance/submit` | 404. SCT does not call it |
| A worker on the old code saves a run after the drop | The save fails. The rollout order below prevents it |

**Rollout order**

1. ARGUS-8 is deployed and its copy script has run, both passes.
2. This change is deployed and all four workers run it.
3. The drop script runs once.

## Contracts

### Outputs

The schema change, one statement per column still present:

```sql
ALTER TABLE <keyspace>.sct_test_run DROP perf_op_rate_average;
ALTER TABLE <keyspace>.sct_test_run DROP perf_op_rate_total;
ALTER TABLE <keyspace>.sct_test_run DROP perf_avg_latency_99th;
ALTER TABLE <keyspace>.sct_test_run DROP perf_avg_latency_mean;
ALTER TABLE <keyspace>.sct_test_run DROP perf_total_errors;
ALTER TABLE <keyspace>.sct_test_run DROP stress_cmd;
ALTER TABLE <keyspace>.sct_test_run DROP histograms;
ALTER TABLE <keyspace>.sct_test_run DROP test_name;
ALTER TABLE <keyspace>.sct_test_run DROP packages;
ALTER TABLE <keyspace>.sct_test_run DROP events;
ALTER TABLE <keyspace>.sct_test_run DROP nemesis_data;
ALTER TABLE <keyspace>.sct_test_run DROP allocated_resources;
ALTER TABLE <keyspace>.sct_test_run DROP spot_terminated;
ALTER TABLE <keyspace>.sct_test_run DROP stress_commands;
```

Then, one statement per type that is present and unreferenced:

```sql
DROP TYPE <keyspace>.performance_hdrhistogram;
DROP TYPE <keyspace>.packageversion_v2;
DROP TYPE <keyspace>.eventsbyseverity;
DROP TYPE <keyspace>.nemesisruninfo;
DROP TYPE <keyspace>.cloudresource_v3;
DROP TYPE <keyspace>.stress_command;
```

The `stress_command` type is unrelated to the `stress_command` table, which
stays.

The removed routes:

```
POST /api/v1/client/sct/{run_id}/performance/submit   # body: {"performance_results": {...}}
GET  /api/v1/client/sct/{run_id}/performance/history
```

The run response, `GET /api/v1/run/scylla-cluster-tests/{run_id}`, loses these
keys: `perf_op_rate_average`, `perf_op_rate_total`, `perf_avg_latency_99th`,
`perf_avg_latency_mean`, `perf_total_errors`, `stress_cmd`, `histograms` and
`test_name`. Every other key is unchanged, the Gemini keys and `subtest_name`
included.

The Summary widget's versioned runs,
`GET /api/v1/views/widgets/summary/versioned_runs?view_id=…`, read the run's
`test_name` as the name of each test. In production that column is always
null, so the widget fell back to the last segment of `build_id`. The server
now sends that segment as the name:

```json
{"status": "ok", "response": {
  "versions": {"2026.1.0-20261102-a1b2c3": {"<test_id>": {"test_longevity": {"run_id": "…", "build_id": "…", "build_number": 412, "status": "passed", "started_by": "…"}}}},
  "test_info": {"<test_id>": {"name": "longevity-10gb-3h-test", "build_id": "scylla-master/longevity/longevity-10gb-3h-test"}}
}}
```

### Module API

Removed from the client package:

```python
class ArgusSCTClient:
    def submit_performance_results(self, performance_results: PerformanceResultsRequest) -> None: ...

class PerformanceResultsRequest(TypedDict): ...
class RawHDRHistogram(TypedDict): ...
```

## Risks

| Risk | Response |
|---|---|
| The drop runs while a worker still runs the old code | The rollout order. Confirm all four workers before the script |
| A reader of a dropped column is missed | A repository-wide search for every column name, the backend, frontend and CLI suites, and a run page check against the dropped schema |
| `sync-models` re-adds a column or re-creates a type | It only adds declared fields and types. Both leave the model in this change |
| An old SCT branch posts to the perf route | Nothing in SCT calls it. A 404 would only be logged by the client |
| Historical perf numbers and HDR histograms are lost | No reader remains. Generic results hold the performance data SCT sends today |

## Deferred work

- The Gemini columns, `subtest_name`, `/gemini/submit`,
  `submit_gemini_results` and the Gemini tab go once SCT stops calling
  `argus_collect_gemini_results`. The script design above takes more columns
  by extending its list.

## Decisions

- The Gemini columns stay because SCT master still submits them. (spec)
- One script drops the perf columns and every earlier leftover, so the table
  ends up matching the model whatever state a keyspace starts in. (spec)
- The script drops the six types that only the dropped columns named, which
  completes the `DROP TYPE` that ARGUS-56 deferred. (spec)
- `test_name` goes with the perf columns, since only the perf submission
  wrote it. The CLI `Test` row goes with it. (spec)
- The Summary widget gets its test name from the server, which takes the last
  segment of `build_id`, the name the widget already showed. (build)
