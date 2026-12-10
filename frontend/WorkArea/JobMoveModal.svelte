<script lang="ts">
    import { untrack } from "svelte";
    import Fa from "svelte-fa";
    import { faArrowRight } from "@fortawesome/free-solid-svg-icons";
    import ModalWindow from "../Common/ModalWindow.svelte";
    import SearchBar from "../ReleasePlanner/SearchBar.svelte";
    import { fetchJson } from "../Common/ApiUtils";
    import { timestampToISODate } from "../Common/DateUtils";
    import { sendMessage } from "../Stores/AlertStore";

    interface TestRef {
        id: string | null;
        build_id: string;
        name: string;
        release: string;
        group: string;
        plugin_name: string | null;
    }

    interface MovePreview {
        mode: "merge" | "rename";
        source: TestRef;
        target: TestRef;
        runs: { id: string; plugin_name: string; build_number: number | null; start_time: string }[];
        references: { table: string; count: number; names: string[] }[];
        build_number_collisions: number[];
        jenkins: { action: string; source: string | null; target: string | null; note: string | null };
        warnings: string[];
        blockers: string[];
    }

    interface MoveResult {
        mode: "merge" | "rename";
        test_id: string;
        build_id: string;
        runs_moved: number;
    }

    interface Props {
        testInfo: any;
        onMoved: (result: MoveResult) => void;
        onClose: () => void;
    }

    let { testInfo, onMoved, onClose }: Props = $props();

    const testId: string = $derived(testInfo.test.id);
    const currentBuildId: string = $derived(testInfo.test.build_system_id ?? "");
    let mode: "existing" | "buildId" = $state("existing");
    let target: { id: string; name: string; release?: string; group?: string } | null = $state(null);
    let buildId = $state(untrack(() => testInfo.test.build_system_id ?? ""));
    let preview: MovePreview | null = $state(null);
    let loading = $state(false);
    let moving = $state(false);
    let previewError = $state("");
    let requestSeq = 0;

    const request = $derived.by(() => {
        if (mode === "existing") {
            return target ? { targetTestId: target.id } : null;
        }
        const typed = buildId.trim();
        return typed && typed !== currentBuildId ? { buildId: typed } : null;
    });
    const canMove = $derived(!!preview && !loading && !moving && preview.blockers.length === 0);

    const jenkinsLine = (jenkins: MovePreview["jenkins"]): string => {
        switch (jenkins.action) {
            case "rename":
                return `Renames the job ${jenkins.source} to ${jenkins.target}, keeping its builds.`;
            case "relocate":
                return `Moves the job ${jenkins.source} to ${jenkins.target}, keeping its builds.`;
            case "delete":
                return `Deletes the job ${jenkins.source} and its builds.`;
            default:
                return jenkins.note ?? "";
        }
    };

    $effect(() => {
        const body = request;
        const seq = ++requestSeq;
        preview = null;
        previewError = "";
        if (!body) {
            loading = false;
            return;
        }
        loading = true;
        const timer = setTimeout(async () => {
            try {
                const result = await fetchJson<MovePreview>(`/api/v1/test/${testId}/move/preview`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(body),
                });
                if (seq === requestSeq) preview = result;
            } catch (error) {
                if (seq === requestSeq) previewError = error instanceof Error ? error.message : String(error);
            } finally {
                if (seq === requestSeq) loading = false;
            }
        }, 300);
        return () => clearTimeout(timer);
    });

    const pickTarget = (event: CustomEvent) => {
        const [item] = event.detail.items;
        if (item) target = { id: item.id, name: item.name, release: item.release, group: item.group };
    };

    const move = async () => {
        if (!canMove || !request) return;
        moving = true;
        try {
            const result = await fetchJson<MoveResult>(`/api/v1/test/${testId}/move`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(request),
            });
            sendMessage("success", `Moved ${testInfo.test.name} to ${result.build_id}: ${result.runs_moved} runs moved.`,
                "JobMoveModal::move");
            onMoved(result);
        } catch (error) {
            sendMessage("error", error instanceof Error ? error.message : String(error), "JobMoveModal::move");
        } finally {
            moving = false;
        }
    };
</script>

