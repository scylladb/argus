# ARGUS-71 — Sorting and searching the views page

## Overview

The `/views` page gets a sort control next to its filter box. The control
sorts by name, created, last updated or owner, in either direction, and the
choice is kept in the browser. The filter becomes a fuzzy, ranked search
built on `@leeoniya/ufuzzy`, the library the SCT events filter already uses.
For each view it searches the name, the description, the owner's username
and full name, and the names of the releases and groups the view covers. A
new endpoint resolves those release and group names for all views in one
call. While the filter has text, the list is in relevance order. When it is
empty, the chosen sort applies.

## Constraints

- An automatic view stores the groups of its release plan in `group_ids` and
  leaves `release_ids` empty. The release names come from the groups'
  `release_id` as well as from the view's own `release_ids`.
- The page doesn't resolve a view's individual tests. A view can list
  hundreds of them, and the page shows every view.
- `/api/v1/views/all` and the `/views` page data keep their shape. The
  views manager and the release planner read them too.
- ARGUS-39 will add an Archived tab to the same page. The sort and the
  filter apply to each tab's list, so a new tab gets them unchanged.

## Design

```mermaid
sequenceDiagram
    participant B as /views page
    participant A as Views API
    participant S as UserViewService
    participant D as ScyllaDB
    B->>A: GET /api/v1/views/entity_names
    A->>S: all views, then their entity names
    S->>D: groups by id (chunked IN)
    S->>D: releases by id (chunked IN)
    A-->>B: release and group names by id
    B->>A: GET /api/v1/users (existing store)
```

The page renders from the views it already receives in the page data. The
names and the users arrive afterwards. Until they do, the filter searches
the view's own fields, and the owner sort uses the "Ghost" placeholder that
`getUser` returns for a user it doesn't know yet.

Each tab's list:

```mermaid
flowchart LR
    V[views] --> T[tab predicate]
    T --> Q{filter has text?}
    Q -->|yes| R[fuzzy rank, closest first]
    Q -->|no| O[sort by the chosen key and direction]
```

| Sort key | Compares | Ties |
|---|---|---|
| Name | display name, or name when it's empty, by locale | none |
| Created | `created` | by name |
| Last updated | `last_updated` | by name |
| Owner | the owner's full name, or username when it's empty, by locale | by name |

A view with no date sorts as the oldest. The sort control is disabled while
the filter has text and shows "by relevance". The default is Name,
ascending, which is today's order.

| Condition | Behavior |
|---|---|
| The names request fails | Show an error alert. The filter goes on searching the view's own fields and the owner |
| A view references a deleted group or release | Leave out the missing name |
| The query has no searchable term, e.g. `::` | Treat it as an empty filter |
| No view in the tab matches | "No views match the filter." |

## Contracts

### Outputs

```
GET /api/v1/views/entity_names    name: api.view_api.get_view_entity_names

response: {
  "status": "ok",
  "response": {
    "releases": {"<release uuid>": {"name": "2025.1", "pretty_name": "ScyllaDB 2025.1"}},
    "groups": {"<group uuid>": {"name": "longevity", "pretty_name": "Longevity", "release_id": "<release uuid>"}}
  }
}
```

The response holds every release and group that some view references,
directly or through a group. The route sits behind `api_current_user`.

Browser storage, key `viewsSort`:

```ts
{ key: "name" | "created" | "last_updated" | "owner", descending: boolean }
```

### Module API

```python
class UserViewService:
    async def get_view_entity_names(self, views: list[ArgusUserView]) -> dict[str, dict[str, dict]]: ...
```

```ts
// frontend/Common/fuzzyRank.ts, shared by the SCT events filter and the views page
export function fuzzyRank<T>(items: T[], textOf: (item: T) => string, query: string): T[] | null;
export function hasSearchTerms(query: string): boolean;
```

`fuzzyRank` returns `null` when the query has no searchable term, and
otherwise the matching items with the closest first. `hasSearchTerms` tells
the page whether the filter ranks or the sort applies.

## Risks

| Risk | Response |
|---|---|
| The names request reads every group that any view references, on each page load. | The read is chunked `IN` queries on the partition key, the same shape the view stats use. The groups referenced by the existing views number in the low thousands at most. |

## Decisions

- The filter also matches the names of the releases and groups a view
  covers, as well as the view's name, description and owner. (spec)
- While the filter has text, the list is in relevance order. The chosen
  sort applies when the filter is empty. (spec)
- Two date sorts, Created and Last updated, both offered. (spec)
- The names come from a separate endpoint, not from the page data or
  `/views/all`, so the page fetches them the same way after it creates a
  view. (spec)
- The sort choice lives in the browser, like the selected tab and the
  favorites. (spec)
