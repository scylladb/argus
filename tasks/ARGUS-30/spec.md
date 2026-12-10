# ARGUS-30 — Move a job and its history to another build id

## Overview

The runs page of a test on a user editable release gets a "Move job" button.
It opens a modal with two modes: pick an existing job (simple), or type a
build id (advanced). Each choice asks the backend for a preview. The preview
lists the primary rows that move (the test rows and every run row) and every
reference that is updated with them, along with build number collisions,
the Jenkins action, warnings and blockers. Confirming runs the move.

The move is one of two kinds:
- **Merge.** The target build id belongs to an existing test. The runs and
  every reference of the source test are re-pointed to the target test, and
  the source test is deleted, with its Jenkins job.
- **Rename.** No test has the target build id. The source test keeps its id,
  release and group, takes the new build id, and its Jenkins job is renamed
  or moved to the new path.

The command line tool gets `argus test move`. It addresses the source test by
its build id, takes the target build id, prints the same preview, and runs the
same move after a confirmation.

## Constraints

- The run tables are partitioned by `build_id`. Moving a run is a write of
  the full row under the new key, then a delete of the old row. ScyllaDB has
  no transaction across rows, so a move that stops halfway must finish when
  it is run again.
- No new table and no new index. Views and release plans that hold a test
  are found with `tests CONTAINS` filtering; plans by their release, views by
  a filtered scan, since both tables hold hundreds of rows at most.
- A run keeps its id. Every table keyed by the run id (events, nemeses,
  resources, packages, stress commands, junit reports, run cost, run
  configuration, embeddings, issue links) stays as it is.
- The preview and the move compute the change set with the same code, so
  the preview shows exactly what the move writes.
- A rename changes Jenkins before Argus, so a failed Jenkins rename leaves
  Argus untouched. A merge deletes the source Jenkins job after the runs and
  references moved and before the source test is deleted, so a failed delete
  leaves the source test in place, and the same move run again finishes it.

## Design

Components:

- **Runs page** (`TestRunsSelector`): shows the button when the release of
  the test is user editable, and opens the move modal.
- **Move modal**: the two modes, the preview, the confirmation. The simple
  mode reuses the planner test search across all releases.
- **Test move service** (new, backend): resolves the target, builds the
  change set, checks the blockers, and runs the move.
- **Command line** (`argus test move`): resolves the source build id from
  its flags, prints the preview, refuses on blockers, asks for confirmation,
  and moves.
- **Jenkins service**: renames a job inside its folder, or moves it to
  another folder with the Folders plugin relocation action, which keeps the
  builds. Deletes a job.
- **Existing services reused**: the run gathering of the release cleanup
  (runs by test id or by build id across every plugin), the cost rollup
  relocation, snapshot invalidation, version and image indexing, and test
  deletion in the release manager.

```mermaid
sequenceDiagram
    actor U as User
    participant M as Move modal or CLI
    participant A as API
    participant S as Test move service
    participant J as Jenkins
    participant D as ScyllaDB
    U->>M: pick a job / type a build id
    M->>A: POST /test/{test}/move/preview
    A->>S: plan(source, target)
    S->>D: read tests, releases, runs, references
    S->>J: source job, target job and folder exist?
    S-->>M: MovePreview
    U->>M: Move
    M->>A: POST /test/{test}/move
    A->>S: move(source, target)
    S->>S: plan again, refuse on blockers
    S->>J: rename or move the job (rename, job present)
    S->>D: copy runs under the new key, delete the old rows
    S->>D: relocate cost rollups
    S->>D: re-point references (merge)
    S->>J: delete the source job (merge, job present)
    S->>D: update or delete the source test
    S->>D: invalidate snapshots of both releases
    S-->>M: MoveResult
```

Resolving the target:

```mermaid
flowchart TD
    R[Request] -->|targetTestId| T[Target test]
    R -->|buildId| L{A test has this build id?}
    L -->|yes| T
    L -->|no| RN[Rename]
    T --> SAME{Same as source?}
    SAME -->|yes| B[Blocker]
    SAME -->|no| MG[Merge]
```

What each kind changes:

