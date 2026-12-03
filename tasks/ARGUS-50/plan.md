# ARGUS-50 — implementation plan

**Spec:** `tasks/ARGUS-50/spec.md`

A decision during the build that changes what the spec states updates the
spec in the same commit. A line in its `Decisions` section records the
decision when the Design section does not state the reason. This paragraph
stays in every plan built from a spec.

## Rules

- Backend tests create and read rows through the API, never `Model.save()`
  or `find()` in the test body. They need Docker; the fixtures start
  ScyllaDB 2026.3.3 and vector-store 1.13.0.
- Every import at module top. No comments that justify a change.
- Raw CQL takes values through bind markers only; a table name comes from
  the model, never from the request.
- Svelte 5 runes. The DOM is reached through `bind:this`, never
  `querySelector`. A badge carries a self-contained `text-bg-*` pair.
- Frontend tests run under Node 22:
  `npx -y node@22 node_modules/vitest/vitest.mjs run <paths>`.
- Commits: `improvement(sct-events): ...`, `feature(sct-events): ...`,
  `feature(frontend): ...`, `docs(sct-events): ...`, a body of 30 characters
  or more, and `Task: ARGUS-50` as the last line. Stage by explicit path.
  Commit through `uv run git commit`.

## Task 1 — `sct_event` in the tablets keyspace

**Files:**
- Modify: `argus/backend/plugins/sct/testrun.py` (`SCTEvent.Settings`)
- Create: `scripts/migration/migration_2026-12-03_copy_sct_event_to_tablets.py`
- Test: `argus/backend/tests/sct_api/test_event_search.py`

**Internals:**
- `SCTEvent.Settings.keyspace = "argus_tablets"`, as in
  `argus/backend/models/argus_ai.py`.
- The script follows `migration_2026-10-19_copy_nemesis_to_v2.py`: a module
  docstring with the runbook of the spec (sync-models, first pass, pause the
  `process-event-queue` timer, flip, second pass, resume), `--run-id`,
  progress every 5000 rows, and failed-row counts with a re-run hint.
  - `SOURCE = f"{DB.config['SCYLLA_KEYSPACE_NAME']}.sct_event"`, and
    `TARGET` from `SCTEvent._get_keyspace()` and `SCTEvent.table_name()`.
    When the keyspaces are equal, it logs that and exits.
  - It reads the model's columns and `WRITETIME(message) AS written` from
    `{SOURCE}`, or one run's partitions, one per severity, with `--run-id`.
  - It reads each target partition once, when the scan reaches it, and for
    each row builds `INSERT INTO {TARGET} (<key>, <missing columns>) VALUES (...)`
    from the source columns that are non-null and still null in the target,
    prepared once per column set and cached. A row with nothing missing counts
    as already complete. The writes run through the driver's
    `execute_concurrent` in chunks of 500, on the synchronous session the
    precedent script uses, at the current time: CDC on the indexed target
    refuses an older write time.

- [x] Write the failing test: `test_events_live_in_the_tablets_keyspace`
      submits an event through `/event/submit` and finds it through
      `GET /{run_id}/events/ERROR/get`. A second assertion reads
      `system_schema.tables` for `argus_tablets` through the `argus_db`
      session, the one schema check the API cannot make.
- [x] Run it and confirm the failure.
- [x] Set the keyspace, then write the script.
- [x] Dry-run the script on a throwaway vnodes keyspace on the dev cluster:
      copy twice, compare the row counts of sampled runs, and check that a
      `summary` written to the new table survives the second pass.
- [x] Run the verify sequence from the `Commands` section of `CLAUDE.md`.
- [x] Commit, with the boxes of this task checked.

## Task 2 — Full-text index and the search API

**Files:**
- Modify: `argus/backend/plugins/sct/testrun.py` (`SCTEvent._sync_additional_rules`)
- Modify: `argus/backend/plugins/sct/service.py` (`search_events` and helpers)
- Modify: `argus/backend/plugins/sct/controller.py` (`EventSearchRequest`, route)
- Modify: `argus/backend/tests/conftest.py` (wait for `fulltext_index` scans)
- Test: `argus/backend/tests/sct_api/test_event_search.py`

**Internals:**
- `SCTEvent._sync_additional_rules(cls, session)` runs
  `CREATE CUSTOM INDEX IF NOT EXISTS sct_event_message_fts_idx ON {keyspace}.{table} (message) USING 'fulltext_index'`.
