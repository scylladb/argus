# ARGUS-35 — Sort the similar events of an SCT event

## Problem

An ERROR or CRITICAL event on the Events tab of an SCT run has a "Find
Similar Events" button. It opens a modal with a table of the runs that
logged a similar event: the build, the start time, the Scylla version, and
the issues linked to that run, each with a button that attaches the issue to
the current run.

The rows come in the order of the similarity search, and the table cannot be
sorted. An engineer who wants the newest runs first, the runs of one
version, or the runs that already carry an issue has to scan every row. The
table does not show the similarity rank either, so the order has no visible
meaning.

On a phone the table does not fit. At a 390 px wide viewport the table is
485 px wide inside a 294 px box. The Version and Issues columns sit behind a
sideways scroll, the build name wraps over five lines, and the start time is
cut off. The issues and their attach buttons, the reason to open the modal,
are the part that is hidden.

## Who it affects

Engineers who triage the errors of an SCT run and look for an existing issue
in runs that failed the same way, on a desktop or on a phone.

## Evidence

ARGUS-35:

> We might want to sort similar events table (inside modal) to be sortable
> by any desired column
>
> Migrated from GitHub issue: https://github.com/scylladb/argus/issues/622

Measured on the dev instance on 2026-12-10, run
`b7499d69-0250-4c07-8b4f-82b6cb9471b1`, six similar events, the open modal:

```
1600 {"rows":7,"tableW":1105,"boxW":1105,"frameW":1153}
390 {"rows":7,"tableW":485,"boxW":294,"frameW":342}
```

## What good looks like

- Each column of the similar events can be sorted, ascending and
  descending, and the similarity order can be restored.
- The similarity rank of each run is visible.
- At a 390 px wide viewport the list does not scroll sideways. The build, the
  start time, the version, and the issues with their attach buttons are all
  visible, and sorting works there too.
- The desktop view keeps the same fields and actions as today.

## Out of scope

- The issues table modal of an event.
- The padding of the shared modal window.
- Which runs the backend returns, and the run info it returns for them.
