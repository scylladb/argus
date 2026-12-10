<script lang="ts">
    import { onMount } from "svelte";
    import { sendMessage } from "../Stores/AlertStore";
    import ViewEditor from "./ViewEditor.svelte";
    import ViewListItem from "./ViewListItem.svelte";
    import type { View } from "../Views/Views.svelte";
    import type { ResolvedView } from "../Views/viewEditing";
    import type { APIError } from "../TestRun/TestRun.svelte";

    let allViews: View[] = $state([]);
    let editing: ResolvedView | null = $state(null);

    const reportError = function (error: unknown, action: string, source: string) {
        if ((error as APIError)?.status === "error") {
            sendMessage("error", `API Error when ${action}.\nMessage: ${(error as APIError).response.arguments[0]}`, source);
        } else {
            sendMessage("error", `A backend error occurred when ${action}`, source);
            console.log(error);
        }
    };

    const fetchAllViews = async function () {
        try {
            const response = await fetch("/api/v1/views/all");
            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }
            allViews = json.response;
        } catch (error) {
            reportError(error, "fetching views", "ViewManager::fetchAll");
        }
    };

    const deleteView = async function (viewId: string) {
        try {
            const response = await fetch("/api/v1/views/delete", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                },
                body: JSON.stringify({ viewId }),
            });
            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }
            if (editing?.id == viewId) editing = null;
            await fetchAllViews();
        } catch (error) {
            reportError(error, "deleting a view", "ViewManager::delete");
        }
    };

    const onSaved = async function () {
        editing = null;
        await fetchAllViews();
    };

    onMount(() => {
        fetchAllViews();
    });
</script>

<div class="bg-white rounded p-2 shadow-sm my-2">
    <div>
        <h4>View Manager</h4>
    </div>
    <div class="mx-2">{editing ? `Editing ${editing.display_name || editing.name}` : "Create new"}</div>
    {#key editing?.id}
        <ViewEditor view={editing ?? undefined} {onSaved} onCancel={editing ? () => (editing = null) : undefined} />
    {/key}
    <div class="rounded p-2 m-2 shadow-sm">
        All Views
        <div>
            {#each allViews as view (view.id)}
                <ViewListItem {view} on:viewUpdateRequested={(e) => (editing = e.detail)} on:delete={(e) => deleteView(e.detail)}/>
            {:else}
                <div>No views created.</div>
            {/each}
        </div>
    </div>
</div>
