<script lang="ts">
    import { onMount } from "svelte";
    import { SvelteSet } from "svelte/reactivity";
    import ModalWindow from "../../Common/ModalWindow.svelte";
    import { fetchJson } from "../../Common/ApiUtils";
    import { sendMessage } from "../../Stores/AlertStore";
    import PickList from "./PickList.svelte";
    import type { AddBody } from "./monitoredApi";

    interface View {
        id: string;
        name: string;
        display_name: string | null;
        description: string | null;
        tests: string[];
    }

    interface Props {
        onAdd: (body: AddBody) => void;
        onClose: () => void;
    }

    let { onAdd, onClose }: Props = $props();
    const filterId = $props.id();
    let views = $state<View[]>([]);
    let filter = $state("");
    const selected = new SvelteSet<string>();

    const entries = $derived(
        views
            .filter((view) =>
                `${view.display_name ?? ""} ${view.name} ${view.description ?? ""}`
                    .toLowerCase()
                    .includes(filter.trim().toLowerCase())
            )
            .map((view) => ({
                id: view.id,
                name: view.display_name || view.name,
                detail: view.description ?? "",
                count: `${view.tests.length} tests`,
            }))
    );

    onMount(async () => {
        try {
            views = await fetchJson<View[]>("/api/v1/views/all");
        } catch (error) {
            sendMessage("error", error instanceof Error ? error.message : String(error), "AddFromView");
        }
    });

    const toggle = (id: string) => (selected.has(id) ? selected.delete(id) : selected.add(id));
    const submit = () => {
        const viewIds = [...selected];
        onAdd({ view_ids: viewIds, source: `view:${viewIds[0]}` });
    };
</script>

<ModalWindow on:modalClose={onClose}>
    {#snippet title()}
        <div>Add the tests of a view</div>
    {/snippet}
    {#snippet body()}
        <div class="d-flex flex-column gap-3">
            <div>
                <label class="form-label" for={filterId}>Filter views</label>
                <input class="form-control" id={filterId} type="search" bind:value={filter} />
            </div>
            <PickList {entries} {selected} onToggle={toggle} />
            <div class="d-flex justify-content-end">
                <button class="btn btn-primary" disabled={selected.size === 0} onclick={submit}>
                    Add {selected.size || ""} {selected.size === 1 ? "view" : "views"}
                </button>
            </div>
        </div>
    {/snippet}
</ModalWindow>
