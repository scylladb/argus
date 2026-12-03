export const selection: { text: string; range: Range | null } = $state({ text: "", range: null });

let tracking = false;

const readSelection = function () {
    const current = document.getSelection();
    if (!current || current.isCollapsed || current.rangeCount === 0) {
        selection.text = "";
        selection.range = null;
        return;
    }
    selection.text = current.toString();
    selection.range = current.getRangeAt(0);
};

export const trackSelection = function () {
    if (tracking) return;
    tracking = true;
    document.addEventListener("selectionchange", readSelection);
};
