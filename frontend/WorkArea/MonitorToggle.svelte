<script lang="ts">
    import { onMount } from "svelte";
    import Fa from "svelte-fa";
    import { faBell, faBellSlash } from "@fortawesome/free-solid-svg-icons";
    import { fetchJson } from "../Common/ApiUtils";
    import { postJson } from "../Chat/chatApi";
    import { sendMessage } from "../Stores/AlertStore";

    interface MonitorState {
        monitored: boolean;
        through_group: boolean;
        excluded: boolean;
        group: { id: string; name: string; pretty_name: string | null };
    }

    let { testId }: { testId: string } = $props();
    let current = $state<MonitorState | null>(null);
    let working = $state(false);
    const url = $derived(`/api/v1/jobs/monitor/${testId}`);

    const label = $derived.by(() => {
        if (!current) return "Autoinvestigation";
        const group = current.group.pretty_name || current.group.name;
        if (current.excluded) return `Excluded from its monitored group ${group}. Click to include this test.`;
        if (current.monitored && current.through_group) {
            return `Zeus investigates the failures of this test through its group ${group}. Click to exclude this test.`;
        }
        if (current.monitored) return "Zeus investigates the failures of this test. Click to stop.";
        return "Zeus does not investigate the failures of this test. Click to start.";
    });

    const fail = (error: unknown) =>
        sendMessage("error", error instanceof Error ? error.message : String(error), "MonitorToggle");

    const toggle = async (event: MouseEvent) => {
        event.stopPropagation();
        if (!current || working) return;
        working = true;
        try {
            current = await postJson<MonitorState>(url, { monitored: !current.monitored });
        } catch (error) {
            fail(error);
        } finally {
            working = false;
        }
    };

    onMount(async () => {
        try {
            current = await fetchJson<MonitorState>(url);
        } catch (error) {
            fail(error);
        }
    });
</script>

<button
    class="btn"
    class:text-primary={current?.monitored}
    title={label}
    aria-label={label}
    aria-pressed={current?.monitored ?? false}
    disabled={!current || working}
    onclick={toggle}
>
    <Fa icon={current?.monitored ? faBell : faBellSlash} />
</button>
