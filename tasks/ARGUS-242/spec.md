# ARGUS-242 — Edit views from the Views page

## Overview

The view editor form moves out of the Admin Panel views manager into a
standalone `ViewEditor` component. It creates a view when it gets no view, and
edits the view it gets otherwise. The Admin Panel views manager and the Views
page both mount it. On `/views`, each row shows an Edit button to the view's
owner and to admins. The button fetches the view in its editable form and
opens `ViewEditor` in a modal. Saving updates the view through the existing
API, and the page reloads the list and highlights the row. The backend does
not change.

## Constraints

- The backend rule stays the one rule: only the owner or an admin may update
  a view (`UserViewService.update_view`). The button follows the same rule,
  and the button is only a convenience. The API refuses everyone else.
- An admin may edit an automatic view, and automatic views have their own tab
  on `/views`.
- `ModalWindow` is a native modal `<dialog>` (ARGUS-274). The editor must not
  open a second modal from inside the first.
- ARGUS-39 plans an Archive button on the same rows for the same people, so
  the owner-or-admin check is a shared helper and not inline markup.

## Design

| Component | Role |
|---|---|
| `ViewEditor` | The form: fields, test search, item list, widget builder. Creates without `view`, updates with it. Calls `onSaved` after a successful save, `onCancel` from its Cancel button |
| Admin Panel views manager | Lists all views and deletes them. Its Edit button loads a view into `ViewEditor`. Cancel takes the editor back to create mode |
| Views page | Shows Edit on the rows the user may edit. Opens `ViewEditor` in a modal to create or to edit |
| `viewEditing` module | `canEditView` and `fetchViewForEdit`, shared by both pages |
| View API | Unchanged: `GET /views/{id}/resolve`, `POST /views/update`, `POST /views/create` |

```mermaid
sequenceDiagram
    participant U as User
    participant P as Views page
    participant A as View API
    participant E as ViewEditor (modal)
    U->>P: click Edit (shown when canEditView)
    P->>A: GET /api/v1/views/{id}/resolve
    A-->>P: view with items
    P->>E: open with view
    U->>E: change fields, click Update view
    E->>A: POST /api/v1/views/update
    A-->>E: ok
    E->>P: onSaved({id})
    P->>A: GET /api/v1/views/all
    P-->>U: modal closed, row highlighted, same tab
```

After a create, the page switches to the User-Generated tab, as it does
today. After an edit it stays on the current tab.

Unsupported widgets: a view may hold a widget type this frontend does not
know. The editor leaves such widgets out of the builder, renumbers the
remaining positions, and shows a warning above the form:
"This view has N widgets the editor does not support. Updating the view
removes them." This warning replaces the "Edit Anyway / Cancel" popup that the
Admin Panel shows today.

| Condition | Behavior |
|---|---|
| The resolve request fails | Error alert. No modal opens |
| The update is refused (not owner, not admin) | Error alert with the API message. The modal stays open |
| The update fails for any other reason | Error alert. The modal stays open with the user's changes |
| Reloading the list after a save fails | Error alert. The modal is already closed |

## Contracts

### Inputs

```
GET /api/v1/views/{view_id}/resolve   # ArgusUserView fields + items
POST /api/v1/views/update             # {viewId, updateData: {name, description, display_name, plan_id, items: ["<type>:<id>"], widget_settings}}
POST /api/v1/views/create             # {name, description, displayName, items, settings}
```

### Module API

```ts
// frontend/Views/viewEditing.ts
export interface ViewItem {
    id: string;
    type: "test" | "group" | "release";
    name: string;
    pretty_name?: string | null;
    display_name?: string | null;
    group?: string | null;
    release?: string | null;
}
export type ResolvedView = View & { items: ViewItem[] };
export const canEditView: (view: Pick<View, "user_id">, user: { id?: string; roles?: string[] }) => boolean;
export const fetchViewForEdit: (viewId: string) => Promise<ResolvedView>;
```

```ts
// ViewEditor props
interface Props {
    view?: ResolvedView;
    onSaved: (view: { id: string }) => void;
    onCancel?: () => void; // shows Cancel; without it the editor shows Reset
}
```

`ViewRow` gets an optional `onEdit?: (view: View) => void`. The
`enableManager` and `createCallback` props of the views manager go away,
because the Views page no longer mounts it.

## Risks

| Risk | Response |
|---|---|
| A user sees Edit, but the backend refuses (roles changed since page load) | The API refuses and the editor shows its message. No data changes |
| Moving the form breaks the Admin Panel editor | The Admin Panel mounts the same component. Component tests cover create, edit, unsupported widgets and cancel. A live check covers the Admin Panel |

## Decisions

- "Detaching" means a standalone editor component that both pages mount, not
  a floating window and not a separate edit page. (spec)
- The editor warns inline about unsupported widgets instead of opening a
  popup, so the Views page never stacks one modal on another. (spec)
- No backend change. The owner-or-admin rule already exists. A regression
  test pins it now that every user can reach it. (spec)
