<script module lang="ts">
    export interface SCTEvent {
        run_id: string;
        severity: string;
        ts: string;
        event_id: string;
        duplicate_id: string;
        event_type: string;
        message: string;
        node?: string;
        received_timestamp?: string;
        nemesis_name?: string;
        duration?: number;
        target_node?: string;
        nemesis_status?: string;
        known_issue?: string;
        summary?: string | null;
    }

    export const SCTEventSeverity = {
        CRITICAL: "CRITICAL",
        ERROR: "ERROR",
        WARNING: "WARNING",
        NORMAL: "NORMAL",
        DEBUG: "DEBUG",
    }
    type SeverityValueType = typeof SCTEventSeverity[keyof typeof SCTEventSeverity];

    const TimelineEventType = {
        Nemesis: "nemesis",
        Event: "event",
    } as const;
    type TimelineEventType = typeof TimelineEventType[keyof typeof TimelineEventType];

    interface SCTEventApiResponse {
        status: string
        response: SCTEvent[]
    }

    export interface Options {
        subtype?: string
    }

    export class TimelineEvent {
        type: TimelineEventType
        event: NemesisInfo | SCTEvent
        ts: number
        tsEnd: number | null
        severity: string
        opts: Options | null
        id: string
        innerEvents: TimelineEvent[]

        constructor(type: TimelineEventType, event: SCTEvent | NemesisInfo, ts: number, severity: SeverityValueType, innerEvents: TimelineEvent[] | null = null, tsEnd: number | null = null, opts: Options | null = null) {
            this.type = type;
            this.event = event;
            this.ts = ts;
            this.severity = severity;
            this.opts = opts;
            this.tsEnd = tsEnd;
            this.innerEvents = innerEvents || [];
            this.id = type === TimelineEventType.Event
                ? `event-${(event as SCTEvent).event_id}`
                : `nemesis-${(event as NemesisInfo).name}-${(event as NemesisInfo).target_node?.name}-${this.ts}`;
        }
    }

    export type EventSeverityFilter = Record<SeverityValueType, boolean>;
    type EventStore = Record<SeverityValueType, SCTEvent[]>;

</script>

