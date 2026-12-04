# ARGUS-253 — Show a partial run-cost estimate on the Costs tab

## Problem

SCT sends Argus a cost estimate before a run provisions anything
(`set_estimated_cost`, added in ARGUS-205). When SCT cannot price some roles
of the run, such as an instance type missing from its catalog or a type it
could not resolve, the sum covers only the priced roles. The figure is a
floor, not the expected cost.

The estimate endpoint takes one number and nothing else. Argus has no way to
learn that an estimate is incomplete, so SCT sends nothing for a partial
estimate. A run whose estimate was partial then looks the same on the Costs
tab as a run that never reported one. If SCT sent the floor anyway, Argus
would store it as the whole estimate, and a reader would compare the actual
cost against it as if it were the expected figure.

A second path turns an estimate into a spend that never happened. When a run
finalizes with no cost items, `ClientService.finish_run` copies the estimate
into `actual_cost`. A run that failed before provisioning anything reports no
items, so its Costs tab shows the full estimate as the actual cost of the
run. A 900 USD estimate for a five-day run becomes the actual cost of a run
that lasted two minutes. A partial estimate would take the same path and
become an actual figure that is both unmeasured and incomplete.

## Who it affects

- Engineers who open the Costs tab of an SCT run to compare the estimate
  with the actual cost.
- SCT, the producer of the estimate. It knows which roles it could not price
  and has no field to send them in
  ([SCT-1180](https://scylladb.atlassian.net/browse/SCT-1180) is blocked on
  this task).
- Any producer that calls `set_estimated_cost` through the `argus-alm`
  client.

## Evidence

The review of
[scylladb/scylla-cluster-tests#16136](https://github.com/scylladb/scylla-cluster-tests/pull/16136#discussion_r4203876046),
on the constraint in its spec:

> - An unknown price stays unknown. SCT never sends a zero or a partial total to Argus as a real figure.

> I don't like this constraint, as we might miss it completely. I would
> prefer sending something to highlight we didn't price something. I think we
> could do it in a followup (probably would require some changes in argus part)

The answer that filed this task:

> Agreed it can hide a gap. Flagging what was left unpriced needs Argus to
> store it, so it's filed as a follow-up across both repos:
> [ARGUS-253](https://scylladb.atlassian.net/browse/ARGUS-253) adds a partial
> flag and the unpriced roles to the estimate, and
> [SCT-1180](https://scylladb.atlassian.net/browse/SCT-1180) sends them
> (blocked by ARGUS-253). Also recorded in the spec.

The proposal in ARGUS-253:

> Proposal: let the estimate carry its completeness, e.g.
> set_estimated_cost(run_id, value, partial=True, unpriced=["db"]), and show
> it on the Costs tab ("estimate covers loader, monitor; db not priced").

[SCT-1377](https://scylladb.atlassian.net/browse/SCT-1377), on the estimate
standing in for the actual cost:

> The cost reporter currently reports estimated cost very early in the run,
> but if a test fails immediately after the estimated cost is now kept in
> argus, which can create a big discrepancy - an estimated cost of 900 USD for
> a 5 day run can be applied to a run that only lasted 2 minutes total and no
> resources were provisioned, leading to phantom spend.

The rule from `tasks/ARGUS-205/spec.md` that produces it:

> When the partition has no items at finalize, `actual_cost` takes the
> value of `estimated_cost`, so a producer that reports only an estimate
> still ends with an actual figure.

`argus/backend/service/client_service.py`, `finish_run`:

```python
await RunCostService().recompute_actual_cost(run_id, use_estimate=True)
```

## What good looks like

- A producer can send, with the estimate, the roles it could not price,
  through the API and the `argus-alm` client. An estimate that names
  unpriced roles is partial.
- The Costs tab marks a partial estimate and names the unpriced roles. A
  known category name shows with its existing label.
- An estimate sent without unpriced roles is accepted and stored as today,
  and a repeated estimate replaces the earlier one, its unpriced roles
  included.
- An estimate never becomes the actual cost of a run. A run with no cost
  items shows no actual figure.
- The client change ships in a released `argus-alm` version.

## Out of scope

- The Cost Explorer. Its "Estimate only" line still sums partial estimates
  as if they were whole. A follow-up issue covers it.
- Runs whose actual cost already came from the estimate. Their stored
  figures stay. The Cost Explorer already leaves them out of spend, because
  it counts only runs with cost items.
- The SCT side: sending the unpriced roles (SCT-1180) and always sending
  actual cost items (SCT-1377).
- Any pricing in Argus. The producer decides what it could not price.
