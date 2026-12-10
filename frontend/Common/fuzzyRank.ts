import uFuzzy from "@leeoniya/ufuzzy";

const PERMUTED_TERMS = 3;

const fuzzy = new uFuzzy({ intraMode: 1 });

const rankInOrder = function <T>(items: T[], texts: string[], query: string): T[] {
    const [indexes, info, order] = fuzzy.search(texts, query, 0, Infinity);
    if (info && order) return order.map((position) => items[info.idx[position]]);
    return (indexes ?? []).map((index) => items[index]);
};

export const hasSearchTerms = function (query: string): boolean {
    return fuzzy.split(query).length > 0;
};

export const fuzzyRank = function <T>(items: T[], textOf: (item: T) => string, query: string): T[] | null {
    if (!hasSearchTerms(query)) return null;
    const texts = items.map(textOf);
    const [indexes, info, order] = fuzzy.search(texts, query, PERMUTED_TERMS, Infinity);
    if (info && order) return order.map((position) => items[info.idx[position]]);
    const matches = (indexes ?? []).map((index) => items[index]);
    const inOrder = rankInOrder(matches, matches.map(textOf), query);
    const ranked = new Set(inOrder);
    return [...inOrder, ...matches.filter((item) => !ranked.has(item))];
};
