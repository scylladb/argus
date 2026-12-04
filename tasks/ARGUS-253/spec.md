# ARGUS-253 — Show a partial run-cost estimate on the Costs tab

## Overview

The estimate endpoint and `ArgusClient.set_estimated_cost` take an optional
list of the roles the producer could not price. Argus stores the list next to
the estimate, on the reserved row of the run cost partition that carries the
statics, and returns it on the run cost read. A non-empty list marks the estimate as partial: the Costs
tab labels the Estimated figure as partial and names the unpriced roles. The
run finalize stops copying the estimate into `actual_cost`, so the actual
cost of a run comes from its cost items alone.

## Constraints

- A producer on an older `argus-alm` keeps working: a request without the new
  field is valid, and the client sends the field only when it has roles to
  name.
- The change is additive to `run_cost_v1`. No new table, no index, no
  backfill.

## Design

- **Estimate endpoint.** Validates the optional `unpriced` list and writes it
  with the estimate in one update of the reserved row named `""`.
- **Run cost read.** Returns the stored list as `estimate_unpriced`, an empty
  list when the estimate is complete or absent.
- **Finalize.** Re-sums the cost items as today. With no items it leaves
  `actual_cost` null.
- **Costs tab.** Shows a Partial badge and a "Not priced" line under the
  Estimated figure when `estimate_unpriced` is not empty. A role that matches
  a known category takes its label, as an item category does today.

```mermaid
sequenceDiagram
    participant P as Producer (SCT)
    participant A as Argus API
    participant C as run_cost_v1
    participant U as Costs tab
    P->>A: estimate(value, unpriced=["db"])
    A->>C: estimated_cost (static), estimate_unpriced (row "")
    P->>A: cost items (as they become known)
    A->>C: item rows, actual_cost = sum(items)
    P->>A: finish run
    A->>C: actual_cost = sum(items), or untouched when no item exists
    U->>A: GET run cost
    A-->>U: estimated_cost, estimate_unpriced, actual_cost, items
```

Decision rules:

- An estimate is partial when its `unpriced` list is not empty. No other
  field carries completeness.
- A repeated estimate replaces the value and the list together. An estimate
  sent without `unpriced` clears an earlier list.
- Duplicate role names collapse to one, in the order first sent. A role is a
  free-form string, trimmed of surrounding spaces and not blank. Argus
  defines no role vocabulary.
- `actual_cost` is the sum of the cost items. An estimate is never copied
  into it.

| Condition | Behavior |
|---|---|
| A role is empty or blank | Reject the request with a validation error |
| `unpriced` is absent or empty | Store a complete estimate, as today |
| The run finalizes with no cost items | `actual_cost` stays null; the tab reads "Not reported" |
| A run's `actual_cost` came from the estimate before this change | Left as stored |

## Contracts

### Outputs

The database change, applied by `sync-models`:

```sql
ALTER TABLE run_cost_v1 ADD estimate_unpriced list<text>;
```

The estimate request and its response:

```http
POST /api/v1/client/testrun/{run_id}/cost/estimated
```

```json
{"value": 80.0, "unpriced": ["db"]}
```

```json
{"response": {"run_id": "b0a0e5ba-...", "estimated_cost": 80.0, "unpriced": ["db"]}, "status": "ok"}
```

`unpriced` is optional. Omitted, the request is the one of ARGUS-205.

The run cost read gains one field:

```http
GET /api/v1/cost/run/{run_id}
```

```json
{
  "estimated_cost": 80.0,
  "estimate_unpriced": ["db"],
  "actual_cost": null,
  "items": [],
  "by_category": {}
}
```

`estimate_unpriced` is always a list. A consumer reads an empty list as a
complete estimate, or as no estimate when `estimated_cost` is null.
`actual_cost` is null until a cost item arrives, also after the run ends.

### Module API

```python
# argus/client/base.py, ArgusClient
def set_estimated_cost(self, run_id: UUID, value: float, unpriced: list[str] | None = None) -> None: ...
```

```python
# argus/backend/service/run_cost_service.py, RunCostService
async def set_estimated_cost(self, run_id: UUID, value: float, unpriced: list[str] | None = None) -> dict: ...
async def recompute_actual_cost(self, run_id: UUID) -> float | None: ...
```

## Risks

| Risk | Response |
|---|---|
| A producer relied on the estimate becoming the actual cost of a run without items | Only SCT reports cost, and SCT-1377 makes it send items for every run. The run shows no actual figure until it does. |
| The Cost Explorer sums a partial estimate on its "Estimate only" line as if whole | Deferred work, below. The line already says an estimate is not counted as spend. |

## Deferred work

- The Cost Explorer marks partial estimates on its "Estimate only" line. It
  needs the completeness on the rollup row, `run_cost_by_month_v1`. A
  follow-up issue tracks it.
- SCT sends the unpriced roles (SCT-1180) and sends cost items for every run
  (SCT-1377), on the released client.

## Decisions

- A non-empty `unpriced` list marks the estimate as partial; there is no
  separate `partial` flag. One field cannot contradict itself. (spec)
- Role names are free-form. A name that matches a known item category shows
  with that category's label. (spec)
- The finalize no longer takes the estimate as the actual cost, for complete
  and partial estimates alike, and this task carries the change. An estimate
  is a forecast; a run that failed early otherwise reads as a full-cost run.
  The ARGUS-205 rule "a producer that reports only an estimate still ends
  with an actual figure" is withdrawn. (spec)
- Runs whose actual cost already came from the estimate keep it. The Cost
  Explorer already leaves them out of spend. (spec)
- The Cost Explorer change is deferred to a follow-up issue. (spec)
- `estimate_unpriced` is a regular column of the reserved row named `""`,
  written in the same statement as the static estimate. The read takes it
  from that row only. (build)
