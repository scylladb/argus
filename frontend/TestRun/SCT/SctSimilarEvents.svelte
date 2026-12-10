<script lang="ts" module>
    import type { SCTEvent } from "./SctEvents.svelte";
    import type { Issue } from "../../Common/IssueTypes";

    export interface SimilarEventExtended extends SCTEvent {
        build_id?: string;
        build_job?: string;
        build_number?: number | null;
        start_time?: string;
        version?: string;
        issues?: Issue[];
    }
</script>

<script lang="ts">
    import { faExclamationTriangle } from "@fortawesome/free-solid-svg-icons";
    import Fa from "svelte-fa";
    import { sendMessage } from "../../Stores/AlertStore";
    import ModalWindow from "../../Common/ModalWindow.svelte";
    import SimilarEventsList from "./SimilarEventsList.svelte";
    import { rankEvents, type RankedSimilarEvent } from "./similarEventsListing";

    interface Props {
        event: SCTEvent;
        runId: string;
        issueAttach?: (url: string) => void;
    }

    let { event, runId, issueAttach }: Props = $props();
    let showModal = $state(false);
    let candidates: RankedSimilarEvent[] = $state([]);
    let similarEvents: RankedSimilarEvent[] = $state([]);
    let exhausted = $state(false);
    let loadingSimilars = $state(false);
    let fetchingRunInfo = $state(false);
    const hasMore = $derived(!exhausted && similarEvents.length < candidates.length);

    const fetchSimilarEvents = async function () {
        loadingSimilars = true;
        try {
            const response = await fetch(`/api/v1/client/sct/${runId}/event/similar`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                },
                body: JSON.stringify({
                    severity: event.severity,
                    ts: event.ts,
                    limit: 50
                })
            });

            if (!response.ok) {
                throw new Error(`Failed to fetch similar events: ${response.statusText}`);
            }

            const data = await response.json();
            if (data.status === "ok") {
                candidates = rankEvents(data.response || []);
                if (candidates.length > 0) {
                    await fetchRunsInfo();
                }
            } else {
                throw new Error(data.response || "Unknown error");
            }
        } catch (error) {
            console.error("Error fetching similar events:", error);
            const errorMessage = error instanceof Error ? error.message : String(error);
            sendMessage("error", `Failed to fetch similar events: ${errorMessage}`, "SctEventSimilars::fetchSimilarEvents");
        } finally {
            loadingSimilars = false;
        }
    };

    const fetchRunsInfo = async function () {
        fetchingRunInfo = true;
        try {
            const loaded = new Set(similarEvents.map(e => e.run_id));
            const pending = candidates.filter(e => !loaded.has(e.run_id));
            const response = await fetch("/api/v1/client/sct/similar_runs_info", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                },
                body: JSON.stringify({
                    run_ids: pending.map(e => e.run_id),
                }),
            });

            if (response.ok) {
                const data = await response.json();
                if (data.status === "ok") {
                    const runsInfo = data.response;
                    const answered = pending
                        .filter(event => runsInfo[event.run_id] !== undefined)
                        .map(event => ({
                            ...event,
                            build_id: runsInfo[event.run_id]?.build_id,
                            build_job: runsInfo[event.run_id]?.build_job,
                            build_number: runsInfo[event.run_id]?.build_number,
                            start_time: runsInfo[event.run_id]?.start_time,
                            version: runsInfo[event.run_id]?.version,
                            issues: runsInfo[event.run_id]?.issues || [],
                        }));
                    exhausted = answered.length === 0;
                    similarEvents = [...similarEvents, ...answered];
                } else {
                    console.error("Error fetching similar runs info:", data);
                }
            } else {
                console.error("Failed to fetch similar runs info:", response.statusText);
            }
        } catch (error) {
            console.error("Error fetching similar runs info:", error);
            sendMessage("error", "Error fetching similar runs info", "SctEventSimilars::fetchRunsInfo");
        } finally {
            fetchingRunInfo = false;
        }
    };

    const toggleModal = async function () {
        if (!showModal && candidates.length === 0) {
            await fetchSimilarEvents();
        }
        showModal = !showModal;
    };

    const closeModal = function () {
        showModal = false;
    };

    const canShowSimilars = $derived(event.severity === "ERROR" || event.severity === "CRITICAL");
</script>

{#if canShowSimilars}
    <button
        class="ms-2 btn btn-sm btn-warning"
        onclick={toggleModal}
        disabled={loadingSimilars}
    >
        <Fa icon={faExclamationTriangle}/>
        {#if loadingSimilars}
            <span class="spinner-border spinner-border-sm"></span>
        {:else if candidates.length > 0}
            Found {candidates.length} Similar Events
        {:else}
            Find Similar Events
        {/if}
    </button>
{/if}

{#if showModal}
    <ModalWindow widthClass="w-75" on:modalClose={closeModal}>
        {#snippet title()}
            Similar Events {#if similarEvents.length > 0}({similarEvents.length}){/if}
        {/snippet}
        {#snippet body()}
            {#if loadingSimilars || (fetchingRunInfo && similarEvents.length === 0)}
                <div class="d-flex justify-content-center align-items-center" style="min-height: 200px;">
                    <div class="spinner-border" role="status">
                        <span class="visually-hidden">Loading similar events...</span>
                    </div>
                    <span class="ms-3">
                        {#if loadingSimilars}
                            Loading similar events...
                        {:else}
                            Loading run information...
                        {/if}
                    </span>
                </div>
            {:else if similarEvents.length === 0 && !hasMore}
                <div class="text-center text-muted p-4">
                    <p class="fs-5">No similar events found</p>
                    <p class="small">This event doesn't have any similar patterns in other test runs.</p>
                </div>
            {:else}
                <SimilarEventsList events={similarEvents} {issueAttach} />
                {#if hasMore}
                    <div class="d-flex flex-wrap justify-content-center align-items-center gap-3 mt-3">
                        <span class="small text-muted">
                            Showing {similarEvents.length} of {candidates.length} similar runs
                        </span>
                        <button class="btn btn-sm btn-outline-primary" onclick={fetchRunsInfo} disabled={fetchingRunInfo}>
                            {#if fetchingRunInfo}
                                <span class="spinner-border spinner-border-sm" aria-hidden="true"></span>
                            {/if}
                            Load more
                        </button>
                    </div>
                {/if}
            {/if}
        {/snippet}
    </ModalWindow>
{/if}
