<script lang="ts">
    import Fa from "svelte-fa";
    import { faSortDown, faSortUp } from "@fortawesome/free-solid-svg-icons";
    import SimilarEventRow from "./SimilarEventRow.svelte";
    import { DEFAULT_SORT, nextSort, sortSimilarEvents, type RankedSimilarEvent, type SortKey, type SortState } from "./similarEventsListing";

    interface Props {
        events: RankedSimilarEvent[];
        issueAttach?: (url: string) => void;
    }

    let { events, issueAttach }: Props = $props();

    const COLUMNS: { key: SortKey; label: string; name?: string; classes: string }[] = [
        { key: "rank", label: "#", name: "Similarity rank", classes: "col-auto rank-col" },
        { key: "build", label: "Build", classes: "col-auto col-lg" },
        { key: "start_time", label: "Started", classes: "col-auto time-col" },
        { key: "version", label: "Version", classes: "col-auto version-col" },
        { key: "issues", label: "Issues", classes: "col-auto col-lg-4" },
    ];

    let sort: SortState = $state(DEFAULT_SORT);
    const visible = $derived(sortSimilarEvents(events, sort));

    const ariaSort = (key: SortKey): "ascending" | "descending" | "none" => {
        if (sort.key !== key) {
            return "none";
        }
        return sort.direction === "asc" ? "ascending" : "descending";
    };
</script>

<div class="similar-list p-2 rounded bg-light-one" role="table" aria-label="Similar events">
    <div role="rowgroup">
        <div class="similar-header row g-2 mx-0 align-items-center px-2 pb-2 small text-muted text-uppercase" role="row">
            <span class="col-12 d-lg-none" aria-hidden="true">Sort by</span>
            {#each COLUMNS as column (column.key)}
                <div class={column.classes} role="columnheader" aria-sort={ariaSort(column.key)}>
                    <button
                        type="button"
                        class="sort-button btn btn-link btn-sm px-2 py-0 p-lg-0 text-decoration-none text-uppercase"
                        class:fw-semibold={sort.key === column.key}
                        class:active={sort.key === column.key}
                        title={column.name}
                        onclick={() => (sort = nextSort(sort, column.key))}
                    >
                        {#if column.name}
                            <span aria-hidden="true">{column.label}</span>
                            <span class="visually-hidden">{column.name}</span>
                        {:else}
                            {column.label}
                        {/if}
                        {#if sort.key === column.key}
                            <Fa icon={sort.direction === "asc" ? faSortUp : faSortDown} />
                        {/if}
                    </button>
                </div>
            {/each}
        </div>
    </div>
    <div class="similar-rows rounded bg-white shadow-sm" role="rowgroup">
        {#each visible as event (event.run_id)}
            <SimilarEventRow {event} {issueAttach} />
        {/each}
    </div>
</div>

<style>
    .similar-list {
        box-shadow: var(--bs-box-shadow-inset);
    }

    .similar-header,
    .similar-rows {
        scrollbar-gutter: stable;
    }

    .similar-header {
        overflow-y: hidden;
    }

    .similar-rows {
        max-height: 60vh;
        overflow-y: auto;
    }

    .similar-rows :global(.similar-row + .similar-row) {
        border-top: var(--bs-border-width) solid var(--bs-border-color);
    }

    .sort-button {
        color: inherit;
    }

    @media (max-width: 991.98px) {
        .sort-button {
            border: var(--bs-border-width) solid var(--bs-border-color);
            border-radius: var(--bs-border-radius-pill);
            background-color: var(--bs-body-bg);
        }

        .sort-button.active {
            border-color: var(--bs-primary);
            color: var(--bs-primary);
        }
    }

    @media (min-width: 992px) {
        .similar-list :global(.rank-col) {
            width: 3rem;
        }

        .similar-list :global(.time-col) {
            width: 9.5rem;
        }

        .similar-list :global(.version-col) {
            width: 13rem;
        }
    }
</style>
