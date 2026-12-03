<script lang="ts">
    import { SvelteSet } from "svelte/reactivity";
    import ModalWindow from "../../Common/ModalWindow.svelte";
    import { fetchJson } from "../../Common/ApiUtils";
    import { sendMessage } from "../../Stores/AlertStore";
    import PickList from "./PickList.svelte";
    import type { AddBody, Release } from "./monitoredApi";

    interface Plan {
        id: string;
        name: string;
        target_version: string;
        tests: string[];
        groups: string[];
    }

    interface Props {
        releases: Release[];
        onAdd: (body: AddBody) => void;
        onClose: () => void;
    }

    let { releases, onAdd, onClose }: Props = $props();
    const selectId = $props.id();
    let releaseId = $state("");
    let plans = $state<Plan[]>([]);
    const selected = new SvelteSet<string>();

    const entries = $derived(
        plans.map((plan) => ({
            id: plan.id,
            name: plan.name,
            detail: plan.target_version,
            count: `${plan.tests.length} tests, ${plan.groups.length} groups`,
        }))
    );

    const loadPlans = async () => {
        selected.clear();
        plans = [];
        if (!releaseId) return;
        try {
            plans = await fetchJson<Plan[]>(`/api/v1/planning/release/${releaseId}/all`);
        } catch (error) {
            sendMessage("error", error instanceof Error ? error.message : String(error), "AddFromPlan");
        }
    };

    const toggle = (id: string) => (selected.has(id) ? selected.delete(id) : selected.add(id));
    const submit = () => {
        const planIds = [...selected];
        onAdd({ plan_ids: planIds, source: `plan:${planIds[0]}` });
    };
</script>

<ModalWindow on:modalClose={onClose}>
    {#snippet title()}
        <div>Add the tests of a release plan</div>
    {/snippet}
    {#snippet body()}
        <div class="d-flex flex-column gap-3">
            <div>
                <label class="form-label" for={selectId}>Release</label>
                <select class="form-select" id={selectId} bind:value={releaseId} onchange={loadPlans}>
                    <option value="">Choose a release</option>
                    {#each releases as option (option.id)}
                        <option value={option.id}>{option.pretty_name || option.name}</option>
                    {/each}
                </select>
            </div>
            {#if releaseId}
                <PickList {entries} {selected} onToggle={toggle} />
            {/if}
            <div class="d-flex justify-content-end">
                <button class="btn btn-primary" disabled={selected.size === 0} onclick={submit}>
                    Add {selected.size || ""} {selected.size === 1 ? "plan" : "plans"}
                </button>
            </div>
        </div>
    {/snippet}
</ModalWindow>
