<script lang="ts">
    import { createEventDispatcher, onMount } from "svelte";
    import Fa from "svelte-fa";
    import {faArrowRightArrowLeft, faBan, faChartLine, faPlus, faRefresh, faTimes, faTrash} from "@fortawesome/free-solid-svg-icons";
    import { StatusButtonCSSClassMap } from "../Common/TestStatus";
    import { Modal } from "bootstrap";
    import { sendMessage } from "../Stores/AlertStore";
    import { ResultsRoutes } from "../Common/ResultsRoutes";
    import { fetchJson } from "../Common/ApiUtils";
    import ConfirmDeleteModal from "../Common/ConfirmDeleteModal.svelte";
    import JobMoveModal from "./JobMoveModal.svelte";

    let {
        testInfo = {},
        testId,
        runs = [],
        clickedTestRuns = {},
        graphShown = false
    } = $props();

    const dispatch = createEventDispatcher();
    let sticky = $state(false);
    let header = $state();
    let ignoreReason = $state("");
    let modal = $state();
    let ignoreRunsDialog: HTMLElement | undefined = $state();
    let showGraphButton = $state(false);
    let innerWidth = $state(window.innerWidth);
    const smallScreen = $derived(innerWidth < 768);
    let deleteTarget: { id: string; build_number: number } | null = $state(null);
    let deleting = $state(false);
    const canDelete = $derived(!!testInfo.release?.user_editable);
    let moveRequested = $state(false);

    const confirmRunDelete = async () => {
        const run = deleteTarget;
        if (!run) return;
        deleting = true;
        try {
            await fetchJson(`/api/v1/test/${testId}/run/${run.id}`, { method: "DELETE" });
            deleteTarget = null;
            sendMessage("success", `Deleted run #${run.build_number}.`, "TestRunsSelector::confirmRunDelete");
            dispatch("runDeleted", { id: run.id });
        } catch (error) {
            sendMessage("error", error instanceof Error ? error.message : String(error), "TestRunsSelector::confirmRunDelete");
        } finally {
            deleting = false;
        }
    };

    const showGraphsButtonIfResultsExist = async function () {
        try {
            let res = await fetch(`${ResultsRoutes.test}?testId=${testId}`, {
                method: "HEAD"
            });
            if (res.status === 200) {
                showGraphButton = true;
            }
        } catch (error) {
            console.error("Error while finding if results are present:", error);
        }
    };

    onMount(() => {
        showGraphsButtonIfResultsExist();
        let observer = new IntersectionObserver((entries) => {
            let entry = entries[0];
            if (!entry) return;
            if (entry.intersectionRatio == 0 && !entry.isIntersecting) {
                sticky = true;
            } else {
                sticky = false;
            }
        }, {
            threshold: [0, 0.25, 0.5, 0.75, 1]
        });
        observer.observe(header);
    });

</script>

