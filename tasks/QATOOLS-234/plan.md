# QATOOLS-234 — implementation plan

**Spec:** `tasks/QATOOLS-234/spec.md`

A decision during the build that changes what the spec states updates the
spec in the same commit. A line in its `Decisions` section records the
decision when the Design section does not state the reason. This paragraph
stays in every plan built from a spec.

## Rules

- Backend tests create and read rows through the services or the API, never
  `Model.save()` or `Model.find()` in a test body. They use the `release`,
  `group` and `fake_test` fixtures and `release_manager_service` from
  `argus/backend/tests/conftest.py`.
- Every import sits at the top of the module.
- Services raise `APIException` or `DataValidationError`. They never return
  an error dictionary.
- Frontend: Svelte 5 runes and TS, Bootstrap 5 classes, and flexbox rows,
  not tables. Use `fetchJson` from `Common/ApiUtils` and `postJson` from
  `Chat/chatApi`. Errors go to `sendMessage` from `Stores/AlertStore`.
  Dialogs use `Common/ModalWindow.svelte`, mounted with `{#if}`.
- Run Vitest with Node 22:
  `npx -y node@22 node_modules/vitest/vitest.mjs run <file>`.

## Task 1 — Table, add, remove, and the delete hooks

**Files:**
- Create: `argus/backend/models/monitored.py`
- Modify: `argus/backend/models/web.py` (`USED_MODELS`)
- Create: `argus/backend/service/monitored_jobs.py`
- Modify: `argus/backend/service/release_manager.py` (`delete_group`, `delete_test`, `delete_release`)
- Test: `argus/backend/tests/monitored_jobs/test_monitored_jobs_service.py`

**Internals:**
- `ArgusMonitoredTest(Document)`:
  - Fields: `test_id: Annotated[UUID, PrimaryKey()]`, `added_by: UUID | None`,
    `added_at: datetime` (UTC default), `source: str`.
  - `Settings.name = "argus_monitored_test_v1"`.
- `MonitoredJobsService.add(user, test_ids, group_ids, plan_ids, view_ids, source)`:
  - Plans: `ArgusReleasePlan.find(id__in=…)` adds `plan.tests` and
    `plan.groups`.
  - Views: `UserViewService().resolve_tests_by_id(view.tests)`.
  - Groups: `ArgusTest.find(group_id__in=batch).allow_filtering()`, chunked
    with `util.common.chunk`, as in `PlanningService.trigger_jobs`.
  - Tests: `UserViewService().resolve_tests_by_id`.
  - Disabled tests are dropped. Existing rows are read with
    `ArgusMonitoredTest.find(test_id__in=batch)`. The rest are saved.
  - Returns `{added, already, skipped_disabled}`.
  - A missing plan or view raises `DataValidationError`.
- `remove(test_ids, group_ids) -> int`:
  - A group becomes its current tests.
  - Delete the rows that exist and count them.
- `forget_tests(test_ids)` deletes rows by key. It is called from
  `delete_test`, from `delete_group` when `delete_tests` is true (with the
  ids of the tests it deletes), and from `delete_release` (with the release
  tests).

- [ ] Write the failing tests:
  - A group add stores each enabled test and counts a disabled one in
    `skipped_disabled`.
  - A plan add includes the plan's group tests.
  - A view add stores the view's tests.
  - A second add counts `already`.
  - A remove by group drops every test of the group.
  - `delete_test` and `delete_group` drop the rows.
- [ ] Run them and confirm the failure.
- [ ] Write the smallest change that passes them.
- [ ] Run the verify sequence from the `Commands` section of `CLAUDE.md`.
- [ ] Commit, with the boxes of this task checked.

## Task 2 — Job items, the list, by-build, and summary

**Files:**
- Modify: `argus/backend/service/monitored_jobs.py`
- Test: `argus/backend/tests/monitored_jobs/test_monitored_jobs_service.py`

**Internals:**
- `MonitoredJobsService(base_url: str = "")`. The router passes
  `str(request.base_url)`, as `api.get_run_by_build` does.
- `_jenkins_url(test)` returns:
  - `test.build_system_url` when it is set;
  - else `Config.load_yaml_config().get("JENKINS_URL")` plus
    `"".join(f"/job/{p}" for p in build_system_id.split("/")) + "/"`;
  - else `None`.
