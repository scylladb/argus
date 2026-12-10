# ARGUS-35 — Sort the similar events of an SCT event

## Overview

The similar events modal swaps its `<table>` for a list built from two
Svelte components on Bootstrap flex rows. The list carries the ARIA table
roles, as the Nemesis list on the run page does. Each run shows its
similarity rank, its position in the order the backend returns. A sort
button heads every column, and a click sorts by that column or reverses the
direction. Rank ascending is the default order. Below the `lg` breakpoint the
header becomes a wrapped bar of the same sort buttons, and each row stacks
its fields over two or three lines, so nothing scrolls sideways. The sorting
runs in the browser. The modal loads the run info 20 runs at a time, and a
"Load more" button fetches the next 20 of the runs the search found.

## Constraints

- `/event/similar` keeps its request and response. `/similar_runs_info`
  keeps its response and gains one optional request field, `limit`, so a
  client that omits it gets the answer it got before.
- The similarity order exists only as the order of the
  `/event/similar` response. The rank must be taken before any sort or filter
  touches the array.
- A phone must sort too. The Nemesis list hides its header below `lg`, and
  this list must not.

## Design

`SctSimilarEvents` keeps the button, the two fetches and the modal. After the
first fetch it stamps each event with `rank`, its 1-based position. The
search returns up to 50 runs. The runs-info endpoint answers for at most
`limit` of the run IDs it receives, 20 by default: the runs with linked
issues first, then the rest, each group in rank order. The modal appends the
answered runs to the list. "Load more" sends the run IDs not yet answered,
and it disappears when every run is listed or a page answers none. A gap in
the numbers shows a run not loaded yet, or one whose run info is missing.
`SimilarEventsList` holds the sort state
and renders the header and the rows. A pure module computes the order.
`SimilarEventRow` renders one run.

```mermaid
flowchart LR
    B[Find Similar Events] --> F1["POST /event/similar"]
    F1 -->|rank = position| F2["POST /similar_runs_info, limit 20"]
    F2 -->|append the answered runs| L[SimilarEventsList]
    M[Load more] -->|run IDs not yet answered| F2
    L -->|sort state| S[similarEventsListing]
    S -->|ordered events| R[SimilarEventRow x n]
    H[Header sort button] -->|nextSort| L
```

The sort rules, per column. Every comparison falls back to the rank, so the
order is stable and two equal rows never swap:

| Column | Key | First click | Compares |
|---|---|---|---|
| # | `rank` | ascending | the rank |
| Build | `build` | ascending | `build_job` with numeric collation, then `build_number` |
| Started | `start_time` | descending | the ISO start time |
| Version | `version` | ascending | `compareVersions`, then the full string with numeric collation, so the builds of one release order by build date; `unknown` and a missing version last in both directions |
| Issues | `issues` | descending | the number of linked issues |

A click on the active column reverses its direction. A click on another
column selects it with that column's first-click direction.

The layout, by width:

| Width | Header | Row |
|---|---|---|
| `lg` and up | the column headers, aligned with the cells | one line: rank, build, start time, version, issues |
| below `lg` | a wrapped "Sort by" bar of the same buttons | rank and build; start time and version; issues |

The active column header carries `aria-sort` `ascending` or `descending`.
Every other header carries `none`. The build link keeps the full build and
run ID in its `title` when the text is truncated.

## Contracts

### Inputs

The fields the list reads, and the new request field:

```
POST /api/v1/client/sct/<run_id>/event/similar   # response[]: run_id, severity, ts
POST /api/v1/client/sct/similar_runs_info        # request: run_ids[] in rank order, limit (optional, >= 1, default 20)
                                                 # response[run_id]: build_id, build_job, build_number,
                                                 #   start_time, version, issues[]
```

`limit` replaces the `MAX_SIMILARS` constant. The runs with linked issues
come first in rank order, not in the order the issue links are read, so
each page holds the best-ranked of them.

### Module API

`frontend/TestRun/SCT/similarEventsListing.ts`, a new module:

```ts
export type SortKey = "rank" | "build" | "start_time" | "version" | "issues";
export type SortDirection = "asc" | "desc";
export interface SortState { key: SortKey; direction: SortDirection; }
export type RankedSimilarEvent = SimilarEventExtended & { rank: number };

export const DEFAULT_SORT: SortState; // { key: "rank", direction: "asc" }
export const nextSort: (current: SortState, key: SortKey) => SortState;
export const rankEvents: (events: SimilarEventExtended[]) => RankedSimilarEvent[];
export const sortSimilarEvents: (events: RankedSimilarEvent[], sort: SortState) => RankedSimilarEvent[];
```

The component props:

```ts
// SimilarEventsList.svelte
interface Props { events: RankedSimilarEvent[]; issueAttach?: (url: string) => void; }
// SimilarEventRow.svelte
interface Props { event: RankedSimilarEvent; issueAttach?: (url: string) => void; }
```

`issueAttach` keeps its meaning: the `+` button next to an issue passes
`getUrl(issue)` to the event, which attaches the issue to the current run.

## Risks

| Risk | Response |
|---|---|
| A long build name squeezes the other cells on a narrow desktop modal | The build cell truncates with the full name in `title`; the time and version cells do not wrap |
| The dev data holds at most six similar events, so a check there misses a long list | The component test renders more rows than the dev data, and the list body scrolls inside the modal like the Nemesis list |

## Decisions

- The list follows the Nemesis list: Svelte components with ARIA table
  roles on Bootstrap flex rows, no Web Components. (spec)
- The default order is the similarity rank, shown as a `#` column that can
  be sorted back to. (spec)
- Below `lg` the sort buttons wrap into a "Sort by" bar and each row
  stacks. (spec)
- The sorting runs in the browser, over the runs loaded so far. (spec)
- The run info loads 20 runs at a time behind "Load more", and the
  runs-info endpoint takes the page size as `limit`, in place of the fixed
  20 of `MAX_SIMILARS`. (spec)
