# ARGUS-30 — Move a job and its history to another build id

## Problem

A test in Argus is bound to its Jenkins job by the job path, the
`build_system_id` of the test. Every plugin run table is partitioned by that
path, and the runs page reads a test's runs by it. When a job moves or is
renamed in Jenkins, the binding breaks, and Argus offers no way to repair it:

- The Jenkins scan matches tests by the job path. A renamed job comes back
  as a new, empty test, and the old test keeps the whole history under a path
  that no longer receives runs.
- A clone into a path that an existing test already holds fails with "job
  already exists". Renaming the old job in Jenkins to free the path leaves
  Argus and Jenkins out of step, and the next run of the new job fails to
  submit with "Run not found".
- An admin can change the `build_system_id` of a test in the release
  manager. The runs stay in the partition of the old path, so the test shows
  no history afterwards. Only SCT runs that already sit under the new path
  are re-attached, and the runs of the other plugins are not touched.
- Rows that point at the test by its id (results, issue links, comments,
  events, pytest results, views, release plans, planner comments) and cost
  rollups that carry the path are left as they were. Release snapshots keep
  the old path until they are rebuilt.

The user has to negotiate these steps by hand, in Jenkins and in Argus, and
history is lost or split along the way.

## Who it affects

- Engineers who rename, move or clone Jenkins jobs of a release and want the
  history of the job to follow it in Argus.
- Release owners who read the runs page, the release dashboard, views and
  release plans of a release whose jobs moved.
- Every test source that reports runs through the plugin layer: SCT, generic
  (dtest, pytest), driver matrix and sirenada.

## Evidence

ARGUS-30, migrated from
[scylladb/argus#543](https://github.com/scylladb/argus/issues/543):

> To prevent issues such as #526 from occuring, I propose adding a "Move job"
> button to jobs available to the user inside Argus. The button will move the
> job (preserving the runs in both Jenkins and Argus) and gracefully rename
> itself, without user having to manually negotiate the steps.
>
> Note: we do want to save the history of that job in Argus (and maybe in
> jenkins as well)

[scylladb/argus#526](https://github.com/scylladb/argus/issues/526):

> First cloned the job via jenkins UI. After jenkins run failed, I did clone
> via argus UI. It said `job already exists`. Then renamed the existing job as
> `OLD_scylla-enterprise-perf-regression-latency-650gb-elasticity` and cloned
> again. clone succeeded and while running the job, it failed message:
>
> `argus.client.base.ArgusClientError: ('API Error encountered using endpoint: POST /api/v1/client/sct/27fc85e6-772f-4b14-a297-bc7a79384843/packages/submit', 'Run not found')`

`argus/backend/service/release_manager.py`, the admin edit of a test re-points
only SCT runs found under the new path:

```python
    async def move_test_runs(self, test: ArgusTest) -> None:
        runs = await SCTTestRun.find(build_id=test.build_system_id).only("build_id", "start_time", "id", "release_id") \
            .values_list("build_id", "start_time", "id", "release_id").consistency("ONE").all()
        for build_id, start_time, run_id, old_release_id in runs:
            await SCTTestRun.find(build_id=build_id, start_time=start_time).update(
                test_id=test.id, group_id=test.group_id, release_id=test.release_id)
```

`argus/backend/service/build_system_monitor.py`, the Jenkins scan matches a
job to a test by its path only:

```python
                    saved_test = first(self._existing_tests, job["fullname"], key=lambda t: t.build_system_id)
```

## What good looks like

- On a release marked user editable, the runs page of a test offers a move
  action next to its existing actions.
- A user can move a job into another existing job, or to a build id typed by
  hand. Both releases involved must be user editable.
- Before the move, the user sees which rows change: the test rows and run
  rows themselves, and every reference that will be updated with them.
- After the move, the runs, their results, issue links, comments and cost
  rollups appear under the target job, links by build id and build number
  resolve under the new path, and views, release plans and release dashboards
  show the moved history.
- When the job is renamed to a new path, its Jenkins job moves with it and
  keeps its builds. When it is merged into another existing job, its Jenkins
  job is deleted, so the Jenkins scan does not bring the empty job back.
- The same move is available from the command line, for a job addressed by
  its path.

## Out of scope

- Old links by build id and build number already sent in emails or chat
  messages. They keep pointing at the old path.
- The admin edit of a test in the release manager. It keeps its current
  behaviour, and a follow-up issue covers routing it through the move.
- Merging build histories in Jenkins. The builds of a merged job are not
  copied into the target job in Jenkins.
- Moving a whole group of jobs at once.
