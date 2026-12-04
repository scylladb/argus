<script lang="ts">
    import { onMount } from "svelte";
    import { SvelteSet } from "svelte/reactivity";
    import Fa from "svelte-fa";
    import { faEye, faListCheck, faTableCells, faTrash } from "@fortawesome/free-solid-svg-icons";
    import { fetchJson } from "../../Common/ApiUtils";
    import { sendMessage } from "../../Stores/AlertStore";
    import ConfirmDeleteModal from "../../Common/ConfirmDeleteModal.svelte";
    import SidebarSearch from "../../WorkArea/Sidebar/SidebarSearch.svelte";
    import type { SearchHit } from "../../WorkArea/Sidebar/sidebarState.svelte";
    import MonitoredGroupBlock from "./MonitoredGroupBlock.svelte";
    import MonitoredPager from "./MonitoredPager.svelte";
    import AddFromGrid from "./AddFromGrid.svelte";
    import AddFromPlan from "./AddFromPlan.svelte";
    import AddFromView from "./AddFromView.svelte";
    import {
        PAGE_SIZE,
        addMonitored,
        describeAdd,
        groupItems,
        hitToBody,
        listMonitored,
        removeMonitored,
        type AddBody,
        type JobItem,
        type Release,
    } from "./monitoredApi";

    const filterId = $props.id();
    let items = $state<JobItem[]>([]);
    let total = $state(0);
    let page = $state(0);
    let query = $state("");
    let releaseId = $state("");
    let releases = $state<Release[]>([]);
    let dialog = $state<"grid" | "plan" | "view" | null>(null);
    let confirming = $state(false);
    let working = $state(false);
    let queryTimer: ReturnType<typeof setTimeout> | undefined;
    const selectedTests = new SvelteSet<string>();
    const selectedGroups = new SvelteSet<string>();

    const groups = $derived(groupItems(items));
    const pages = $derived(Math.ceil(total / PAGE_SIZE));
    const selectedCount = $derived(selectedTests.size + selectedGroups.size);

    const fail = (error: unknown) =>
        sendMessage("error", error instanceof Error ? error.message : String(error), "MonitoredJobsManager");

    const load = async () => {
        try {
            const result = await listMonitored({ query, releaseId, offset: page * PAGE_SIZE, limit: PAGE_SIZE });
            const lastPage = Math.max(0, Math.ceil(result.total / PAGE_SIZE) - 1);
            if (result.items.length === 0 && page > lastPage) {
                page = lastPage;
                return load();
            }
            items = result.items;
            total = result.total;
        } catch (error) {
            fail(error);
        }
    };

    const reload = () => {
        page = 0;
        return load();
    };

    const onQuery = () => {
        clearTimeout(queryTimer);
        queryTimer = setTimeout(reload, 300);
    };

    const goTo = (next: number) => {
        page = next;
        load();
    };

    const add = async (body: AddBody) => {
        try {
            sendMessage("success", describeAdd(await addMonitored(body)), "MonitoredJobsManager");
            dialog = null;
            await load();
        } catch (error) {
            fail(error);
        }
    };

    const pick = (hit: SearchHit) => {
        const body = hitToBody(hit);
        if (body) {
            add(body);
        } else {
            sendMessage("info", "Pick a test or a group. A whole release cannot be monitored.", "MonitoredJobsManager");
        }
    };

    const toggleGroup = (groupId: string) => {
        if (selectedGroups.has(groupId)) {
            selectedGroups.delete(groupId);
        } else {
            selectedGroups.add(groupId);
        }
    };

    const toggleTest = (testId: string) => {
        if (selectedTests.has(testId)) {
            selectedTests.delete(testId);
        } else {
            selectedTests.add(testId);
        }
    };

    const remove = async () => {
        working = true;
        try {
            const { tests, groups } = await removeMonitored({
                test_ids: [...selectedTests],
                group_ids: [...selectedGroups],
            });
            sendMessage("success", `Removed ${tests} tests and ${groups} groups.`, "MonitoredJobsManager");
            selectedTests.clear();
            selectedGroups.clear();
            confirming = false;
            await load();
        } catch (error) {
            fail(error);
        } finally {
            working = false;
        }
    };

    onMount(async () => {
        await load();
        try {
            releases = await fetchJson<Release[]>("/api/v1/releases");
        } catch (error) {
            fail(error);
        }
    });
</script>

<div class="d-flex flex-column gap-3 py-3">
    <div class="d-flex flex-wrap align-items-end gap-2">
        <div>
            <h4 class="mb-0">Autoinvestigation</h4>
            <div class="small text-muted">Tests Zeus monitors and investigates. {total} in total.</div>
        </div>
        <div class="ms-auto d-flex flex-wrap gap-2">
            <button class="btn btn-outline-primary" onclick={() => (dialog = "grid")}>
                <Fa icon={faTableCells} /> Add from grid
            </button>
            <button class="btn btn-outline-primary" onclick={() => (dialog = "plan")}>
                <Fa icon={faListCheck} /> Add from plan
            </button>
            <button class="btn btn-outline-primary" onclick={() => (dialog = "view")}>
                <Fa icon={faEye} /> Add from view
            </button>
        </div>
    </div>
    <div>
        <SidebarSearch scope={null} onPick={pick} />
    </div>
    <div class="d-flex flex-wrap align-items-center gap-2">
        <label class="visually-hidden" for={filterId}>Filter monitored tests</label>
        <input
            class="form-control w-auto flex-grow-1"
            id={filterId}
            type="search"
            placeholder="Filter by test, build id or group"
            bind:value={query}
            oninput={onQuery}
        />
        <select class="form-select w-auto" aria-label="Release" bind:value={releaseId} onchange={reload}>
            <option value="">All releases</option>
            {#each releases as release (release.id)}
                <option value={release.id}>{release.pretty_name || release.name}</option>
            {/each}
        </select>
        <button class="btn btn-danger" disabled={selectedCount === 0} onclick={() => (confirming = true)}>
            <Fa icon={faTrash} /> Remove selected
        </button>
    </div>
    <div class="d-flex flex-column gap-2 bg-light-one rounded p-2">
        {#each groups as group (group.id)}
            <MonitoredGroupBlock
                {group}
                groupSelected={selectedGroups.has(group.id)}
                {selectedTests}
                onToggleGroup={() => toggleGroup(group.id)}
                onToggleTest={toggleTest}
                onInclude={(testId) => add({ test_ids: [testId], source: "include" })}
            />
        {:else}
            <div class="text-muted p-3">No monitored tests.</div>
        {/each}
    </div>
    <MonitoredPager {page} {pages} onPage={goTo} />
</div>

{#if dialog === "grid"}
    <AddFromGrid {releases} onAdd={add} onClose={() => (dialog = null)} />
{:else if dialog === "plan"}
    <AddFromPlan {releases} onAdd={add} onClose={() => (dialog = null)} />
{:else if dialog === "view"}
    <AddFromView onAdd={add} onClose={() => (dialog = null)} />
{/if}

{#if confirming}
    <ConfirmDeleteModal
        heading="Remove monitored tests"
        confirmLabel="Remove"
        {working}
        onConfirm={remove}
        onCancel={() => (confirming = false)}
    >
        <p>
            Zeus stops investigating {selectedTests.size} selected tests. {selectedGroups.size} selected groups
            stop being monitored, with their tests and exclusions. A test of a group that stays monitored is
            excluded instead.
        </p>
    </ConfirmDeleteModal>
{/if}
