# ARGUS-9 — implementation plan

**Spec:** `tasks/ARGUS-9/spec.md`

A decision during the build that changes what the spec states updates the
spec in the same commit. A line in its `Decisions` section records the
decision when the Design section does not state the reason. This paragraph
stays in every plan built from a spec.

## Rules

**Code**
- Imports sit at the top of the module.
- No comments or docstrings that justify the change. Fix a comment only when
  it became wrong.
- Every Gemini field, route, method, test and tab stays as it is.

**Tests**
- Every backend test with ScyllaDB needs Docker.
- Run Vitest under Node 22:
  `npx -y node@22 node_modules/vitest/vitest.mjs run`.
- The change removes behavior, so Tasks 1 and 2 add no test. Their check is
  the existing suites plus the search in Task 4.

**Commits**
- The commitlint header has the form `<type>(<scope>): …`, the scope has at
  least 5 characters, and the header is at most 72 characters.
- The body has at least 30 characters.
- The last line is `Task: ARGUS-9`.
- No Co-Authored-By line.
- `git add` takes explicit paths only, and `git rm` for deleted files.
- Commit through `uv run git commit`.

## Task 1 — Remove the performance submission

One commit. The Performance tab calls the history route, so the route and the
tab go together.

**Files:**
- Modify: `argus/backend/plugins/sct/testrun.py`. Drop the fields
  `test_name` (~216), `perf_op_rate_average`, `perf_op_rate_total`,
  `perf_avg_latency_99th`, `perf_avg_latency_mean`, `perf_total_errors`,
  `stress_cmd` and `histograms` (~252–260), with their `# Performance fields`
  comment. Drop `SubtestType.PERFORMANCE`, `get_perf_results_for_test_name`
  (~350–356), and the `PerformanceHDRHistogram`, `Double` and `Frozen`
  imports once nothing uses them.
- Modify: `argus/backend/plugins/sct/service.py`. Drop
  `submit_performance_results` (~221–335) and
  `get_performance_history_for_test` (~337–346), plus the imports that become
  unused: `math`, `PerformanceHDRHistogram`, `PerformanceResultsRequest`.
- Modify: `argus/backend/plugins/sct/controller.py`. Drop
  `PerformanceResultsRequest` (~66), the routes `/{run_id}/performance/submit`
  (~307) and `/{run_id}/performance/history` (~320).
- Modify: `argus/backend/plugins/sct/udt.py`. Drop `PerformanceHDRHistogram`.
- Modify: `argus/backend/plugins/sct/plugin.py`. Drop it from the imports and
  from `all_types`.
- Modify: `argus/client/sct/client.py`. Drop
  `Routes.SUBMIT_PERFORMANCE_RESULTS`, `submit_performance_results` and the
  `PerformanceResultsRequest` import.
- Modify: `argus/common/sct_types.py`. Drop `PerformanceResultsRequest` and
  `RawHDRHistogram`.
- Delete: `frontend/TestRun/SCTSubTests/Performance/PerformanceTabBodyComponent.svelte`.
- Modify: `frontend/TestRun/SCTSubTests/Subtest.js`. Drop the `PERFORMANCE`
  entries and the import. Drop `faChartSimple` from any icon map only when
  nothing else uses it.
- Modify: `dev-db/bulk_seed_runs.py:98` and `dev-db/seed_data.py:413`. Stop
  setting `test_name`.
- Test: `argus/backend/tests/sct_api/test_sct_api.py`. Drop
  `_submit_latency_results` and `test_latency_regression_fails_the_run`
  (~738–763), and the note about skipping the performance endpoints
  (~802–805).
- Test: `argus/backend/tests/integration/test_sct_methods.py`. Drop the
  `submit_performance_results` sentences from the module docstring.

- [ ] Make the changes above.
- [ ] Search the repository (Task 4, step 1) and clear every hit outside
  `tasks/` and `docs/plans/archive`.
- [ ] Run the verify sequence from the `Commands` section of `CLAUDE.md`, and
  `yarn build`.
- [ ] Commit `improvement(plugins/sct): remove the performance submission`.

## Task 2 — Remove the perf fields from the CLI run model

