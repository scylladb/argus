<script lang="ts">
    import ModalWindow from "../../Common/ModalWindow.svelte";
    import ReleasePlannerGridView from "../../ReleasePlanner/ReleasePlannerGridView.svelte";
    import { gridToBody, type AddBody, type Release } from "./monitoredApi";

    interface Props {
        releases: Release[];
        onAdd: (body: AddBody) => void;
        onClose: () => void;
    }

    let { releases, onAdd, onClose }: Props = $props();
    const selectId = $props.id();
    let releaseId = $state("");
    const release = $derived(releases.find((candidate) => candidate.id === releaseId));
</script>

<ModalWindow widthClass="w-75" dismissible={false} on:modalClose={onClose}>
    {#snippet title()}
        <div>Add from the release grid</div>
    {/snippet}
    {#snippet body()}
        <div class="d-flex flex-column gap-3">
            <div>
                <label class="form-label" for={selectId}>Release</label>
                <select class="form-select" id={selectId} bind:value={releaseId}>
                    <option value="">Choose a release</option>
                    {#each releases as option (option.id)}
                        <option value={option.id}>{option.pretty_name || option.name}</option>
                    {/each}
                </select>
            </div>
            {#if release}
                {#key release.id}
                    <ReleasePlannerGridView
                        {release}
                        mode="multi"
                        format="map"
                        selectingFor={null}
                        on:gridViewConfirmed={(event) => onAdd(gridToBody(event.detail))}
                    />
                {/key}
            {/if}
        </div>
    {/snippet}
</ModalWindow>
