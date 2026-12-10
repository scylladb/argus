<script lang="ts">
    import { untrack } from "svelte";
    import Fa from "svelte-fa";
    import { faPlus, faTrash } from "@fortawesome/free-solid-svg-icons";
    import queryString from "query-string";
    import * as urlSlug from "url-slug";
    import Select from "svelte-select";
    import { sendMessage } from "../Stores/AlertStore";
    import ViewWidget from "./ViewWidget.svelte";
    import ViewSelectItem from "./ViewSelectItem.svelte";
    import { ADD_ALL_ID, Widget, WIDGET_TYPES } from "../Common/ViewTypes";
    import { titleCase } from "../Common/TextUtils";
    import type { APIError } from "../TestRun/TestRun.svelte";
    import type { ResolvedView, ViewItem } from "../Views/viewEditing";

    interface Props {
        view?: ResolvedView;
        onSaved: (view: { id: string }) => void;
        onCancel?: () => void;
    }

    interface ViewForm {
        name: string;
        displayName: string;
        description: string | null;
        plan_id: string | null;
        items: ViewItem[];
    }

    interface SearchHit {
        id: string;
        type: ViewItem["type"];
        name: string;
        pretty_name?: string | null;
        release?: { name: string } | null;
        group?: { name: string; pretty_name?: string | null } | null;
    }

    let { view, onSaved, onCancel }: Props = $props();

    const buildInitialState = function (source?: ResolvedView) {
        if (!source) {
            return {
                form: { name: "", displayName: "", description: "", plan_id: "", items: [] } as ViewForm,
                widgets: [] as Widget[],
                dropped: 0,
            };
        }
        const allWidgets: Widget[] = JSON.parse(source.widget_settings);
        const widgets = allWidgets.filter((w) => WIDGET_TYPES[w.type as keyof typeof WIDGET_TYPES]);
        widgets.forEach((w, idx) => (w.position = idx + 1));
        return {
            form: {
                name: source.name,
                displayName: source.display_name,
                description: source.description,
                plan_id: source.plan_id,
                items: [...source.items],
            } as ViewForm,
            widgets,
            dropped: allWidgets.length - widgets.length,
        };
    };

    const editedView = untrack(() => view);
    const initialState = buildInitialState(editedView);
    const droppedWidgets = initialState.dropped;
    let form = $state(initialState.form);
    let widgets = $state(initialState.widgets);
    let selectedItems: string[] = $state([]);
    let lockForm = $state(false);
    let draggedWidget: Widget | null = $state(null);
    let testSearcherValue = $state();
    let lastHits: SearchHit[] = [];

    const reportError = function (error: unknown, action: string, source: string) {
        if ((error as APIError)?.status === "error") {
            sendMessage(
                "error",
                `API Error when ${action} a view.\nMessage: ${(error as APIError).response.arguments[0]}`,
                source
            );
        } else {
            sendMessage("error", `A backend error occurred during view ${action === "creating" ? "creation" : "update"}`, source);
            console.log(error);
        }
    };

    const postJson = async function (url: string, params: unknown) {
        const response = await fetch(url, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify(params),
        });
        const json = await response.json();
        if (json.status != "ok") {
            throw json;
        }
        return json.response;
    };

    const validateViewParams = function (params: Record<string, unknown>) {
        const REQUIRED_PARAMS = ["name", "tests", "settings"];
        Object.entries(params).forEach(([name, value]) => {
            if (REQUIRED_PARAMS.includes(name) && !value) {
                const message = `${titleCase(name)} cannot be empty!`;
                sendMessage("error", message, "ViewEditor::validate");
                throw new Error(message, { cause: "validation" });
            }
        });
    };

    const createView = async function () {
        try {
            lockForm = true;
            const params = {
                name: form.name,
                description: form.description,
                displayName: form.displayName,
                items: form.items.map((item) => `${item.type}:${item.id}`),
                settings: JSON.stringify(widgets),
            };
            validateViewParams(params);
            const created = await postJson("/api/v1/views/create", params);
            resetForm();
            onSaved(created);
        } catch (error) {
            if ((error as Error)?.cause == "validation") return;
            reportError(error, "creating", "ViewEditor::create");
        } finally {
            lockForm = false;
        }
    };

    const updateView = async function (viewId: string) {
        try {
            lockForm = true;
            await postJson("/api/v1/views/update", {
                viewId,
                updateData: {
                    name: form.name,
                    description: form.description,
                    display_name: form.displayName,
                    plan_id: form.plan_id || null,
                    items: form.items.map((item) => `${item.type}:${item.id}`),
                    widget_settings: JSON.stringify(widgets),
                },
            });
            onSaved({ id: viewId });
        } catch (error) {
            reportError(error, "updating", "ViewEditor::update");
        } finally {
            lockForm = false;
        }
    };

    const saveView = function () {
        return editedView ? updateView(editedView.id) : createView();
    };

    const testLookup = async function (query: string) {
        try {
            const qs = queryString.stringify({ query });
            const response = await fetch("/api/v1/views/search?" + qs);
            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }
            lastHits = json.response.hits;
            return json.response.hits.slice(0, 100);
        } catch (error) {
            console.log(error);
        }
    };

    const hitToItem = function (item: SearchHit): ViewItem {
        return {
            name: item.pretty_name || item.name,
            release: item.release?.name,
            group: item.group?.pretty_name || item.group?.name,
            type: item.type,
            id: item.id,
        };
    };

    const handleItemSelect = function (item: SearchHit) {
        if (item.id == ADD_ALL_ID) {
            form.items = [...form.items, ...lastHits.filter((i) => i.id != ADD_ALL_ID).map(hitToItem)];
        } else {
            form.items = [...form.items, hitToItem(item)];
        }
        testSearcherValue = undefined;
    };

    const removeSelectedItem = function (id: string, key: string) {
        form.items = form.items.filter((v) => v.id != id);
        selectedItems = selectedItems.filter((v) => v != key);
    };

    const createNewWidget = function () {
        widgets = [...widgets, new Widget(widgets.length + 1)];
    };

    const reflowWidgetPositions = function () {
        widgets.forEach((v, idx) => {
            v.position = idx + 1;
        });
    };

    const handleWidgetDrag = function (widgetSettings: Widget) {
        draggedWidget = widgetSettings;
    };

    const handleWidgetDragOver = function (widgetSettings: Widget) {
        const draggedIndex = widgets.findIndex((w) => w.position == draggedWidget?.position);
        const draggedOverIndex = widgets.findIndex((w) => w.position == widgetSettings.position);
        if (draggedIndex == draggedOverIndex) return;
        const oldWidget = widgets[draggedIndex];
        widgets[draggedIndex] = widgets[draggedOverIndex];
        widgets[draggedOverIndex] = oldWidget;
    };

    const handleWidgetDragEnd = function () {
        draggedWidget = null;
        reflowWidgetPositions();
    };

    const removeWidget = function (e: CustomEvent<Widget>) {
        widgets = widgets.filter((v) => v.position != e.detail.position);
        reflowWidgetPositions();
    };

    const resetForm = function () {
        const state = buildInitialState(editedView);
        form = state.form;
        widgets = state.widgets;
        selectedItems = [];
    };
