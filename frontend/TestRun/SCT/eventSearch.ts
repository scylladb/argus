import uFuzzy from "@leeoniya/ufuzzy";
import type { SCTEvent } from "./SctEvents.svelte";

const OUT_OF_ORDER_TERMS = 3;
const RANKED_MATCHES = 1000;

const fuzzy = new uFuzzy({ intraMode: 1 });

export const rankEvents = function (events: SCTEvent[], query: string): SCTEvent[] {
    const [indexes, info, order] = fuzzy.search(events.map((event) => event.message), query, OUT_OF_ORDER_TERMS, RANKED_MATCHES);
    if (!indexes) return events;
    if (info && order) return order.map((position) => events[info.idx[position]]);
    return indexes.map((index) => events[index]);
};
