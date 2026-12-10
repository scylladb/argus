<script lang="ts">
    import { userList } from "../../Stores/UserlistSubscriber";
    import { ago, displayName } from "../../Chat/chatFormat";
    import type { JobItem } from "./monitoredApi";

    interface Props {
        item: JobItem;
        selected: boolean;
        locked: boolean;
        onToggle: () => void;
        onInclude: () => void;
    }

    let { item, selected, locked, onToggle, onInclude }: Props = $props();
    const label = $derived(item.pretty_name || item.name);
</script>

<div class:text-muted={item.excluded} class="monitored-row d-flex flex-wrap align-items-center gap-3 px-3 py-2 border-top">
    {#if item.excluded}
        <button class="btn btn-sm btn-outline-success" aria-label="Include {label}" onclick={onInclude}>
            Include
        </button>
    {:else}
        <input
            class="form-check-input mt-0"
            type="checkbox"
            checked={selected || locked}
            disabled={locked}
            aria-label="Select {label}"
            onchange={onToggle}
        />
    {/if}
    <div class="flex-grow-1 min-w-0">
        <div class="text-truncate">
            {label}
            {#if !item.enabled}
                <span class="badge bg-secondary text-white ms-1">Disabled</span>
            {/if}
            {#if item.excluded}
                <span class="badge bg-warning text-dark ms-1">Excluded</span>
            {/if}
        </div>
        <div class="small text-muted font-monospace text-truncate">{item.build_id}</div>
    </div>
    <div class="small text-muted text-nowrap">{item.plugin_name ?? ""}</div>
    <div class="small text-muted text-nowrap" title={item.added_at ?? ""}>
        {displayName(item.added_by, $userList)}, {ago(item.added_at)}
    </div>
    <div class="d-flex gap-2">
        <a class="btn btn-sm btn-outline-primary" href={item.argus_url}>Argus</a>
        {#if item.jenkins_url}
            <a class="btn btn-sm btn-outline-secondary" href={item.jenkins_url} target="_blank" rel="noopener">
                Jenkins
            </a>
        {/if}
    </div>
</div>

<style>
    .min-w-0 {
        min-width: 0;
    }
</style>
