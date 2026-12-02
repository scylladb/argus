# ARGUS-9 — Unneeded columns stay on the SCT run row

## Problem

`sct_test_run` carries columns that nothing writes or reads any more, and
the model still declares some of them.

The performance columns belong to a submission path that no client uses.
`POST /api/v1/client/sct/{run_id}/performance/submit` writes
`perf_op_rate_average`, `perf_op_rate_total`, `perf_avg_latency_99th`,
`perf_avg_latency_mean`, `perf_total_errors`, `stress_cmd`, `histograms` and
`test_name`, and sets `subtest_name` to `performance`. SCT stopped calling it.
Performance results now arrive as generic results. The model, the route, the
performance history route, the client method, the run page's Performance tab
and the CLI run model all still carry these columns. Every full-row save of an
SCT run writes them back as nulls.

Earlier tasks took other columns off the model and deferred the DDL.
ARGUS-56 moved `events`, `nemesis_data` and `allocated_resources` to tables.
ARGUS-8 moved `packages` to `sct_package`. Both left the columns in the
database and their user-defined types in the keyspace. The table also still
holds `spot_terminated` and `stress_commands`, which the model no longer
declares. Each of these columns is read as part of the row and kept on disk,
and each type stays in the keyspace because a column still names it.

## Who it affects

- Maintainers of the SCT plugin, the client, the CLI and the run page, who
  keep code for data no source sends.
- Every SCT run whose row is saved, read, or listed.
- Whoever runs schema changes, because the live table and the model disagree
  on which columns exist.

## Evidence

Jira ARGUS-9, "Drop unneeded columns from SCT table", status In Progress:

> Gemini related fields, performance metrics and soon also events are not needed anymore - can be dropped.

The performance fields on the model, `argus/backend/plugins/sct/testrun.py:253-260`:

```python
    perf_op_rate_average: Annotated[Optional[float], Double()] = None
    ...
    stress_cmd: Optional[str] = None

    histograms: list[Annotated[dict[str, PerformanceHDRHistogram], Frozen()]] = Field(default_factory=list)
```

The routes, `argus/backend/plugins/sct/controller.py:307` and `:320`:

```python
@router.post("/{run_id}/performance/submit",
@router.get("/{run_id}/performance/history", name="api.client_api.sct_api.sct_get_performance_history")
```

No SCT caller: a code search of `scylladb/scylla-cluster-tests` for
`submit_performance_results` finds only its vendored client,
`argus/client/sct/client.py`.

The stored data on the dev cluster (`argus_tablets`): of 14,990 SCT runs,
none has `subtest_name = 'performance'`. `test_name` is set on 1,020 runs, and
all of them come from the dev seed scripts (`dev-db/bulk_seed_runs.py:98`,
`dev-db/seed_data.py:413`).

The live columns of `sct_test_run` on the dev cluster that the model does not
declare:

```
 allocated_resources |  list<frozen<cloudresource_v3>>
              events |  list<frozen<eventsbyseverity>>
        nemesis_data |  list<frozen<nemesisruninfo>>
            packages |  list<frozen<packageversion_v2>>
     spot_terminated |  boolean
     stress_commands |  list<frozen<stress_command>>
```

The deferred drops. `tasks/ARGUS-56/spec.md`, section Deferred work:

> The CQL user-defined types `cloudresource_v3`, `eventsbyseverity` and the
> nemesis run info type stay in the keyspace. A `DROP TYPE` is only possible once
> no table references them, which this change makes true.

`tasks/ARGUS-8/spec.md`, section Deferred work:

> - A script drops `sct_test_run.packages` and the `packageversion_v2` type once
>   the deploy has settled, as `migration_2026-05-08_drop_columns.py` did for the
>   nemesis and resource columns.

## What good looks like

- The SCT run model, the API, the client, the CLI and the run page carry no
  performance column, route, method, field or tab.
- After the drop script runs, `sct_test_run` holds only the columns the model
  declares, plus the Gemini columns.
- The user-defined types that no column names any more are gone from the
  keyspace.
- A run that once had performance results still opens and shows its other
  data.
- Running the drop script a second time changes nothing.

## Out of scope

- The Gemini columns, `subtest_name`, the Gemini submission route, the client
  method and the Gemini tab stay. SCT master still calls
  `argus_collect_gemini_results` from `tearDown` (`sdcm/tester.py:4481`). They
  go once SCT stops submitting.
- The stress command route and the `stress_command` table (a separate table
  from the `stress_commands` column) stay.
- Generic results, which replaced the performance submission, are not touched.
- SCT and its vendored client need no change.
