import { describe, it, expect } from "vitest";
import { rankEvents } from "./eventSearch";
import type { SCTEvent } from "./SctEvents.svelte";

function makeEvent(eventId: string, message: string): SCTEvent {
    return {
        run_id: "run-1",
        severity: "ERROR",
        ts: "2026-11-19T12:00:00Z",
        event_id: eventId,
        duplicate_id: "",
        event_type: "DatabaseLogEvent",
        message,
    };
}

const STALL = makeEvent("stall", "Reactor stalled for 512 ms on shard 3");
const SEMAPHORE = makeEvent("semaphore", "reader concurrency semaphore timed out on node-2");
const COREDUMP = makeEvent("coredump", "Coredump found: std::bad_alloc in compaction manager");
const STALL_MENTION = makeEvent("mention", "compaction on node-1 was slow, possibly reactor related; nothing stalled");

const ids = (events: SCTEvent[]) => events.map((event) => event.event_id);

describe("rankEvents", () => {
    it("keeps only the events that match the query", () => {
        expect(ids(rankEvents([STALL, SEMAPHORE, COREDUMP], "semaphore"))).toEqual(["semaphore"]);
    });

    it("lists the closest match first", () => {
        expect(ids(rankEvents([STALL_MENTION, STALL], "reactor stalled"))[0]).toBe("stall");
    });

    it("tolerates a typo", () => {
        expect(ids(rankEvents([STALL, SEMAPHORE, COREDUMP], "semaphroe"))).toEqual(["semaphore"]);
    });

    it("matches the words in another order", () => {
        expect(ids(rankEvents([STALL, SEMAPHORE, COREDUMP], "bad_alloc coredump"))).toEqual(["coredump"]);
    });

    it("finds nothing for a query that matches no event", () => {
        expect(rankEvents([STALL, SEMAPHORE], "gossip")).toEqual([]);
    });
});
