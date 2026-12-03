<script lang="ts">
    interface Entry {
        id: string;
        name: string;
        detail: string;
        count: string;
    }

    interface Props {
        entries: Entry[];
        selected: Set<string>;
        onToggle: (id: string) => void;
    }

    let { entries, selected, onToggle }: Props = $props();
</script>

<div class="d-flex flex-column gap-2 bg-light-one rounded p-2 pick-list">
    {#each entries as entry (entry.id)}
        <label class="d-flex align-items-center gap-3 rounded bg-white shadow-sm px-3 py-2">
            <input
                class="form-check-input mt-0"
                type="checkbox"
                checked={selected.has(entry.id)}
                onchange={() => onToggle(entry.id)}
            />
            <span class="flex-grow-1">
                <span class="d-block">{entry.name}</span>
                {#if entry.detail}
                    <span class="d-block small text-muted">{entry.detail}</span>
                {/if}
            </span>
            <span class="small text-muted text-nowrap">{entry.count}</span>
        </label>
    {:else}
        <div class="text-muted small p-2">Nothing to show.</div>
    {/each}
</div>

<style>
    .pick-list {
        max-height: 60vh;
        overflow-y: auto;
    }
</style>
