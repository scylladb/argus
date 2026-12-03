<script lang="ts">
    import Fa from "svelte-fa";
    import { faExternalLinkAlt, faFileLines } from "@fortawesome/free-solid-svg-icons";
    import ModalWindow from "../../Common/ModalWindow.svelte";
    import { StatusBadgeCSSClassMap } from "../../Common/TestStatus";
    import { titleCase } from "../../Common/TextUtils";
    import { timestampToISODate } from "../../Common/DateUtils";
    import { runUrl } from "../../Common/RunUtils";
    import { sendMessage } from "../../Stores/AlertStore";
    import type { SCTEvent } from "./SctEvents.svelte";
    import { contentQuery } from "./eventSearch";

    interface SearchRun {
        run_id: string;
        test_id: string;
        test_name: string | null;
        status: string;
        build_id: string;
        build_number: number | null;
        start_time: string;
        scylla_version: string | null;
    }

    interface SearchEvent extends SCTEvent {
        match: { words: number; of: number };
    }

    interface SearchGroup {
        run: SearchRun;
        events: SearchEvent[];
    }

    interface Props {
        event: SCTEvent;
        selectedText: string;
    }

    let { event, selectedText }: Props = $props();

    const SEARCH_LIMIT = 200;
    const QUERY_MAX_LENGTH = 20000;
    const PREVIEW_LENGTH = 500;
    const SeverityBadge: Record<string, string> = {
        CRITICAL: "text-bg-dark",
        ERROR: "text-bg-danger",
        WARNING: "text-bg-warning",
        NORMAL: "text-bg-info",
        DEBUG: "text-bg-secondary",
    };

    let showModal = $state(false);
    let query = $state("");
    let phrase = $state(false);
    let searching = $state(false);
    let groups: SearchGroup[] | null = $state(null);
    let expandedRuns: Record<string, boolean> = $state({});
    let expandedEvents: Record<string, boolean> = $state({});
    let latestSearch = 0;

    const eventKey = (found: SCTEvent) => `${found.run_id}-${found.severity}-${found.ts}`;

    const matchLabel = ({ words, of }: SearchEvent["match"]) =>
        `${words} of ${of} ${of === 1 ? "word" : "words"} · ${of ? Math.round((words / of) * 100) : 0}%`;

    const runLink = (run: SearchRun) =>
        run.build_number ? runUrl(run.build_id, run.build_number) : `/tests/scylla-cluster-tests/${run.run_id}`;

    const search = async function () {
        const searchId = ++latestSearch;
        searching = true;
        try {
            const response = await fetch("/api/v1/client/sct/events/search", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ query, phrase, limit: SEARCH_LIMIT }),
            });
            const json = await response.json();
            if (json.status !== "ok") throw new Error(json.response?.message ?? "Unknown error");
            if (searchId !== latestSearch) return;
            groups = json.response.runs;
            expandedRuns = {};
            expandedEvents = {};
        } catch (error) {
            if (searchId !== latestSearch) return;
            const message = error instanceof Error ? error.message : String(error);
            sendMessage("error", `Failed to search events: ${message}`, "SctContentSearch::search");
        } finally {
            if (searchId === latestSearch) searching = false;
        }
    };

    const open = function () {
        query = (selectedText || contentQuery(event.message)).slice(0, QUERY_MAX_LENGTH);
        phrase = !!selectedText;
        groups = null;
        showModal = true;
        search();
    };

    const searchOnEnter = function (keyEvent: KeyboardEvent) {
        if (keyEvent.key !== "Enter" || keyEvent.shiftKey || keyEvent.isComposing) return;
        keyEvent.preventDefault();
        search();
    };
</script>

<button class="ms-2 btn btn-sm btn-primary text-nowrap" onclick={open}>
    <Fa icon={faFileLines} /> {selectedText ? "Search selection" : "Search by content"}
</button>

