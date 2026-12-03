# ARGUS-50 — Finding a related SCT event by its text

## Problem

An engineer triaging an SCT run often has a run with 20 or more similar
events and needs the one that explains the failure, or wants to know
whether the same error showed up in other runs. Neither the run page nor
the similar-events panel lets them look an event up by what it says.

On the run page, the "Filter events..." box reads its input as a regular
expression and tests it against each event message. It is all-or-nothing:
a typo, a word out of order, or a term split differently in the message
hides the event. A pattern with a stray `(` or `[` is not a valid regular
expression, and the box then shows every event without telling the user.
The events that match stay in time order, so the closest match can sit
far down a long list.

Across runs, the only lookup is "Find Similar Events". It is offered for
ERROR and CRITICAL events only, compares the whole event by its embedding,
returns one event per run, and lists only runs it can describe (runs with
linked issues first, at most 20). It does not take text. An engineer
cannot ask which other runs logged a given backtrace frame, error code or
phrase, or search with only the part of a message that matters.

## Who it affects

- Engineers who triage SCT runs on the run page and filter its events.
- Engineers who check whether an error is new or already seen in other
  runs of the same or another test, before they open or link an issue.

## Evidence

Jira issue ARGUS-50, migrated from GitHub issue scylladb/argus#754
("Search similar events by regexp"):

```text
Sometimes we have 20+ similar events and possibly not finding related one.
idea is to provide a search box to filter out similar events by FTS (or just ones that have specific text).
```

The run page filter, `frontend/TestRun/SCT/SctEvent.svelte`,
`shouldFilter`:

```ts
    const shouldFilter = function (filterString: string) {
        if (!filterString) return false;
        try {
            return !(new RegExp(filterString.toLowerCase()).test((event.message.toLowerCase() ?? "")));
        } catch {
            return false;
        }
    };
```

The similar-events button is shown only for two severities,
`frontend/TestRun/SCT/SctSimilarEvents.svelte`:

```ts
    const canShowSimilars = $derived(event.severity === "ERROR" || event.severity === "CRITICAL");
```

The similar-events lookup keeps one event per run,
`argus/backend/plugins/sct/service.py`, `get_similar_events_realtime`:

```python
            for row in result_rows:
                if str(row.run_id) in visited_run_ids:
                    continue
```

## What good looks like

- Typing a few words in the run page filter shows the events that match
  them, the closest match first, and tolerates a typo or a different word
  order.
- From any event, an engineer can search all runs for events with the
  same text, or with only the part of the message they selected, and see
  the matching events grouped by run, each run with its status, test,
  build number and a link to open it.
- A search takes a few seconds at most and does not fail on punctuation
  in the text.

## Out of scope

- Changes to "Find Similar Events" and the embeddings behind it.
- Searching fields other than the event message: the AI summary, the
  nemesis name, the node.
- Filtering a cross-run search by test, release, severity or date.
- Changes to what SCT sends.
