<script lang="ts">
    import MonitorToggle from "./MonitorToggle.svelte";

    let { testId, onOuterClick }: { testId: string; onOuterClick: () => void } = $props();
</script>

<div role="presentation" onclick={onOuterClick}>
    <MonitorToggle {testId} />
</div>