- `_items(tests, rows)`:
  - Read groups with `ArgusGroup.find(id__in=…)` and releases with
    `ArgusRelease.find(id__in=…)`, chunked.
  - Build the spec's job item. `argus_url` is
    `{base}/test/{test_id}/runs`.
- `list_items(query, release_id, offset, limit)`:
  - Read all rows and resolve their tests. A row whose test is gone is
    skipped.
  - Filter `release_id` and a case-insensitive `query` over the name,
    pretty name, build id and group name.
  - Sort by release name, group name, test name. Slice. Returns
    `{items, total}`.
- `monitored_items()`: every item whose test is enabled.
- `by_build(build_id)`:
  - Look the test up with `ArgusTest.get(build_system_id=…)`. When it is
    missing, raise `APIException`.
  - Returns an item with `monitored` set from the row.
- `summary(build_ids, runs)`:
  - More than 100 ids, or `runs` outside 1..20, raises
    `DataValidationError`.
  - Look the tests up concurrently.
  - Each found test reads
    `plugin.model.find(build_id=…).only(<run columns>).limit(runs).all()`
    through `TestRunService().get_plugin(test.plugin_name)`.
  - The run `url` is `{base}/test/{build_id}/{build_number}`.

- [ ] Write the failing tests:
  - An item derives `jenkins_url` from `JENKINS_URL` when
    `build_system_url` is empty.
  - `list_items` pages and filters by release and query.
  - `monitored_items` skips a disabled test.
  - `summary` lists an unknown build id in `missing`, returns the last runs
    of a test with an SCT run submitted through `client_service`, and
    refuses 101 ids.
  - `by_build` raises on an unknown id.
- [ ] Run them and confirm the failure.
- [ ] Write the smallest change that passes them.
- [ ] Run the verify sequence from the `Commands` section of `CLAUDE.md`.
- [ ] Commit, with the boxes of this task checked.

## Task 3 — The routes

**Files:**
- Create: `argus/backend/controller/jobs_api.py`
- Modify: `argus/backend/controller/api.py` (include `jobs_api.router`)
- Modify: `argus/backend/controller/admin_api.py`
- Test: `argus/backend/tests/monitored_jobs/test_monitored_jobs_api.py`

**Internals:**
- `jobs_api.router = APIRouter(prefix="/jobs")` with three routes, each
  taking `Depends(api_current_user)`:
  - `GET /monitored`, named `api.jobs_api.monitored_jobs`.
  - `GET /by-build/{build_id:path}`, named `api.jobs_api.job_by_build`.
  - `POST /summary`, named `api.jobs_api.jobs_summary`, with body
    `JobsSummaryRequest {build_ids: list[str], runs: int = 5}`.
- Admin routes, each taking `Depends(admin_user)`:
  - `GET /monitored`, named `admin.admin_api.get_monitored_jobs`, with
    query `query`, `releaseId`, `offset` and `limit` (1..200).
  - `POST /monitored/add`, named `admin.admin_api.add_monitored_jobs`, with
    body `AddMonitoredJobsRequest`.
  - `POST /monitored/remove`, named `admin.admin_api.remove_monitored_jobs`,
    with body `RemoveMonitoredJobsRequest`.

- [ ] Write the failing tests:
  - Add a group through the admin route. List it with paging.
  - Read it from `/api/v1/jobs/monitored`.
  - Look it up by build id.
  - Summarize it.
  - Remove it.
  - A normal user gets 403 on the admin routes (the
    `normal_user_identity` pattern).
  - `anon_client` with no token gets 403 on `/api/v1/jobs/monitored`.
- [ ] Run them and confirm the failure.
- [ ] Write the smallest change that passes them.
- [ ] Run the verify sequence from the `Commands` section of `CLAUDE.md`.
- [ ] Commit, with the boxes of this task checked.

## Task 4 — The Admin Panel list