<script lang="ts">
    import { onMount, onDestroy } from "svelte";

    import { sendMessage } from "../../Stores/AlertStore";
    import type { APIError, SCTTestRun } from "../TestRun.svelte";
    import type { NemesisInfo } from "../Nemesis/types";
    import SctEvent from "./SctEvent.svelte";
    import { faCheck, faTimes } from "@fortawesome/free-solid-svg-icons";
    import Fa from "svelte-fa";
    import queryString from "query-string";
    import SctNemesis from "./SctNemesis.svelte";
    import { NemesisStatusBg, NemesisStatuses, TestStatus } from "../../Common/TestStatus";
    import type { GithubSubtype, JiraSubtype } from "../../Github/Issues.svelte";
    import { rankEvents } from "./eventSearch";

    interface Props {
        testRun: SCTTestRun,
        nemeses: NemesisInfo[]
        issueAttach: (url: string) => void;
    }

    let { testRun, nemeses, issueAttach }: Props = $props();
    let events: EventStore = $state({});
    let eventDisplayMode: "classic" | "nemesis" = $state("classic");
    let refreshTimer: ReturnType<typeof setInterval> | undefined = $state();
    let eventCounters: Record<SeverityValueType, number> = $state(Object.fromEntries(Object.keys(SCTEventSeverity).map(s => [s, 0])));
    let severityFilter: EventSeverityFilter = $state({
        CRITICAL: true,
        ERROR: true,
        WARNING: false,
        NORMAL: false,
        DEBUG: false,
    });

    let container: Element | null = $state(null);
    let nemesisFilter = $state({
        "started": false,
        "running": true,
        "failed": true,
        "skipped": false,
        "succeeded": false,
    });

    let duplicateIdShowTable: { [key: string]: boolean } = $state({

    });

    let eventMap: {[key: string]: SctEvent} = {};
    let showSummaries = $state(true);

    let eventFilterString = $state("");
    let nemesisFilterString = $state("");
    let issues: (GithubSubtype | JiraSubtype)[] = $state([]);


    const countEventsBySeverity = async function (severity: SeverityValueType): Promise<SCTEvent[]> {
        try {
            const response = await fetch(`/api/v1/client/sct/${testRun.id}/events/${severity}/count`);
            const json: SCTEventApiResponse = await response.json();
            if (json.status !== "ok") {
                throw json;
            }
            return json.response;
        } catch (error) {
            if ((error as APIError)?.status === "error") {
                sendMessage(
                    "error",
                    `API Error when fetching events.\nMessage: ${(error as APIError).response.arguments[0]}`,
                    "SCTEvents::fetchEvents"
                );
            } else {
                sendMessage(
                    "error",
                    "A backend error occurred during events fetch",
                    "SCTEvents::fetchEvents"
                );
                console.log(error);
            }
        }
        return [];
    }

    const fetchIssuesForEvents = async function () {
        try {

            let params = queryString.stringify({
                filterKey: "run_id",
                id: testRun.id,
                aggregateByIssue: Number(false),
            });
            const res = await fetch("/api/v1/issues/get?" + params);
            const json = await res.json();
            if (json.status === "ok") {
                issues = json.response;
            } else {
                throw json;
            }
        } catch (error) {
            sendMessage("error", "Error fetching issues for events. Check console for details.", "SctEvents::fetchIssuesForEvents");
            console.log(error);
        }
    };

    const refreshIssues = async function() {
        await fetchIssuesForEvents();
    };

    const focusDuplicate = function(event: SCTEvent) {
        let originalEvents = Object.entries(eventMap).filter(([key, _]) => key.includes(event.duplicate_id));
        if (originalEvents.length > 0) {
            originalEvents.forEach(([_, value]) => {
                if (value) {
                    value.highlight();
                }
            });
            let domNodes = container?.querySelectorAll(`div.sct-event-${event.duplicate_id}`);
            if (domNodes && domNodes.length > 0) {
                domNodes[0].scrollIntoView({
                    behavior: "smooth",
                    block: "center",
                });
            }
        }
    }

    const fetchEventsBySeverity = async function (severity: SeverityValueType, before: number | null = null, limit: number | null = null): Promise<SCTEvent[]> {
        try {
            const qs = queryString.stringify({
                limit: limit ? limit : eventCounters[severity],
                before: before,
            })
            const response = await fetch(`/api/v1/client/sct/${testRun.id}/events/${severity}/get?${qs}`);
            const json: SCTEventApiResponse = await response.json();
            if (json.status !== "ok") {
                throw json;
            }
            return json.response;
        } catch (error) {
            if ((error as APIError)?.status === "error") {
                sendMessage(
                    "error",
                    `API Error when fetching events.\nMessage: ${(error as APIError).response.arguments[0]}`,
                    "SCTEvents::fetchEvents"
                );
            } else {
                sendMessage(
                    "error",
                    "A backend error occurred during events fetch",
                    "SCTEvents::fetchEvents"
                );
                console.log(error);
            }
        }
        return [];
    }

    const updateCounters = function() {
        Object.keys(SCTEventSeverity).forEach(severity => eventCounters[severity] = events[severity].length)
    }

    const fetchEvents = async function (cursor = false, limit: number | null = null, fromCounters = false) {
        const entries = Object.entries(severityFilter);

        return (await Promise.all(entries.map(async ([severity, enabled]) => {
            const old = events[severity] || [];
            const localLimit = fromCounters ? Math.max(eventCounters[severity], 10000) : limit;
            const before = cursor && old.length > 0 ? Date.parse(old[0].ts) / 1000 : null;
            let val: [string, SCTEvent[]] = enabled ? [severity, await fetchEventsBySeverity(severity, before, localLimit)] : [severity, []];
            return val;
        }))).reduce((acc, [severity, events]) => {
            acc[severity] = events;
            return acc;
        }, {} as EventStore);
    }

    const handleSeverityClick = async function(severity: SeverityValueType) {
        severityFilter[severity] = !severityFilter[severity];
        events = await fetchEvents(false, null, true);
    }


    const handleNemesisFilterClick = async function(filter: string) {
        nemesisFilter[filter as keyof typeof nemesisFilter] = !nemesisFilter[filter as keyof typeof nemesisFilter];
    }


    const createTimeline = function(nemeses: NemesisInfo[], events: EventStore, timelineMode: "nemesis" | "classic") {
        let sctEvents = Object
            .entries(events)
            .flatMap(([severity, events]) => events.map((event) => {return {severity, event}}))
            .map(({severity, event}) => new TimelineEvent(TimelineEventType.Event, event, Date.parse(event.ts), severity));

        if (timelineMode === "classic") return [...sctEvents].sort((l, r) => l.ts - r.ts);

        let consumedEvents: TimelineEvent[] = [];

        let nemesisEvents = nemeses
            .map((nem, idx, src) => {
                let nextTs = src[idx + 1]?.end_time || Date.parse(testRun.end_time) || nem.start_time;
                const evt = new TimelineEvent(TimelineEventType.Nemesis, nem, nem.start_time * 1000, "nemesis", null, (nextTs || 0) * 1000, {subtype: "start"});
                let nemesisEvents = sctEvents.filter((event) => evt.ts <= event.ts && event.ts < (evt.tsEnd || evt.ts));
                evt.innerEvents = nemesisEvents;
                consumedEvents = [...consumedEvents, ...nemesisEvents];
                return evt;
            });
        let usedEventIds = consumedEvents.map(v => v.id);
        let remainder = sctEvents.filter((event) => !usedEventIds.includes(event.id));
        let timeline = [...nemesisEvents, ...remainder].sort((l, r) => l.ts - r.ts);
        return timeline;
    }

    const rankTimeline = function(events: EventStore, query: string) {
        const byTime = Object.values(events).flat().sort((l, r) => Date.parse(l.ts) - Date.parse(r.ts));
        return rankEvents(byTime, query)
            ?.map((event) => new TimelineEvent(TimelineEventType.Event, event, Date.parse(event.ts), event.severity)) ?? null;
    }

    let rankedTimeline = $derived(eventFilterString.trim() ? rankTimeline(events, eventFilterString.trim()) : null);
    let timeline: TimelineEvent[] = $derived(rankedTimeline ?? createTimeline(nemeses, events, eventDisplayMode));

    const fetchPreferences = async function () {
        try {
            const res = await fetch("/api/v1/user/preferences");
            const json = await res.json();
            if (json.status !== "ok") {
                throw json;
            }
            showSummaries = json.response.event_summaries !== false;
        } catch (error) {
            console.log("Failed to fetch user preferences", error);
        }
    };

    onMount(async () => {
        fetchPreferences();
        events = await fetchEvents(false, 10000);
        await fetchIssuesForEvents();
        updateCounters();
        refreshTimer = setInterval(async () => {
            if ([TestStatus.ABORTED, TestStatus.PASSED, TestStatus.FAILED, TestStatus.TEST_ERROR].includes(testRun.status)) {
                clearInterval(refreshTimer);
                refreshTimer = undefined;
                return;
            }
            events = await fetchEvents(false, null, true);
        }, 60 * 1000);
    });

    onDestroy(() => {
        if (refreshTimer) clearInterval(refreshTimer);
    })