</script>

<div class="position-relative">
    <div class:d-none={!lockForm} class="position-absolute w-100 h-100" style="background-color: rgba(0,0,0,0.6); z-index: 9999"></div>
    <div class="rounded m-2 shadow-sm bg-white">
        <div class="d-flex flex-column flex-fill p-2">
            {#if droppedWidgets > 0}
                <div class="alert alert-warning" role="alert">
                    This view has {droppedWidgets} {droppedWidgets == 1 ? "widget" : "widgets"} the editor does not support.
                    Updating the view removes {droppedWidgets == 1 ? "it" : "them"}.
                </div>
            {/if}
            <input class="form-control mb-2" type="text" placeholder="Name (internal)" disabled bind:value={form.name}>
            <input class="form-control mb-2" type="text" placeholder="Display name" onchange={() => form.name = urlSlug.convert(form.displayName)} bind:value={form.displayName}>
            <textarea class="form-control mb-2" placeholder="Description (optional)" bind:value={form.description}></textarea>
            <input class="form-control mb-2" type="text" placeholder="Plan ID (internal)" bind:value={form.plan_id}>
            <div class="mb-2">
                <Select
                    --item-height="auto"
                    --item-line-height="auto"
                    id="viewSelectComponent"
                    inputAttributes={{ class: "form-control" }}
                    bind:value={testSearcherValue}
                    placeholder="Search for tests..."
                    label="name"
                    itemId="id"
                    loadOptions={testLookup}
                    onselect={handleItemSelect}
                >
                    {#snippet empty()}
                        <div>
                            <div class="p-2 text-muted text-center">
                                Type to search. Can be: Test name, Release name, Group name.
                            </div>
                        </div>
                    {/snippet}
                    {#snippet item({ item })}
                        <div>
                            <ViewSelectItem {item} />
                        </div>
                    {/snippet}
                </Select>
            </div>
            <select class="form-select mb-2" size=10 multiple bind:value={selectedItems}>
                {#each form.items as item}
                    <option value="{item.type}:{item.id}" ondblclick={() => removeSelectedItem(item.id, `${item.type}:${item.id}`)}>
                        [{titleCase(item.type).at(0)}] {item.pretty_name || item.display_name || item.name}
                        {#if item.release}
                                - {item.release}
                        {/if}
                        {#if item.group}
                                - {item.group}
                        {/if}
                    </option>
                {:else}
                    <option value="!!">No tests selected.</option>
                {/each}
            </select>
            <button class="btn mb-2" class:btn-danger={form.items.length} class:btn-secondary={!form.items.length} disabled={form.items.length == 0} onclick={() => (form.items = [])}><Fa icon={faTrash}/> Remove all</button>
            <div class="p-2">
                <div>Widget builder</div>
                <div class="rounded bg-light-one p-2" style="min-height: 256px; max-height: 512px; overflow-y: scroll">
                    <div class="text-end mb-3">
                        <button
                            title="Add widget"
                            aria-label="Add widget"
                            class="btn btn-success"
                            onclick={() => createNewWidget()}
                        >
                            <Fa icon={faPlus} />
                        </button>
                    </div>
                    {#each widgets as widget, idx (widget.position)}
                        <ViewWidget
                            bind:widgetSettings={widgets[idx]}
                            items={form.items}
                            on:removeWidget={removeWidget}
                            drag={(widgetSettings: Widget) => handleWidgetDrag(widgetSettings)}
                            dragover={(widgetSettings: Widget) => handleWidgetDragOver(widgetSettings)}
                            dragend={() => handleWidgetDragEnd()}
                        />
                    {/each}
                </div>
            </div>
            <button class="btn mb-2" class:btn-success={!editedView} class:btn-warning={editedView} onclick={saveView}>{editedView ? "Update" : "Create"} view</button>
            {#if onCancel}
                <button class="btn btn-secondary" onclick={onCancel}>Cancel</button>
            {:else}
                <button class="btn btn-secondary" onclick={resetForm}>Reset</button>
            {/if}
        </div>
    </div>
</div>
