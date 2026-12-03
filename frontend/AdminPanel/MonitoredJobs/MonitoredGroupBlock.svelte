<script lang="ts">
    import MonitoredTestRow from "./MonitoredTestRow.svelte";
    import type { JobGroup } from "./monitoredApi";

    interface Props {
        group: JobGroup;
        groupSelected: boolean;
        selectedTests: Set<string>;
        onToggleGroup: () => void;
        onToggleTest: (testId: string) => void;
        onInclude: (testId: string) => void;
    }

    let { group, groupSelected, selectedTests, onToggleGroup, onToggleTest, onInclude }: Props = $props();
</script>

<section class="rounded bg-white shadow-sm">
    <div class="d-flex flex-wrap align-items-center gap-3 px-3 py-2">
        <input
            class="form-check-input mt-0"
            type="checkbox"
            checked={groupSelected}
            aria-label="Select group {group.name}"
            onchange={onToggleGroup}
        />
        <div class="fw-bold">{group.name}</div>
        {#if group.whole}
            <span class="badge bg-primary text-white" title="New tests of this group are monitored too">Whole group</span>
        {/if}
        <div class="small text-muted">{group.release}</div>
        <div class="small text-muted ms-auto">{group.items.length} on this page</div>
    </div>
    {#each group.items as item (item.test_id)}
        <MonitoredTestRow
            {item}
            selected={selectedTests.has(item.test_id)}
            locked={groupSelected}
            onToggle={() => onToggleTest(item.test_id)}
            onInclude={() => onInclude(item.test_id)}
        />
    {/each}
</section>