</script>


<div class="p-2">
    <div>
        <div class="d-flex align-items-center mb-2">
            <div class="flex-fill">
                <select class="form-select" bind:value={eventDisplayMode}>
                    <option value="nemesis">Nemesis Timeline</option>
                    <option value="classic">Timeline</option>
                </select>
            </div>
        </div>
    </div>
    <div>
        <div class="d-flex align-items-center mb-2">
            <div class="flex-fill">
                <input class="form-control" type="text" placeholder="Filter events..." bind:value={eventFilterString} />
                {#if rankedTimeline}
                    <div class="form-text">{timeline.length} {timeline.length === 1 ? "match" : "matches"} · sorted by relevance</div>
                {/if}
            </div>
            {#if eventDisplayMode === "nemesis"}
                <div class="ms-2 flex-fill">
                    <input class="form-control" type="text" placeholder="Filter nemeses..." bind:value={nemesisFilterString} />
                </div>
            {/if}
        </div>
    </div>
    <div class="d-flex mb-2 justify-content-end align-items-center">
        {#each Object.values(SCTEventSeverity) as severity}
            <button class="btn me-2 severity-{severity.toLowerCase()}" onclick={() => handleSeverityClick(severity)}>
                <Fa icon={severityFilter[severity] ? faCheck : faTimes}/> {severity} <span>{eventCounters[severity]}</span> / <span>{#await countEventsBySeverity(severity)}
                    <span class="spinner-grow spinner-grow-sm"></span>
                {:then value}
                    {value}
                {/await}</span>
            </button>
        {/each}
    </div>
    {#if eventDisplayMode === "nemesis"}
        <div class="d-flex mb-2 justify-content-end align-items-ccenter">
            {#each Object.values(NemesisStatuses) as nemesisStatus}
                <button class="btn me-2 text-light {NemesisStatusBg[nemesisStatus]}" onclick={() => handleNemesisFilterClick(nemesisStatus)}>
                    <Fa icon={nemesisFilter[nemesisStatus as keyof typeof nemesisFilter] ? faCheck : faTimes}/> {nemesisStatus.toLocaleUpperCase()}
                </button>
            {/each}
        </div>
    {/if}
    <div bind:this={container} class="p-2 bg-light-one rounded" style="max-height: 1024px; overflow-y: scroll">
        {#each timeline as event (event.id)}
            {#if event.type == TimelineEventType.Event}
                {#if severityFilter[event.severity]}
                    <div class="mb-2">
                        <SctEvent {focusDuplicate} bind:this={eventMap[event.event.event_id]} bind:duplicateIdShowTable {refreshIssues} issues={issues.filter((i) => i.event_id == (event.event as SCTEvent).event_id)} event={(event.event as SCTEvent)} run={testRun} filterState={severityFilter} options={event.opts || {}} issueAttach={issueAttach} {showSummaries} />
                    </div>
                {/if}
            {:else if event.type == TimelineEventType.Nemesis}
                {#if event.innerEvents.filter((e) => [SCTEventSeverity.CRITICAL, SCTEventSeverity.ERROR].includes((e.event as SCTEvent).severity) && (!(e.event as SCTEvent).duplicate_id || duplicateIdShowTable[(e.event as SCTEvent).duplicate_id])).length > 0 || nemesisFilter[event.event.status]}
                    <div class="mb-2">
                        <SctNemesis {refreshIssues} bind:issues {focusDuplicate} {eventMap} bind:duplicateIdShowTable event={(event.event as NemesisInfo)}  run={testRun} filterState={severityFilter} innerEvents={event.innerEvents} options={event.opts || {}} bind:filterString={nemesisFilterString}  issueAttach={issueAttach} {showSummaries}/>
                    </div>
                {/if}
            {/if}
        {/each}
    </div>
</div>

<style>
    .severity-warning {
        background-color: #ffd416;
        color: black;
    }
    .severity-normal {
        background-color: #2d98c2;
        color: white;
    }
    .severity-debug {
        background-color: #7e6262;
        color: white;
    }
    .severity-info {
        background-color: #777777;
        color: white;
    }
    .severity-error {
        background-color: #ff0000;
        color: white;
    }
    .severity-critical {
        background-color: #692121;
        color: white;
    }
</style>