**Files:**
- Modify: `cli/internal/models/runs.go`. Drop `PerformanceHDRHistogram`
  (~136–148) and, from `SCTTestRun`, `TestName` (~218) and the perf fields,
  `StressCmd` and `Histograms` (~262–271), with the comment on histograms
  (~213). Drop the `{"Test", r.TestName}` row (~1045), and `TestName` from
  `runDetailsJSON` (~1096) and its construction (~1166).
- Test: `cli/cmd/testrun_get_test.go:24`. Drop `test_name` from the stub run.

- [ ] Make the changes above.
- [ ] Run `make fmt && make lint && go test -race ./...` in `cli/`, with
  `XDG_CACHE_HOME` pointed at a scratch directory.
- [ ] Commit `improvement(cli): drop the perf fields of an SCT run`.

## Task 3 — The drop script

**Files:**
- Create: `scripts/migration/migration_<date>_drop_sct_test_run_columns.py`,
  dated the day it is written.

**Internals:**
- Synchronous, like `migration_2026-05-08_drop_columns.py`: `DB.session`
  from `ScyllaCluster.get()`, `setup_application_logging`, keyspace from
  `DB.config["SCYLLA_KEYSPACE_NAME"]`.
- `COLUMNS_TO_DROP`: the fourteen columns of the spec's `ALTER TABLE` list,
  in that order.
- `TYPES_TO_DROP`: the six types of the spec's `DROP TYPE` list.
- `existing_columns(keyspace, table) -> set[str]` from
  `system_schema.columns`.
- `type_references(keyspace) -> dict[str, list[str]]`: for every type name,
  where it is named. Read `system_schema.columns` (`table.column`) for the
  whole keyspace and `system_schema.types` (`field_types` of the other types).
  Match a name as a whole token with `re.search(rf"\b{name}\b", text)`, so
  `stress_command` never matches `stress_commands`.
- `table_has_rows(table) -> bool`: `SELECT run_id FROM {ks}.{table} LIMIT 1`.
- `migrate()`:
  1. Pick the targets: the columns on the list that are present.
  2. Check the guards before any DDL. Raise `SystemExit` with the reason
     when `packages` is a target and `sct_package` is empty, or `events` is a
     target and `sct_event` is empty.
  3. Run `ALTER TABLE {ks}.sct_test_run DROP {column}` for each target,
     logging each one.
  4. Read the live types and their references again. Run
     `DROP TYPE {ks}.{name}` for each listed type that exists and has no
     reference. Log a skip with the references otherwise.
  5. Log a summary. With nothing to do, say so.
- The module docstring states the rollout order of the spec and the command
  `uv run python scripts/migration/<file>.py`.
- No unit test. No migration script has one. Task 4 checks it.

- [ ] Write the script.
- [ ] Run `uv run pre-commit run --all-files`.
- [ ] Commit `feature(scripts/migration): drop the unneeded sct_test_run columns`.

## Task 4 — Check

No commit. Record the results in the pull request body.

- [ ] Search outside `tasks/` and `docs/plans/archive`. The search must
  print nothing:
  `git grep -nE 'perf_op_rate|perf_avg_latency|perf_total_errors|\bhistograms\b|HDRHistogram|SubtestType.PERFORMANCE|performance/(submit|history)|submit_performance|PerformanceTabBody|PerformanceResultsRequest'`.
  Also confirm by hand that no SCT run code reads `test_name` or
  `stress_cmd`.
- [ ] Copy `sct_test_run` with the columns and types it has on the dev
  cluster into a scratch keyspace (`argus_argus9_scratch`), with a few rows
  in `sct_package` and `sct_event`. Run the script against it twice from a
  scratch directory that holds a copy of `argus_web.yaml` with
  `SCYLLA_KEYSPACE_NAME` set to the scratch keyspace. The config loader reads
  `argus_web.yaml` from the working directory. Delete the copy afterwards.
  The first run drops the
  fourteen columns and six types, and the second logs that there is nothing
  to do. Empty `sct_package`, restore `packages` and confirm the refusal.
  Drop the scratch keyspace.
- [ ] Start the worktree's backend on a free port against the dev cluster,
  which keeps its columns. Open a Gemini run (Gemini tab shown), a normal
  run, and the run list. Run `argus run get <id>` and its `--json` form
  against it.
- [ ] Ask before running the script against the shared dev keyspace.