<svelte:window bind:innerWidth={innerWidth} />
<div class="h-small" bind:this={header}></div>
<div class="p-2 mb-2 bg-main" class:sticky={sticky && !smallScreen} class:border={sticky && !smallScreen} class:shadow={sticky && !smallScreen}>
    {#if sticky && !smallScreen}
        <div class="mb-1 p-1">
            {testInfo.test.name} ({testInfo.release.name}/{testInfo.group.name})
        </div>
    {/if}
    {#if showGraphButton}
        <div class="me-2 mb-2 d-inline-block">
            <button
                    title="Show graph"
                    aria-label="Show graph"
                    aria-expanded={graphShown}
                    aria-controls={graphShown ? "collapse-graphs" : undefined}
                    class="btn btn-light"
                    onclick={() => {
                dispatch("showGraph");
            }}
            >
                <Fa icon={faChartLine}/>
            </button>
        </div>
    {/if}
    {#each runs as run (run.id)}
        <div class="me-2 mb-2 d-inline-block">
            <div class="btn-group">
                <button
                    class:active={clickedTestRuns[run.id]}
                    class="btn {StatusButtonCSSClassMap[run.status]}"
                    type="button"
                    onclick={() => dispatch("runClick", { runId: run.id })}
                >
                    #{run.build_number}
                </button>
                {#if clickedTestRuns[run.id]}
                    <button
                        class="btn border-start-dark {StatusButtonCSSClassMap[run.status]}"
                        data-run-id={run.id}
                        onclick={() => {
                            dispatch("closeRun", { id: run.id });
                        }}
                    >
                        <Fa icon={faTimes} />
                    </button>
                    {#if canDelete}
                        <button
                            class="btn border-start-dark {StatusButtonCSSClassMap[run.status]}"
                            aria-label="Delete run #{run.build_number}"
                            title="Delete run #{run.build_number}"
                            onclick={() => (deleteTarget = run)}
                        >
                            <Fa icon={faTrash} />
                        </button>
                    {/if}
                {/if}
            </div>
        </div>
    {/each}
    <div class="me-2 mb-2 d-inline-block">
        <button
            title="Show more runs"
            aria-label="Show more runs"
            class="btn btn-light"
            onclick={() => {
                dispatch("increaseLimit");
            }}
        >
            <Fa icon={faPlus}/>
        </button>
    </div>
    <div class="me-2 mb-2 d-inline-block">
        <button
            class="btn btn-light"
            title="Ignore failed runs"
            onclick={() => {
                modal = new Modal(ignoreRunsDialog);
                modal.show();
            }}
        >
            <Fa icon={faBan}/>
        </button>
    </div>
    {#if canDelete}
        <div class="me-2 mb-2 d-inline-block">
            <button
                class="btn btn-light"
                title="Move job"
                aria-label="Move job"
                onclick={() => (moveRequested = true)}
            >
                <Fa icon={faArrowRightArrowLeft}/>
            </button>
        </div>
    {/if}
    <div class="d-inline-block">
        <button
            class="btn btn-light"
            onclick={() => dispatch("fetchNewRuns")}
            title="Fetch Runs"
        >
            <Fa icon={faRefresh}/>
        </button>
    </div>
</div>

{#if moveRequested}
    <JobMoveModal
        {testInfo}
        onMoved={(result) => {
            moveRequested = false;
            dispatch("testMoved", result);
        }}
        onClose={() => (moveRequested = false)}
    />
{/if}

{#if deleteTarget}
    <ConfirmDeleteModal
        heading={`Delete run #${deleteTarget.build_number}`}
        working={deleting}
        onConfirm={confirmRunDelete}
        onCancel={() => (deleteTarget = null)}
    >
        <p>
            This removes run <span class="fw-bold">#{deleteTarget.build_number}</span> of {testInfo.test.name}
            with its events, comments and results. This cannot be undone.
        </p>
    </ConfirmDeleteModal>
{/if}

<div class="modal" tabindex="-1" bind:this={ignoreRunsDialog}>
    <div class="modal-dialog">
        <div class="modal-content">
            <div class="modal-header">
                <h5 class="modal-title">Ignore runs</h5>
                <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close" title="Close"></button>
            </div>
            <div class="modal-body">
                <p>You have chosen to ignore failed and not investigated runs for {testInfo.test.name}.
                    To finish the process, please provide a reason</p>
                <textarea rows="10" bind:value={ignoreReason} style="width: 100%"></textarea>
            </div>
            <div class="modal-footer">
                <button
                    type="button"
                    class="btn btn-secondary"
                    onclick={() => {
                        modal.hide();
                        ignoreReason = "";
                    }}
                >
                    Cancel
                </button>
                <button
                    type="button"
                    class="btn btn-danger"
                    onclick={() => {
                        if (!ignoreReason) {
                            sendMessage("error", "Ignore reason cannot be empty", "TestRuns::component");
                            return;
                        }
                        modal.hide();

                        dispatch("ignoreRuns", {
                            testId: testInfo.test.id,
                            reason: ignoreReason,
                        });
                        ignoreReason = "";
                    }}
                >
                    Submit
                </button>
            </div>
        </div>
    </div>
</div>

<style>
    .border-start-dark {
        border-left: 1px solid rgb(81, 81, 81);
    }
    .active::before {
        font-family: "Noto Sans Packaged", "Noto Sans", sans-serif;
        content: "● ";
    }

    .sticky {
        position: sticky;
        top: 12px;
        z-index: 999;
        margin: 1em;
        border-radius: 4px;
    }

    .h-small {
        height: 4px;
    }
</style>
