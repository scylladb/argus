<script lang="ts">
    import Fa from "svelte-fa";
    import { faClock, faPlus } from "@fortawesome/free-solid-svg-icons";
    import IssueBadge from "../../Common/IssueBadge.svelte";
    import { getUrl } from "../../Common/IssueTypes";
    import { timestampToISODate } from "../../Common/DateUtils";
    import { runUrl } from "../../Common/RunUtils";
    import type { RankedSimilarEvent } from "./similarEventsListing";

    interface Props {
        event: RankedSimilarEvent;
        issueAttach?: (url: string) => void;
    }

    let { event, issueAttach }: Props = $props();

    const buildLabel = $derived(event.build_id ?? `${event.run_id.slice(0, 8)}…`);
    const issues = $derived(event.issues ?? []);
    const startTime = $derived(event.start_time ? timestampToISODate(event.start_time) : "-");
</script>

<div class="similar-row row g-2 mx-0 align-items-center px-2 py-2" role="row">
    <div class="col-auto rank-col small text-muted font-monospace" role="cell">{event.rank}</div>
    <div class="col min-w-0" role="cell">
        <a
            class="d-block text-truncate"
            href={runUrl(event.build_job, event.build_number)}
            target="_blank"
            title="{buildLabel} ({event.run_id})"
        >
            {buildLabel}
        </a>
    </div>
    <div class="w-100 d-lg-none" role="presentation"></div>
    <div class="col-auto time-col small text-nowrap" role="cell">
        <span class="text-muted d-lg-none"><Fa icon={faClock} /></span>
        {startTime}
    </div>
    <div class="col-auto version-col min-w-0" role="cell">
        {#if event.version}
            <span class="badge bg-secondary text-truncate mw-100 align-middle" title={event.version}>{event.version}</span>
        {:else}
            -
        {/if}
    </div>
    <div class="col-12 col-lg-4 min-w-0 d-flex flex-column gap-1" role="cell">
        {#each issues as issue (getUrl(issue))}
            <div class="d-flex align-items-center gap-2 min-w-0">
                <button
                    type="button"
                    class="btn btn-sm btn-primary flex-shrink-0"
                    title="Add this issue to the current run"
                    aria-label="Add this issue to the current run"
                    onclick={() => issueAttach?.(getUrl(issue))}
                >
                    <Fa icon={faPlus} />
                </button>
                <div class="flex-grow-1 min-w-0"><IssueBadge {issue} /></div>
            </div>
        {:else}
            <span class="text-muted small">No issues</span>
        {/each}
    </div>
</div>

<style>
    .min-w-0 {
        min-width: 0;
    }

    .similar-row:hover {
        background-image: linear-gradient(
            rgba(var(--bs-emphasis-color-rgb), 0.075),
            rgba(var(--bs-emphasis-color-rgb), 0.075)
        );
    }
</style>