| Rows | Merge | Rename |
|---|---|---|
| Source test | deleted | `build_system_id`, `build_system_url` set |
| Source Jenkins job | deleted with its builds | renamed or relocated, builds kept |
| Run rows (every plugin) | re-keyed to the target `build_id`; `test_id`, `group_id`, `release_id` of the target; `build_job_url` kept | re-keyed to the new `build_id`; `build_job_url` rewritten to the new job URL |
| Cost rollup | relocated from the run | relocated from the run |
| Issue links, run comments, events, pytest results (both tables) | `test_id`, `group_id`, `release_id` of the target | unchanged |
| Result tables, best results, graph views | re-keyed to the target test id | unchanged |
| Views | source test id replaced by the target's, no duplicates | unchanged |
| Release plans of the source release | same release: source test id replaced by the target's, no duplicates, assignee and option keys follow; another release: source test id dropped | unchanged |
| Planner comments | moved to the target release, group and test | unchanged |
| Distinct versions and images | target release re-indexed when the release changes | unchanged |
| Release snapshots and summaries | invalidated, source and target release | invalidated, the release |

Rules:

- **Runs.** A run is gathered when its `test_id` is the source test or its
  `build_id` is the source build id, in every plugin table. A run already
  under the target `build_id` is skipped, which makes a re-run finish a
  partial move.
- **Build number collisions.** Merged runs may share a build number with
  target runs. The preview lists them, and the move goes ahead.
- **Result table name collisions.** When both tests hold a result table of
  the same name, the target metadata row is kept and the data rows of both
  are kept under the target.
- **Planner comment collisions.** The target comment is kept.
- **Release plans across releases.** A plan belongs to one release, so a
  merge into another release drops the source test from the plans of the
  source release. The preview names those plans.
- **Jenkins, rename.** Decided by which of the two jobs Jenkins holds:

  | Source job | Target job | Action |
  |---|---|---|
  | present | missing | `rename` in the same folder, `relocate` to another folder; a missing target folder is a blocker |
  | missing | present | `already-moved`: Jenkins step skipped, run links rewritten to the target job |
  | missing | missing | `skip-missing`: only Argus changes, run links kept |
  | present | present | blocker |
- **Jenkins, merge.** When Jenkins holds the source job, the move deletes
  it with its builds (`delete`), and the preview warns that links from the
  moved runs to those builds stop working. A missing source job is
  `skip-missing`. The target job is never touched.

Blockers, checked by the preview and again by the move:

| Condition | Behavior |
|---|---|
| The source or the target release is not user editable | Blocker, the move is refused |
| The target is the source | Blocker |
| The target job has no build id | Blocker |
| Both tests have a plugin and the plugins differ | Blocker |
| Rename: the parent folder of the new path is missing in Jenkins | Blocker |
| Rename: Jenkins holds jobs at both paths | Blocker |
| Jenkins cannot be reached | Blocker |
| The build id is empty, starts or ends with `/`, or holds `//` | Validation error, the error envelope |
| Both or neither of the target test and the build id are given | Validation error, the error envelope |

Failures during the move:

| Condition | Behavior |
|---|---|
| Jenkins rename or relocation fails | Error returned, nothing written in Argus |
| Merge: the Jenkins delete fails | Error returned after the runs and references moved; the source test stays, and re-running the move deletes the job and the test |
| A database write fails after Jenkins moved | Error returned with the step; re-running the move with the same target finishes it |
| A cost rollup write fails | Logged, the move goes on (the guarded relocation of today) |

## Contracts

### Inputs

```
python-jenkins  get_job_info(name)            # fields: url, fullName
python-jenkins  rename_job(from_name, to_name) # same parent folder
python-jenkins  delete_job(name)              # a job already gone counts as deleted
POST {job_url}move/move   destination=/<folder>/<subfolder>   # Folders plugin relocation
```

### Outputs

Both endpoints take the same body and need a logged-in user. `{test}` is
the source test id or its build id. Exactly one of the two fields is set.

```
POST /api/v1/test/{test}/move/preview
POST /api/v1/test/{test}/move
{"targetTestId": "<uuid>"}  |  {"buildId": "scylla-master/longevity/new-name"}
```

The command line tool:

```
argus test move (--build-id <build id> | --release <name> --test <ref>) --to <build id> [--dry-run | --yes]
```

It prints the preview (tables, or the JSON of `MovePreview` with `--json`),
exits with an error on blockers, stops after the preview with `--dry-run`,
asks for confirmation unless `--yes` is given, then prints `MoveResult`.

The preview response, inside the usual `{"status": "ok", "response": ...}`:

