# QATOOLS-234 — Monitored jobs for Zeus autoinvestigation

## Overview

A new table holds one row per monitored test. Admins fill it from a new
Admin Panel section with four pickers: the release grid, search, a release
plan, and a view. Each picker sends test, group, plan or view ids to one
admin endpoint. The server expands them to enabled tests and stores a row
per test. Zeus reads the list from `GET /api/v1/jobs/monitored` with its API
token. It looks up one job by build id, or gets a summary of several jobs,
through two more read routes under `/api/v1/jobs`. Every route returns the
same job item, built when it is read from the current test, group and
release.

## Constraints

- Release ids are never accepted. A release can reach the list only through
  the tests of a plan or a view that an admin picked.
- A row carries only the test id. Tests move between groups and releases,
  so a copied group or release would go stale.
- The list stays small, in the hundreds. A full read of the table serves
  both the admin list and Zeus.

## Design

```mermaid
sequenceDiagram
    participant UI as Admin Panel
    participant A as Admin API
    participant S as MonitoredJobsService
    participant DB as ScyllaDB
    UI->>A: POST /monitored/add {test_ids, group_ids, plan_ids, view_ids}
    A->>S: add
    S->>DB: plans → tests + groups, views → tests, groups → tests
    S->>DB: drop disabled and present tests, write new rows
    S-->>UI: {added, already, skipped_disabled}
```

```mermaid
sequenceDiagram
    participant Z as Zeus
    participant J as Jobs API
    participant S as MonitoredJobsService
    participant DB as ScyllaDB
    Z->>J: GET /api/v1/jobs/monitored (token)
    J->>S: monitored_items
    S->>DB: all rows, tests by id, groups and releases by id
    S-->>Z: {items: [job item]}
    Z->>J: POST /api/v1/jobs/summary {build_ids}
    J->>S: summary
    S->>DB: test by build_system_id, last runs from the build_id partition
    S-->>Z: {jobs, missing}
```

The Admin Panel section `/admin/autoinvestigation` lists the rows. The list
is grouped by release, then group, paginated on the server, and built from
flexbox components, not a table. A group header carries a checkbox that
selects every monitored test of the group, on every page. A bulk Remove
takes the selected tests and groups.

Expansion rules:

| Input | Becomes |
|---|---|
| test id | that test |
| group id | the tests of the group at this moment |
| plan id | the plan's tests and the tests of its groups |
| view id | the view's resolved tests |
| any test with `enabled = false` | skipped, counted in `skipped_disabled` |
| a test already monitored | left alone, counted in `already` |

Removing a group removes every monitored test whose current group is that
group. Deleting a test, a group with its tests, or a release in the
release manager deletes the rows of those tests.

| Condition | Behavior |
|---|---|
| A row's test no longer exists | The read skips the row |
| A test has no `build_system_url` | `jenkins_url` is built from `JENKINS_URL` and `build_system_id` |
| Neither is available | `jenkins_url` is `null` |
| A build id in a lookup matches no test | It is listed in `missing`. The by-build route raises `APIException` |
| More than 100 build ids | `DataValidationError` |
| A non-admin calls an admin route | 403, as every admin route does |

## Contracts

### Outputs

The table:

```sql
CREATE TABLE argus_monitored_test_v1 (
    test_id uuid PRIMARY KEY,
    added_by uuid,
    added_at timestamp,
    source text      -- grid | search | plan:<id> | view:<id>
);
```

The job item. Every route below returns it:

```json
{
  "test_id": "8f2c…",
  "build_id": "scylla-master/longevity/longevity-100gb-4h-test",
  "name": "longevity-100gb-4h-test",
  "pretty_name": "Longevity 100GB 4h",
  "plugin_name": "scylla-cluster-tests",
  "enabled": true,
  "test_metadata": {},
  "group": {"id": "…", "name": "longevity", "pretty_name": "Longevity"},
  "release": {"id": "…", "name": "scylla-master"},
  "argus_url": "https://argus.scylladb.com/test/8f2c…/runs",
  "jenkins_url": "https://jenkins.scylladb.com/job/scylla-master/job/longevity/job/longevity-100gb-4h-test/",
  "monitored": true,
  "added_by": "…",
  "added_at": "2026-12-03T10:00:00Z"
}
```

`added_by` and `added_at` are `null` when `monitored` is `false`.

Zeus routes, under `/api/v1/jobs`. Each takes `Depends(api_current_user)`,
so the `Authorization: token <t>` header works. Responses use the
`APIResponse` envelope.

```
GET  /api/v1/jobs/monitored
  → {"items": [job item]}                     # enabled tests only, no paging

GET  /api/v1/jobs/by-build/{build_id:path}
  → job item

POST /api/v1/jobs/summary
  {"build_ids": ["scylla-master/tier1/…", …], "runs": 5}   # runs 1..20, ≤100 ids
  → {"jobs": [job item + {"last_runs": [
        {"run_id", "build_number", "status", "investigation_status",
         "start_time", "end_time", "url"}]}],
     "missing": ["unknown/build/id"]}
```

`url` in a run is the absolute `/test/{build_id}/{build_number}` page.

Admin routes, under `/admin/api/v1/monitored`, with the Admin role:

```
GET  /admin/api/v1/monitored?query=&releaseId=&offset=0&limit=50
  → {"items": [job item], "total": 123}       # sorted release, group, test

POST /admin/api/v1/monitored/add
  {"test_ids": [], "group_ids": [], "plan_ids": [], "view_ids": [], "source": "grid"}
  → {"added": 12, "already": 3, "skipped_disabled": 1}

POST /admin/api/v1/monitored/remove
  {"test_ids": [], "group_ids": []}
  → {"removed": 15}
```

### Module API

```python
class MonitoredJobsService:
    async def add(self, user: User, test_ids: list[UUID], group_ids: list[UUID],
                  plan_ids: list[UUID], view_ids: list[UUID], source: str) -> dict[str, int]: ...
    async def remove(self, test_ids: list[UUID], group_ids: list[UUID]) -> int: ...
    async def forget_tests(self, test_ids: list[UUID]) -> None: ...
    async def list_items(self, query: str, release_id: UUID | None,
                         offset: int, limit: int) -> dict: ...
    async def monitored_items(self) -> list[dict]: ...
    async def by_build(self, build_id: str) -> dict: ...
    async def summary(self, build_ids: list[str], runs: int) -> dict: ...
```

`ReleaseManagerService` calls `forget_tests` from its delete paths.

## Risks

| Risk | Response |
|---|---|
| A view built from a whole release adds its releng tests | The add reports the count and the list shows every test; an admin removes the unwanted ones. No release control exists |
| A group enabled once misses its later tests | Stated in the intent. The group header shows the count so a drift is visible |
| The release grid shows only groups with stats | The search and plan pickers cover the rest |

## Deferred work

- Zeus reads `/api/v1/jobs/monitored` in place of `config/monitored_jobs.json`.
  That change lives in the Zeus repository. The item keeps `jenkins_url`
  for it.

## Decisions

- A group enable stores one row per test of the group at that moment. It
  follows the issue: a group is a shortcut to enabling its tests. (spec)
- Zeus gets a flat list of tests, and Zeus decides how to poll Jenkins. (spec)
- The by-build lookup lives under `/jobs/by-build/` and not under `/test/`,
  so the greedy path converter does not meet `/test/{test_id}/runs`. (spec)
- Only admins change the list. It drives an external agent for every
  team. (spec)
- Rows are deleted and not flagged: the list has no history to keep. (spec)
