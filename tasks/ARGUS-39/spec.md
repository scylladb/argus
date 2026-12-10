# ARGUS-39 — Archive views

## Overview

A view gains an `archived` flag. The view's owner or an admin sets and
clears it through two new API endpoints. The view payloads carry the flag,
and each screen filters on it. The `/views` page moves archived views out of
the Automatic, User-Generated and Favorite tabs into a new Archived tab. The
release plan picker leaves them out. The Admin Panel and the view dashboard
mark them with an "Archived" badge.

## Constraints

- Rows written before the column exists hold NULL in it, and the mapper
  reads a NULL scalar back as `None`, not as the model default. Every reader
  treats `None` as not archived. No backfill.
- Reads do not filter on the flag in CQL. The list reads stay as they are,
  and the client filters.

## Design

```mermaid
flowchart LR
    U[User] -->|archive / unarchive| API[Views API]
    API -->|owner or admin| S[UserViewService]
    S -->|set archived| T[(argus_user_view)]
    T -->|views with archived| P[/views page]
    T --> PC[Release plan picker]
    T --> AM[Admin Panel views manager]
    T --> D[View dashboard]
```

| Screen | Archived view |
|---|---|
| `/views`, Automatic, User-Generated and Favorite tabs | Hidden |
| `/views`, Archived tab | Listed, with an Unarchive button |
| Release plan creator, "Existing view" picker | Hidden, except the view of the plan being edited |
| Admin Panel, Views | Listed, with an "Archived" badge |
| View dashboard `/view/<name>` | Opens, with an "Archived" badge |
| Widgets, stats, chat, planner and other single-view reads | Unchanged |

On `/views`, a row shows the Archive or Unarchive button only to the view's
owner and to admins. Editing a view in the Admin Panel keeps its flag.

| Condition | Behavior |
|---|---|
| The caller is neither the owner nor an admin | `UserViewException`: "Unable to modify other users' views" |
| The view does not exist | `UserViewException`: "View <id> does not exist" |
| The view is already in the requested state | Save it anyway and return it |

## Contracts

### Outputs

The column:

```sql
ALTER TABLE argus_user_view ADD archived boolean;
```

```python
class ArgusUserView(Document):
    ...
    archived: bool = False
```

Every endpoint that returns a view now includes `archived`: `/api/v1/views/all`,
`/get`, `/create`, and the `/views` and `/view/<name>` page data. For a row
written before this change, the value is `null`, and a consumer reads it as
`false`.

The new endpoints, both behind `api_current_user`:

```
POST /api/v1/views/archive      name: api.view_api.archive_view
POST /api/v1/views/unarchive    name: api.view_api.unarchive_view

request:  {"viewId": "<uuid>"}
response: {"status": "ok", "response": <the view, with "archived": true | false>}
error:    {"status": "error", "response": {"exception": "UserViewException", "arguments": [...]}}
```

### Module API

```python
class UserViewService:
    async def set_archived(self, view_id: UUID, archived: bool, user: User) -> ArgusUserView: ...
```

## Risks

| Risk | Response |
|---|---|
| A save that writes a stale copy of the view restores the old flag. `refresh_stale_view` and `update_view` save the whole row they read. | The window is the length of one request, and the user can archive again. |

## Decisions

- The view's owner or an admin may archive or unarchive a view, as with
  editing and deleting it. (spec)
- Outside `/views`, only the release plan picker hides archived views. The
  Admin Panel lists them with a badge, and the dashboard URL still opens.
  (spec)
- Archiving leaves `last_updated` alone, because that field times the
  refresh of the view's test list. (spec)
- The plan picker keeps the plan's own view when it is archived, so
  editing the plan does not show an empty view. (build)
- A plan created from another plan does not take that plan's archived view.
  It gets a new view, as a new plan does. (review)