```python
class MoveTestRef(BaseModel):
    id: UUID | None            # None for a rename target
    build_id: str
    name: str
    release: str
    group: str
    plugin_name: str | None

class MoveRun(BaseModel):
    id: UUID
    plugin_name: str
    build_number: int | None
    start_time: datetime

class MoveReference(BaseModel):
    table: str                 # e.g. "issue links", "views"
    count: int
    names: list[str] = []      # view, plan and result table names

class MoveJenkins(BaseModel):
    action: Literal["rename", "relocate", "delete", "already-moved", "skip-missing", "none"]
    source: str | None
    target: str | None
    note: str | None = None

class MovePreview(BaseModel):
    mode: Literal["merge", "rename"]
    source: MoveTestRef
    target: MoveTestRef
    runs: list[MoveRun]                 # primary rows
    references: list[MoveReference]
    build_number_collisions: list[int]
    jenkins: MoveJenkins
    warnings: list[str]
    blockers: list[str]
```

`references` lists a table only when the move changes at least one of its
rows. The tables are: `cost rollups`, `release snapshots`, and on a merge
`issue links`, `run comments`, `events`, `pytest results`, `result tables`,
`result tables kept from the target`, `graph views`, `views`,
`release plans` or `release plans losing the job`, `planner comments`, and
`version and image index` when the release changes.

The move response:

```python
class MoveResult(BaseModel):
    mode: Literal["merge", "rename"]
    test_id: UUID              # the test that holds the runs now
    build_id: str
    runs_moved: int
```

The move refuses a request whose preview has blockers. It answers the
error envelope of the API (`{"status": "error", "response": {"message": ...}}`,
HTTP 200), with the blockers joined into the message, and writes nothing.
The move error is an `APIException`.

### Module API

```python
class TestMoveError(APIException): ...

class TestMoveService:
    # test_ref: the source test id or its build id
    async def preview(self, test_ref: str, target_test_id: UUID | None, build_id: str | None) -> MovePreview: ...
    async def move(self, test_ref: str, target_test_id: UUID | None, build_id: str | None, user: User) -> MoveResult: ...

class JenkinsService:
    async def job_exists(self, name: str) -> bool: ...
    async def job_url(self, name: str) -> str: ...
    async def move_job(self, old_name: str, new_name: str) -> dict: ...   # returns the new job info
    async def delete_job(self, name: str) -> None: ...
```

## Risks

| Risk | Response |
|---|---|
| A move stops halfway: some runs under the new key, the test not yet updated | Every step is idempotent and gathers by test id or build id, so the same move run again finishes it |
| The Jenkins account lacks the permission to rename or relocate | Error before any Argus write; the user can rename the job in Jenkins and run the move again, which then skips the Jenkins step |
| The Jenkins account lacks the permission to delete | Error after the runs moved, the source test stays; the user can delete the job in Jenkins and run the move again, which then skips the Jenkins step |
| A merge deletes the Jenkins builds and logs of the source job | Accepted: the runs keep their Argus logs and results; the preview warns before the move |
| The relocation endpoint of the Folders plugin differs from the one assumed | Checked against the plugin source, and covered by tests on a fake Jenkins tree; not yet run against a real Jenkins |
| Two users move the same test at once | Both gather the same runs; the second copy writes the same rows and the delete is a no-op. Accepted |
| A merge into a test of another plugin would hide runs | Blocked when both plugins are set and differ |
| A merge of a generic job with many pytest results rewrites each result row | Keys only, with bounded concurrency; a rename rewrites none, since the test id stays |
| Old by-build links in emails and chat point at the old path | Accepted, see the intent |

## Deferred work

- The admin edit of a test in the release manager changes the build id
  without moving the runs. A follow-up issue routes it through this service.
  The service API takes a test id or build id and a target, so the admin
  path can call it as is.

## Decisions

- Simple mode merges into an existing job and deletes the source test.
  (spec)
- Build number collisions are allowed and listed in the preview. (spec)
- An advanced build id that no test holds renames the source test in place,
  keeping its id, release and group. (spec)
- A rename also renames or relocates the Jenkins job, keeping its builds.
  (spec)
- A merge deletes the source Jenkins job with its builds, so the Jenkins
  scan does not bring the source test back; the target job is left alone.
  (spec)
- Any logged-in user may move, when the source and target releases are both
  user editable. (spec)
- On a merge, runs keep their `build_job_url`. The links stop resolving
  once the source job is deleted, and the preview says so. (build)
- A cross-release merge drops the source test from the plans of its
  release, since a plan holds tests of its own release only. (spec)
- A Jenkins job already renamed by hand is followed, not refused: the
  rename takes the URL of the job Jenkins holds at the new path. (build)
- A Jenkins lookup that fails is a blocker, so a Jenkins outage never reads
  as a missing job. (build)
- The command line tool moves a test with `argus test move`, through the
  same endpoints. (spec)
- The move endpoints take the source test by id or by build id, so the
  command line tool needs no test id lookup, which would depend on the
  release name leading the build id. (build)