- `service.py`:
  - `SEARCH_MAX_TERMS = 256` and
    `SEARCH_COLUMNS = ("run_id", "severity", "ts", "event_id", "event_type", "message", "duplicate_id")`.
  - `query_words(text: str) -> list[str]` returns the lowercased `\w+`
    tokens; `word_match(terms, message) -> {"words": n, "of": len(terms)}`
    counts the terms the message holds.
  - `fulltext_query(query: str, phrase: bool) -> str` lowercases, keeps
    `\w+` tokens, deduplicates and caps them without `phrase`, and quotes them
    with it. It raises `DataValidationError("The query holds no word to search for")`
    when no token is left.
  - `SCTService.search_events(query, phrase=False, limit=200) -> dict` runs
    `SELECT <columns> FROM <keyspace>.<table> WHERE BM25(message, ?) > 0 ORDER BY BM25(message, ?) LIMIT ?`
    as a prepared statement through
    `await_all_pages(ScyllaCluster.get().session.execute_async(...))`.
    - An `InvalidRequest` whose message holds "still being constructed"
      becomes `APIException("The event search index is still being built")`.
    - Any other driver error becomes `SCTServiceException(...) from exc`.
  - `_search_run_summaries(run_ids) -> dict[UUID, dict]` reads the run
    columns with `select_rows(SCTTestRun.find(id=...), ...)` under
    `gather_limited`, and the test names with `ArgusTest.find(id__in=batch)`
    over `chunk`. A missing run is left out.
  - The grouping keeps the first-seen order of the runs and the rank inside a
    run. Each event gets `match`, from the distinct query words, capped as the
    query is.
- `controller.py`:
  - `EventSearchRequest(query: str = Field(min_length=1, max_length=20000), phrase: bool = False, limit: int = Field(200, ge=1, le=1000))`.
  - `POST /events/search`, named `api.client_api.sct_api.sct_search_events`.
- `conftest.py`: the index wait takes `"vector_index"` or `"fulltext_index"`.

- [x] Write the failing tests. Each search polls up to 60 s, as
      `test_similar_events_realtime_finds_the_same_error_in_another_run` does.
  - A unique marker word submitted in two runs is found, and the result is
    grouped under both runs with `status`, `test_name` and `build_number`.
  - With `phrase`, the words in another order are not found, and the phrase is.
  - A query with only punctuation returns a `DataValidationError`.
  - A query with `AND (`, `:` and `"` searches without an error.
  - `fulltext_query` unit cases: lowercasing, deduplication, the cap, and
    quoting.
  - Each found event carries `match`: an event that holds two of three
    distinct query words reports `{"words": 2, "of": 3}`; `word_match` unit
    cases.
- [ ] Run them and confirm the failure.
- [x] Write the index, the service and the route.
- [x] Run the verify sequence from the `Commands` section of `CLAUDE.md`.
- [x] Commit, with the boxes of this task checked.

## Task 3 — Ranked fuzzy filter on the run page

**Files:**
- Modify: `package.json`, `yarn.lock` (`@leeoniya/ufuzzy@1.0.19`)
- Create: `frontend/TestRun/SCT/eventSearch.ts`
- Modify: `frontend/TestRun/SCT/SctEvents.svelte` (`timeline`, the filter line, the `SctEvent`/`SctNemesis` props)
- Modify: `frontend/TestRun/SCT/SctEvent.svelte` (drop `filterString`, `shouldFilter`, the wrapping `{#if}`)
- Modify: `frontend/TestRun/SCT/SctNemesis.svelte` (drop `eventFilterString`)
- Test: `frontend/TestRun/SCT/eventSearch.test.ts`, `frontend/TestRun/SCT/SctEvents.test.ts`

**Internals:**
- `rankEvents(events: SCTEvent[], query: string): SCTEvent[] | null` uses one
  `new uFuzzy({ intraMode: 1 })` and runs `search(messages, query, 3, Infinity)`.
  It returns `null` for a query without a term, the events in `order` when
  uFuzzy ranks them, and for a longer query the matches that a
  `search(..., 0, Infinity)` ranks in word order, then the rest in input
  order. `SctEvents` passes the events in time order and keeps the timeline
  when it gets `null`.
- `SctEvents.svelte`:
  - `filterQuery = $derived(eventFilterString.trim())`.
  - `timeline` is the ranked flat list of `TimelineEvent`s of the loaded
    events when `filterQuery` is set, else `createTimeline(...)`.
  - Under the input, `<div class="form-text">{n} matches · sorted by relevance</div>`.

- [x] Write the failing tests:
  - `rankEvents`: the best match comes first, a typo and a reversed word
    order still match, a four-word query lists the in-order match first,
    more than a thousand matches are still ranked, and a query without a word
    is not ranked.
  - `SctEvents`: typing reorders the cards best first and hides the
    non-matches; a query without a word keeps the timeline; clearing restores
    the time order.