<ModalWindow widthClass="w-75" on:modalClose={onClose}>
    {#snippet title()}
        Move job {testInfo.test.name}
    {/snippet}
    {#snippet body()}
        <ul class="nav nav-tabs mb-3">
            <li class="nav-item">
                <button class="nav-link" class:active={mode === "existing"} aria-pressed={mode === "existing"}
                    onclick={() => (mode = "existing")}>Simple</button>
            </li>
            <li class="nav-item">
                <button class="nav-link" class:active={mode === "buildId"} aria-pressed={mode === "buildId"}
                    onclick={() => (mode = "buildId")}>Advanced</button>
            </li>
        </ul>

        {#if mode === "existing"}
            <SearchBar release={null} mode="single" targetType="test" on:selected={pickTarget} />
            {#if target}
                <div class="mt-2 text-muted">
                    Target: <span class="fw-bold">{target.name}</span>
                    {#if target.release}({target.release}{target.group ? ` / ${target.group}` : ""}){/if}
                </div>
            {/if}
        {:else}
            <label class="form-label" for="job-move-build-id">Build ID</label>
            <input id="job-move-build-id" class="form-control font-monospace" bind:value={buildId}
                placeholder="release/group/job" />
            <div class="form-text">
                A build ID that another job holds merges this job into it. Any other build ID renames this job.
            </div>
        {/if}

        <div class="mt-3">
            {#if loading}
                <div class="text-muted"><span class="spinner-border spinner-border-sm me-2"></span>Checking the move…</div>
            {:else if previewError}
                <div class="alert alert-danger mb-0">{previewError}</div>
            {:else if preview}
                <div class="rounded bg-light-one shadow-sm p-3" data-testid="move-preview">
                    <div class="move-pair mb-3">
                        <div class="bg-white rounded shadow-sm p-2">
                            <div class="text-muted small">From</div>
                            <div class="fw-bold">{preview.source.name}</div>
                            <div class="font-monospace small text-break">{preview.source.build_id}</div>
                            <div class="small text-muted">{preview.source.release} / {preview.source.group}</div>
                            {#if preview.mode === "merge"}
                                <div class="small text-danger">Deleted after the merge</div>
                            {/if}
                        </div>
                        <div class="d-flex align-items-center"><Fa icon={faArrowRight} /></div>
                        <div class="bg-white rounded shadow-sm p-2">
                            <div class="text-muted small">{preview.mode === "merge" ? "Merged into" : "Renamed to"}</div>
                            <div class="fw-bold">{preview.target.name}</div>
                            <div class="font-monospace small text-break">{preview.target.build_id}</div>
                            <div class="small text-muted">{preview.target.release} / {preview.target.group}</div>
                        </div>
                    </div>

                    {#if preview.blockers.length > 0}
                        <div class="alert alert-danger" role="alert">
                            <div class="fw-bold">The move is not possible:</div>
                            <ul class="mb-0">
                                {#each preview.blockers as blocker (blocker)}<li>{blocker}</li>{/each}
                            </ul>
                        </div>
                    {/if}
                    {#if preview.warnings.length > 0}
                        <div class="alert alert-warning">
                            <ul class="mb-0">
                                {#each preview.warnings as warning (warning)}<li>{warning}</li>{/each}
                            </ul>
                            {#if preview.build_number_collisions.length > 0}
                                <div class="mt-1 small">
                                    In both jobs: {preview.build_number_collisions.map((n) => `#${n}`).join(", ")}
                                </div>
                            {/if}
                        </div>
                    {/if}
                    {#if preview.jenkins.action !== "none" || preview.jenkins.note}
                        <p class="mb-3 text-break"><span class="fw-bold">Jenkins:</span> {jenkinsLine(preview.jenkins)}</p>
                    {/if}

                    <div class="move-columns">
                        <div class="bg-white rounded shadow-sm p-2">
                            <h6>Runs moved ({preview.runs.length})</h6>
                            {#if preview.runs.length > 0}
                                <div class="move-scroll">
                                    <table class="table table-sm mb-0">
                                        <thead><tr><th>Build</th><th>Started</th><th>Plugin</th></tr></thead>
                                        <tbody>
                                            {#each preview.runs as run (run.id)}
                                                <tr>
                                                    <td>{run.build_number !== null ? `#${run.build_number}` : "—"}</td>
                                                    <td>{timestampToISODate(run.start_time)}</td>
                                                    <td>{run.plugin_name}</td>
                                                </tr>
                                            {/each}
                                        </tbody>
                                    </table>
                                </div>
                            {:else}
                                <div class="text-muted">The job has no runs.</div>
                            {/if}
                        </div>
                        <div class="bg-white rounded shadow-sm p-2">
                            <h6>References updated</h6>
                            {#if preview.references.length > 0}
                                <table class="table table-sm mb-0">
                                    <thead><tr><th>Table</th><th>Rows</th><th></th></tr></thead>
                                    <tbody>
                                        {#each preview.references as reference (reference.table)}
                                            <tr>
                                                <td>{reference.table}</td>
                                                <td>{reference.count}</td>
                                                <td class="small text-muted">{reference.names.join(", ")}</td>
                                            </tr>
                                        {/each}
                                    </tbody>
                                </table>
                            {:else}
                                <div class="text-muted">No references change.</div>
                            {/if}
                        </div>
                    </div>
                </div>
            {:else}
                <div class="text-muted">
                    {mode === "existing" ? "Pick the job to move into." : "Type the build ID to move to."}
                </div>
            {/if}
        </div>

        <div class="d-flex justify-content-end gap-2 mt-3">
            <button class="btn btn-secondary" onclick={onClose}>Cancel</button>
            <button class="btn btn-danger" disabled={!canMove} onclick={move}>
                {#if moving}<span class="spinner-border spinner-border-sm me-1"></span>{/if}
                Move
            </button>
        </div>
    {/snippet}
</ModalWindow>

<style>
    .move-pair {
        display: grid;
        grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
        gap: 0.5rem;
    }

    .move-columns {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(22rem, 1fr));
        gap: 0.5rem;
    }

    .move-scroll {
        max-height: 16rem;
        overflow-y: auto;
    }
</style>
