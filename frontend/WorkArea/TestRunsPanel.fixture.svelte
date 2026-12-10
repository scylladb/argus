<script lang="ts">
    import { createEventDispatcher } from "svelte";

    let { testId }: { testId: string } = $props();
    const dispatch = createEventDispatcher();
</script>

<button data-test-id={testId} onclick={() => dispatch("testMerged", { testId, targetTestId: "target-job" })}>
    {testId}
</button>