- [x] Run them and confirm the failure.
- [x] Add the dependency, the helper, and the component changes.
- [x] Run the verify sequence from the `Commands` section of `CLAUDE.md`, and
      `yarn build`.
- [x] Commit, with the boxes of this task checked.

## Task 4 — Search by content

**Files:**
- Create: `frontend/TestRun/SCT/eventSelection.svelte.ts`
- Create: `frontend/TestRun/SCT/SctContentSearch.svelte`
- Modify: `frontend/TestRun/SCT/eventSearch.ts` (`contentQuery`)
- Modify: `frontend/TestRun/SCT/SctEvent.svelte` (bind the `<pre>`s, the button)
- Test: `frontend/TestRun/SCT/eventSearch.test.ts`, `frontend/TestRun/SCT/SctContentSearch.test.ts`

**Internals:**
- `eventSelection.svelte.ts` exports
  `selection: { text: string, range: Range | null }` as module `$state`, and
  `trackSelection()`. The latter adds one `document` `selectionchange`
  listener on its first call, which copies `getSelection()` into the state.
- `contentQuery(message: string): string` drops timestamps, UUIDs, IPv4
  addresses, `0x` hex, hex identifiers of eight or more characters, plain
  numbers, and the `event_id=` and `line_number=` pairs, then the tokens left
  without a word character, and keeps the first 256 distinct words.
- `SctContentSearch` cuts the opening query at 20000 characters (`maxlength`
  on the textarea too), and drops the result and the error of a search a
  newer one replaced.
- `SctEvent.svelte` binds `messageEl` to the shown `<pre>`, calls
  `trackSelection()` on mount, and derives
  `selectedText = selection.range && messageEl?.contains(selection.range.commonAncestorContainer) ? selection.text.trim() : ""`.
  It renders `<SctContentSearch {event} {selectedText} />` next to
  `SctSimilarEvents`.
- `SctContentSearch.svelte` takes the props `event` and `selectedText`:
  - The button reads "Search by content", or "Search selection" when
    `selectedText` is set.
  - `open()` snapshots `query` and `phrase` from the table of the spec and
    runs `search()`.
  - `search()` posts `{query, phrase, limit: 200}` to
    `/api/v1/client/sct/events/search`.
  - `ModalWindow` uses `widthClass="w-75"`.
  - The textarea is styled `field-sizing: content; width: 100%; height: auto; min-block-size: calc(1lh + 0.75rem); max-block-size: calc(10lh + 0.75rem)`.
  - `onkeydown`: Enter without Shift, and not `isComposing`, runs `search()`.
  - A run group shows the status badge (`StatusBadgeCSSClassMap`,
    `titleCase`), the test name, `#build_number`, `timestampToISODate(start_time)`,
    `scylla_version`, "this run" when `run_id` is the event's, and an
    "Open run" link (`runUrl(build_id, build_number)`, `target="_blank"`).
  - Each event shows its severity badge, event type, ts, a
    `{words} of {of} words · {percent}%` badge, and its message cut at 500
    characters with an expand button. `expandedRuns` reveals
    "N more in this run".
  - Errors go through `sendMessage`, as in `SctSimilarEvents.svelte`.

- [x] Write the failing tests:
  - `contentQuery` strips each volatile kind, keeps the words, and stops after
    256 distinct words.
  - `SctContentSearch`:
    - The label switches when `selectedText` is given.
    - Opening posts the selected text with `phrase: true`, or the cleaned
      message with `phrase: false`.
    - Runs render with their status lines, the word-match badge, and
      "N more in this run".
    - Enter searches, and Shift+Enter does not.
    - A long selection is cut to 20000 characters.
    - The error of a replaced search raises no message.
- [x] Run them and confirm the failure.
- [x] Write the module, the component and the `SctEvent` wiring.
- [x] Run the verify sequence from the `Commands` section of `CLAUDE.md`, and
      `yarn build`.
- [x] Check in Chrome on the dev server, at two widths:
  - The label follows a selection.
  - Clicking keeps the selection.
  - The textarea grows with the text.
  - The run links open.
- [x] Commit, with the boxes of this task checked.

## Task 5 — Docs

**Files:**
- Modify: `docs/project/architecture.md` (the SCT event tables and the full-text index)
- Modify: `argus/backend/plugins/sct/events/README.md` (tables, content search)
- Modify: `docs/api_usage.md` (`POST /api/v1/client/sct/events/search`)
- Modify: `docs/project/tech-stack.md` (coodie `~=1.9.3`)
- Modify: `docs/dev-setup.md` (the SCT events are bound to `argus_tablets` too)

- [x] Write the changes.
- [x] Run `uv run pre-commit run --all-files`.
- [x] Commit, with the boxes of this task checked.