{#if showModal}
    <ModalWindow widthClass="w-75" on:modalClose={() => (showModal = false)}>
        {#snippet title()}
            Event Search
        {/snippet}
        {#snippet body()}
            <form class="mb-3" onsubmit={(submitEvent) => { submitEvent.preventDefault(); search(); }}>
                <textarea
                    class="form-control font-monospace query"
                    aria-label="Query"
                    spellcheck="false"
                    maxlength={QUERY_MAX_LENGTH}
                    bind:value={query}
                    onkeydown={searchOnEnter}
                ></textarea>
                <div class="d-flex align-items-center mt-2">
                    <div class="form-check">
                        <input class="form-check-input" type="checkbox" id="phrase-{event.event_id}" bind:checked={phrase} />
                        <label class="form-check-label" for="phrase-{event.event_id}">Exact phrase</label>
                    </div>
                    <button class="ms-auto btn btn-sm btn-primary" type="submit" disabled={searching || !query.trim()}>
                        {#if searching}<span class="spinner-border spinner-border-sm"></span>{/if} Search
                    </button>
                </div>
            </form>
            {#if searching && !groups}
                <div class="d-flex justify-content-center p-4">
                    <div class="spinner-border" role="status"><span class="visually-hidden">Searching...</span></div>
                </div>
            {:else if groups && groups.length === 0}
                <div class="text-muted text-center p-4">No matching events</div>
            {:else if groups}
                {#each groups as group (group.run.run_id)}
                    {@const run = group.run}
                    {@const shown = expandedRuns[run.run_id] ? group.events : group.events.slice(0, 1)}
                    <section class="mb-3 bg-light-one rounded p-2" aria-label={run.test_name ?? run.build_id}>
                        <div class="d-flex flex-wrap align-items-center gap-2 bg-white rounded border px-2 py-1">
                            <span class="badge border text-uppercase {StatusBadgeCSSClassMap[run.status] ?? StatusBadgeCSSClassMap.unknown}">
                                {titleCase(run.status.replaceAll("_", " "))}
                            </span>
                            <span class="fw-bold text-truncate run-name" title={run.build_id}>{run.test_name ?? run.build_id}</span>
                            {#if run.build_number}<span>#{run.build_number}</span>{/if}
                            <span class="small text-muted text-nowrap">{timestampToISODate(run.start_time)}</span>
                            {#if run.scylla_version}<span class="small text-muted text-truncate">{run.scylla_version}</span>{/if}
                            {#if run.run_id === event.run_id}<span class="badge text-bg-secondary">this run</span>{/if}
                            <a class="ms-auto btn btn-sm btn-primary text-nowrap" href={runLink(run)} target="_blank" rel="noopener">
                                <Fa icon={faExternalLinkAlt} /> Open run
                            </a>
                        </div>
                        {#each shown as found (eventKey(found))}
                            {@const expanded = expandedEvents[eventKey(found)]}
                            <div class="mt-2 ms-2">
                                <div class="d-flex flex-wrap align-items-center gap-2 small">
                                    <span class="badge {SeverityBadge[found.severity] ?? 'text-bg-secondary'}">{found.severity}</span>
                                    <span class="fw-bold">{found.event_type}</span>
                                    <span class="text-muted">{timestampToISODate(found.ts, true)}</span>
                                    <span class="badge text-bg-light border" title="Words of the query this event holds">{matchLabel(found.match)}</span>
                                </div>
                                <pre class="font-monospace p-2 rounded m-0 mt-1 bg-light-two message">{expanded ? found.message : found.message.slice(0, PREVIEW_LENGTH)}{#if found.message.length > PREVIEW_LENGTH} <button class="btn btn-sm btn-light" onclick={() => (expandedEvents[eventKey(found)] = !expanded)}>{expanded ? "Less" : "..."}</button>{/if}</pre>
                            </div>
                        {/each}
                        {#if group.events.length > 1 && !expandedRuns[run.run_id]}
                            <button class="mt-2 ms-2 btn btn-sm btn-link" onclick={() => (expandedRuns[run.run_id] = true)}>
                                {group.events.length - 1} more in this run
                            </button>
                        {/if}
                    </section>
                {/each}
            {/if}
        {/snippet}
    </ModalWindow>
{/if}

<style>
    .query {
        field-sizing: content;
        width: 100%;
        height: auto;
        min-block-size: calc(1lh + 0.75rem + 2px);
        max-block-size: calc(10lh + 0.75rem + 2px);
        resize: vertical;
    }

    .message {
        white-space: pre-wrap;
        overflow-wrap: anywhere;
    }

    .run-name {
        max-width: 40ch;
    }
</style>
