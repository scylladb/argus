# ARGUS-50 — Search SCT events by text

## Overview

The run page filter becomes a ranked fuzzy search over the events the page
has loaded. It tolerates a typo and a different word order, and it lists the
closest match first. Each event gets a "Search by content" button that
searches every run for events with the same text through a ScyllaDB
full-text index on the event message. When the user has selected part of
the message, the button reads "Search selection" and searches only that
part. The results open in a modal: the query sits in an editable textarea,
and the matching events are grouped by run, each run under a one-line
status summary with a link. The full-text index needs a tablets keyspace,
so `sct_event` moves to `argus_tablets`, beside the event embeddings, and a
script copies the existing rows.

## Constraints

- A ScyllaDB full-text index lives only on a tablets keyspace. In production
  `sct_event` sits in the main keyspace, which uses vnodes.
- A full-text query is
  `WHERE BM25(col, q) > 0 ORDER BY BM25(col, q) LIMIT n`. `n` is at most
  1000, there is no paging, and no other restriction may stand beside it.
  A search cannot be limited to a run, a test or a severity.
- The query string goes to a parser that rejects stray syntax. Event text is
  full of `(`, `:`, `=` and `[`.
- coodie, the document mapper, cannot express a custom index class or a
  `BM25()` ordering.
- Four workers serve the application during a deploy. The old and the new
  release run side by side, and each reads its own table.
- The run page keeps loading up to 10000 events per severity, and the filter
  runs on them in the browser, so it stays responsive at that size.

## Design

### Run page filter

The filter ranks the loaded events by a fuzzy match of the query against the
event message. Terms may appear in any order, and a term tolerates one typo.
While the box holds a query, the list shows the matching events best first,
as a flat list, and a line under the box gives the count and says the list
is sorted by relevance. Nemesis grouping is suspended while a query is
present. Clearing the box restores the time order and the grouping. The
regular expression path goes away. The nemesis-name filter does not change.

A query of up to three words is ranked with every order of its words. A
longer query keeps the events that hold all its words in any order, and
lists those that hold them in the query's order first, ranked, and the rest
in time order. A query without a letter or a digit ranks nothing, and the
list keeps the timeline.

### Moving `sct_event` to the tablets keyspace

The model names `argus_tablets` as its keyspace, as the embedding models do.
`sync-models` creates the table there, with its `event_id` index and the
full-text index. A copy script moves the rows of the old table:

```mermaid
sequenceDiagram
    participant O as Operator
    participant S as sync-models
    participant C as Copy script
    participant Q as Event queue timer
    participant R as Release
    O->>S: create argus_tablets.sct_event and its indexes
    O->>C: first pass, old table to new
    O->>Q: pause
    O->>R: flip to the new release
    O->>C: second pass, rows the old release wrote meanwhile
    O->>Q: resume
```

The copy reads each partition of the new table once, and writes for each
row only the non-null columns of the old row that the new row does not hold
yet. A value the new release has already written in the new table, such as
a summary or a duplicate link from the event processor, is never
overwritten, and a re-run writes nothing for a row it copied. The writes
carry the current time: the full-text index turns on CDC, and CDC refuses a
write older than the table's CDC streams, so the old write time cannot be
kept. The script does
nothing when the two keyspaces are the same, as in a local setup where
every table already lives in `argus_tablets`. The event queue timer pauses
across the flip, because the processor drops a queued event whose row it
cannot find. The old table stays until a later change drops it.

### Search by content

```mermaid
sequenceDiagram
    actor U as User
    participant E as Event card
    participant M as Search modal
    participant A as Search API
    participant DB as ScyllaDB
    participant V as Vector store
    U->>E: select text (optional), click the button
    E->>M: open with the query and the phrase flag
    M->>A: POST /api/v1/client/sct/events/search
    A->>DB: SELECT ... ORDER BY BM25(message, q) LIMIT n
    DB->>V: full-text lookup
    V-->>DB: ranked keys
    DB-->>A: event rows
    A->>DB: run rows and test names for the runs found
    A-->>M: events grouped by run
    M-->>U: run status lines with their events
```

What the modal opens with:

| Source | Query | Exact phrase |
|---|---|---|
| A selection inside the event's message or summary | The selected text | On |
| No selection | The event message without its volatile tokens | Off |

Volatile tokens are the ones that differ between two occurrences of the same
error: timestamps, UUIDs, IP addresses, hex addresses, hex identifiers of
eight or more characters such as the run id in a node name, plain numbers,
and the `event_id=` and `line_number=` pairs. Left in, they would rank one
occurrence above every similar one. The tokens left without a letter or a
digit go too, and the text stops after its first 256 distinct words, the
words the API searches. A selection is cut at 20000 characters, the length
the API accepts. The user edits the query in the
textarea and searches again. The textarea is one line for a short query and
grows with the text up to ten lines. Enter searches and Shift+Enter breaks
the line.

The API keeps only the word tokens of the query, `\w+`, lowercased, so no
character reaches the parser as syntax and `AND`, `OR` and `NOT` are plain
words. Without the phrase flag the tokens are deduplicated, capped at 256,
and joined: an event matches when it contains any of them, and the more
matching and rarer words it contains, the higher it ranks. With the flag the
tokens form one quoted phrase.