**Files:**
- Create: `frontend/AdminPanel/MonitoredJobs/monitoredApi.ts`
- Create: `frontend/AdminPanel/MonitoredJobs/MonitoredJobsManager.svelte`
- Create: `frontend/AdminPanel/MonitoredJobs/MonitoredGroupBlock.svelte`
- Create: `frontend/AdminPanel/MonitoredJobs/MonitoredTestRow.svelte`
- Create: `frontend/AdminPanel/MonitoredJobs/MonitoredPager.svelte`
- Modify: `frontend/AdminPanel/AdminPanel.svelte` (route `autoinvestigation`, nav item)
- Test: `frontend/AdminPanel/MonitoredJobs/MonitoredJobsManager.test.ts`

**Internals:**
- `monitoredApi.ts` holds:
  - The `JobItem` type.
  - `listMonitored({query, releaseId, offset, limit})`.
  - `addMonitored(body)`.
  - `removeMonitored(body)`.
- The manager keeps its state in `$state`: `items`, `total`, `page`,
  `query`, `releaseId`, and `selectedTests` and `selectedGroups` as `Set`s.
  - Items are grouped per page with a `$derived`: release, then group.
  - Remove selected confirms in `ConfirmDeleteModal`, posts, and reloads.
- The group block shows a checkbox, the group name and the release, a
  count, and its rows.
- The test row shows a checkbox, the pretty name, the build id, the plugin,
  added and when, a disabled badge, an Argus link and a Jenkins link.
- The pager shows Prev, the numbered pages and Next. It takes `page`,
  `pages` and `onPage`.

- [ ] Write the failing tests:
  - The manager renders the items of page 1.
  - Next requests `offset=50`.
  - A group checkbox puts the group in the remove body.
  - Remove posts `{test_ids, group_ids}`.
- [ ] Run them and confirm the failure.
- [ ] Write the smallest change that passes them.
- [ ] Run the verify sequence from the `Commands` section of `CLAUDE.md`.
- [ ] Commit, with the boxes of this task checked.

## Task 5 — The add pickers

**Files:**
- Create: `frontend/AdminPanel/MonitoredJobs/AddFromGrid.svelte`
- Create: `frontend/AdminPanel/MonitoredJobs/AddFromPlan.svelte`
- Create: `frontend/AdminPanel/MonitoredJobs/AddFromView.svelte`
- Modify: `frontend/AdminPanel/MonitoredJobs/MonitoredJobsManager.svelte`
- Test: `frontend/AdminPanel/MonitoredJobs/AddPickers.test.ts`

**Internals:**
- Each dialog takes `onAdd(body)` and `onClose()`. The manager posts the
  body, reports `added / already / skipped disabled`, and reloads.
- `AddFromGrid`:
  - A release select fed by `GET /api/v1/releases`.
  - Then `ReleasePlannerGridView` with `mode="multi" format="map"
    selectingFor={null}`.
  - `on:gridViewConfirmed` sends `{test_ids, group_ids, source: "grid"}`.
- `AddFromPlan`:
  - A release select, then cards from
    `GET /api/v1/planning/release/{id}/all`, each with its test and group
    counts.
  - Checkbox selection sends `{plan_ids, source: "plan:<id>"}`, where
    `<id>` is the first plan.
- `AddFromView`:
  - Cards from `GET /api/v1/views/all`, with a text filter and a test
    count.
  - Sends `{view_ids, source: "view:<id>"}`.
- Search in the manager toolbar: `SidebarSearch` with `scope={null}`.
  - `onPick` adds a test or group hit with `source: "search"`.
  - A release hit sends an info message and adds nothing.

- [ ] Write the failing tests:
  - Each dialog posts the expected body.
  - The search refuses a release hit.
- [ ] Run them and confirm the failure.
- [ ] Write the smallest change that passes them.
- [ ] Run the verify sequence from the `Commands` section of `CLAUDE.md`.
- [ ] Commit, with the boxes of this task checked.

## Task 6 — Docs

**Files:**
- Create: `docs/monitored_jobs.md`
- Modify: `docs/api_usage.md`
- Modify: `docs/INDEX.md` (`Reference Documents`)
- Modify: `docs/project/architecture.md` (external integrations: Zeus reads the list)

- [ ] Write the docs: the admin section, the expansion rules, and the
  three Zeus routes with the job item.
- [ ] Run the verify sequence from the `Commands` section of `CLAUDE.md`.
- [ ] Commit, with the boxes of this task checked.