The API groups the ranked events by run, in the order of each run's best
event, and keeps the rank inside a run. Each event carries how many of the
query's distinct words its message holds, out of how many, and the modal shows
it beside the event as `14 of 15 words · 93%`. The rank stays the BM25 order;
the count tells the user how close an event is, which a rank alone does not. The modal shows one group per run:
the status line, the best event, and the rest of the run's events behind
"N more in this run". The group of the run the user is on is labelled
"this run".

| Condition | Behavior |
|---|---|
| The query holds no word | Validation error, shown in the modal |
| The index is still being built | Error "The event search index is still being built", nothing cached |
| Any other database error | Error with the message, logged |
| A found event's run no longer exists | Its group is left out |
| Nothing matches | "No matching events" |

## Contracts

### Outputs

The table and its indexes in the tablets keyspace. `sync-models` creates
them; the columns are the ones of today's `sct_event`:

```sql
CREATE TABLE argus_tablets.sct_event (
    run_id uuid, severity text, ts timestamp,
    event_id uuid, event_type text, message text, duplicate_id uuid, summary text,
    node text, received_timestamp timestamp,
    nemesis_name text, duration float, target_node text, nemesis_status text,
    known_issue text,
    PRIMARY KEY ((run_id, severity), ts)
);
CREATE INDEX sct_event_event_id_idx ON argus_tablets.sct_event (event_id);
CREATE CUSTOM INDEX IF NOT EXISTS sct_event_message_fts_idx
    ON argus_tablets.sct_event (message) USING 'fulltext_index';
```

Creating the full-text index turns on CDC for the table.

The search endpoint, `POST /api/v1/client/sct/events/search`, for any
signed-in user:

```json
{"query": "reader concurrency semaphore timed out", "phrase": false, "limit": 200}
```

`query` is 1 to 20000 characters, and `limit` is 1 to 1000, 200 by default.
The response, in the usual `APIResponse` envelope:

```json
{
  "status": "ok",
  "response": {
    "runs": [
      {
        "run": {
          "run_id": "70e3e314-beb9-4ba7-8e07-ab7598f0ba47",
          "test_id": "2f8b6a1e-5f3c-4f0e-9a8d-1d3c5b7e9f01",
          "test_name": "longevity-raft-double-cluster-size",
          "status": "failed",
          "build_id": "scylla-master/raft/longevity-raft-double-cluster-size",
          "build_number": 41,
          "start_time": "2026-11-30T08:12:45Z",
          "scylla_version": "2026.4.0~dev-0.20261129.1a2b3c4d5e6f"
        },
        "events": [
          {
            "run_id": "70e3e314-beb9-4ba7-8e07-ab7598f0ba47",
            "severity": "ERROR",
            "ts": "2026-11-30T09:39:01.816Z",
            "event_id": "8719469b-b258-4601-bc72-a259c0d29ef9",
            "event_type": "CassandraStressLogEvent",
            "message": "2026-11-30 09:39:01.816: (CassandraStressLogEvent Severity.ERROR) ...",
            "duplicate_id": null,
            "match": {"words": 5, "of": 6}
          }
        ]
      }
    ]
  }
}
```

The client links a run as `/test/{build_id}/{build_number}`.

### Module API

```python
class SCTService:
    @staticmethod
    async def search_events(query: str, phrase: bool = False, limit: int = 200) -> dict: ...
```

## Risks

| Risk | Response |
|---|---|
| The vector store holds the index of every event message in memory | The production vector store already serves the embedding indexes; check its memory headroom before the deploy, and size it from the dev index of the same data |
| The copy writes every old row again, and CDC logs each write for a day | Run the copy off-peak; the copy is re-runnable, so it can stop and resume |
| Until the first index build ends, every search fails | The modal says the index is still being built; the run page filter is not affected |
| Events land in the old table between the first copy pass and the flip | The second pass copies them; the event queue timer stays paused until it ends |

## Deferred work

- Drop the old `sct_event` in the main keyspace once the new one is verified.
- Show the BM25 score of each result through `SELECT bm25(...)`, and highlight
  the matched words through `BM25_HIGHLIGHT()`. ScyllaDB 2026.4 ships both;
  production runs 2026.3.
- Limit a search to a test, a release or a severity, once ScyllaDB accepts a
  restriction beside `BM25()`. The response keeps the run fields this needs.

## Decisions

- The full-text index goes on `sct_event` itself, with no copy of the
  messages in a second table. (spec)
- `sct_event` moves to `argus_tablets` with a copy script, because the main
  keyspace in production uses vnodes. (spec)
- The run page filter is fuzzy only; the regular expression mode goes away.
  (spec)
- With a query, the run page lists the matches best first; without one, it
  keeps the time order. (spec)
- Search results are grouped by run. (spec)
- The API keeps only word tokens, with a phrase flag, rather than passing the
  query syntax through. (spec)
- Each result reports the share of the query's words its message holds, not a
  BM25 score: ScyllaDB 2026.3 cannot select the score, and the share reads as
  similarity. (build)
- The search button is offered for every severity, unlike "Find Similar
  Events", because the full-text index covers every event. (spec)
