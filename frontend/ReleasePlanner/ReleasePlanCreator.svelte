<script lang="ts">
    import Select from "svelte-select";
    import User from "../Profile/User.svelte";
    import { createEventDispatcher, onMount } from "svelte";
    import ViewSelectItem from "../AdminPanel/ViewSelectItem.svelte";
    import { titleCase } from "../Common/TextUtils";
    import queryString from "query-string";
    import { ADD_ALL_ID } from "../Common/ViewTypes";
    import Fa from "svelte-fa";
    import { faExclamationCircle, faExpand, faTrash, faThLarge } from "@fortawesome/free-solid-svg-icons";
    import { sendMessage } from "../Stores/AlertStore";
    import ModalWindow from "../Common/ModalWindow.svelte";
    import ReleasePlannerGridView from "./ReleasePlannerGridView.svelte";
    import { filterUser } from "../Common/SelectUtils";
    import ViewSelect from "../Views/ViewSelect.svelte";
    import TestMetadata from "../Common/TestMetadata.svelte";
    import PlanLabelEditor from "./PlanLabelEditor.svelte";
    import PlanLabelFilter from "./PlanLabelFilter.svelte";
    import {
        addLabel,
        dropEntity,
        labelCounts,
        matchesLabels,
        mergeLabels,
        optionsDiff,
        parseOptions,
        removeLabel,
        type PlanOptions,
    } from "./planLabels";


    let gridViewOpen = $state(false);
    let users = $state([]);
    let testSearcherValue = $state();
    let lastHits = [];
    let participants = $state([]);
    let items = $state([]);
    let views = $state([]);
    let originalSnapshot = $state(null);
    let options: PlanOptions = $state({});
    let originalOptions: PlanOptions = {};
    let labelFilter: string[] = $state([]);
    let counts = $derived(labelCounts(options));
    let activeFilter = $derived(counts.map(count => count.label)
        .filter(label => labelFilter.some(selected => selected.toLowerCase() === label.toLowerCase())));
    let shownItems = $derived(items.filter(item => matchesLabels(options[item.id]?.labels ?? [], activeFilter)));
    const dispatch = createEventDispatcher();

    const TYPE_MARKER = {
        "release": "bg-primary",
        "group": "bg-success",
        "test": "bg-dark",
    };

    const NEW_PLAN_TEMPLATE = {
        name: "",
        description: "",
        owner:  undefined,
        participants: [],
        target_version: "",
        release_id: release.id,
        tests: [],
        groups: [],
        assignments: {},
    };

    let PLAN_VALIDATION_RULES = $state({
        name: {
            validated: true,
            soft: false,
            message: "Name must not be empty",
            validate: (plan) => plan.name != "",
        },
        description: {
            validated: true,
            soft: true,
            message: "Description is empty",
            validate: (plan) => plan.description != "",
        },
        owner: {
            validated: true,
            soft: false,
            message: "Plan must have an owner",
            validate: (plan) => !!plan.owner,
        },
        participants: {
            validated: true,
            message: "",
            soft: false,
            validate: function (plan) {
                let assignedParticipants = Object.values(plan.assignments);
                let missing = [];
                for (const user of plan.participants) {
                    if (!assignedParticipants.find(v => v == user))  {
                        const username = users.find(v => v.id == user)?.username || user;
                        missing.push(`@${username}`);
                    }
                }
                if (missing.length > 0) {
                    this.message = `User(s) ${missing.join(", ")} participating but not assigned.`;
                    return false;
                }
                return true;
            }
        },
        target_version: {
            validated: true,
            soft: true,
            message: "The version has not been specified. Plan will apply for any matched test if a version plan is not found.",
            validate: (plan) => plan.target_version != "",
        },
        tests: {
            validated: true,
            soft: false,
            message: "No tests or groups have been selected",
            validate: (plan) => plan.tests.length > 0 || plan.groups.length > 0,
        },
        groups: {
            validated: true,
            soft: false,
            message: "No tests or groups have been selected",
            validate: (plan) => plan.tests.length > 0 || plan.groups.length > 0,
        }
    });


    const createPlan = async function () {
        try {
            let planPayload = {
                name: plan.name,
                description: plan.description,
                owner: plan.owner,
                participants: plan.participants,
                target_version: plan.target_version,
                release_id: plan.release_id,
                view_id: plan.view_id,
                tests: plan.tests,
                groups: plan.groups,
                assignments: plan.assignments,
                options: $state.snapshot(options),
                created_from: plan.id,
            };

            const response = await fetch("/api/v1/planning/plan/create", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                },
                body: JSON.stringify(planPayload),
            });

            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }

            dispatch("planCreated");
        } catch (error) {
            if (error?.status === "error") {
                sendMessage(
                    "error",
                    `API Error when creating a plan.\nMessage: ${error.response.arguments[0]}`,
                    "ReleasePlanCreator::create"
                );
            } else if (error?.cause == "validation") {
                console.log("Validation failed...");
            } else {
                sendMessage(
                    "error",
                    "A backend error occurred during plan creation",
                    "ReleasePlanCreator::create"
                );
                console.log(error);
            }
        } finally {
            // empty
        }
    };

    const computeDiff = function(currentPlan, currentItems, currentParticipants) {
        const snapshot = originalSnapshot;
        const diff: Record<string, any> = { id: currentPlan.id };

        // Scalar fields - only include if changed
        if (currentPlan.name !== snapshot.name) diff.name = currentPlan.name;
        if (currentPlan.description !== snapshot.description) diff.description = currentPlan.description;
        if (currentPlan.owner !== snapshot.owner) diff.owner = currentPlan.owner;
        if (currentPlan.target_version !== snapshot.target_version) diff.target_version = currentPlan.target_version;
        if (currentPlan.view_id !== snapshot.view_id) diff.view_id = currentPlan.view_id;

        // List diffs: tests
        const currentTests = new Set(currentItems.filter(v => v.type == "test").map(v => v.id));
        const originalTests = new Set(snapshot.tests);
        diff.tests_add = [...currentTests].filter(id => !originalTests.has(id));
        diff.tests_remove = [...originalTests].filter(id => !currentTests.has(id));

        // List diffs: groups
        const currentGroups = new Set(currentItems.filter(v => v.type == "group").map(v => v.id));
        const originalGroups = new Set(snapshot.groups);
        diff.groups_add = [...currentGroups].filter(id => !originalGroups.has(id));
        diff.groups_remove = [...originalGroups].filter(id => !currentGroups.has(id));

        // List diffs: participants
        const currentParticipantIds = new Set(currentParticipants ? currentParticipants.map(v => v.id) : []);
        const originalParticipantIds = new Set(snapshot.participants);
        diff.participants_add = [...currentParticipantIds].filter(id => !originalParticipantIds.has(id));
        diff.participants_remove = [...originalParticipantIds].filter(id => !currentParticipantIds.has(id));

        // Dict diff: assignee_mapping
        const currentAssignments = currentPlan.assignments || {};
        const originalAssignments = snapshot.assignments || {};
        diff.assignee_mapping_set = {};
        diff.assignee_mapping_remove = [];

        // Find removed keys
        for (const key of Object.keys(originalAssignments)) {
            if (!(key in currentAssignments)) {
                diff.assignee_mapping_remove.push(key);
            }
        }
        // Find added/changed keys
        for (const [key, value] of Object.entries(currentAssignments)) {
            if (originalAssignments[key] !== value) {
                diff.assignee_mapping_set[key] = value;
            }
        }

        Object.assign(diff, optionsDiff(originalOptions, $state.snapshot(options)));

        return diff;
    };

    const updatePlan = async function () {
        try {
            const diff = computeDiff(plan, items, participants);
            const response = await fetch("/api/v1/planning/plan/update", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                },
                body: JSON.stringify(diff),
            });

            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }

            // Update snapshot to current state after successful save
            takeSnapshot();
            dispatch("planUpdated");
        } catch (error) {
            if (error?.status === "error") {
                sendMessage(
                    "error",
                    `API Error when updating a plan.\nMessage: ${error.response.arguments[0]}`,
                    "ReleasePlanCreator::create"
                );
            } else if (error?.cause == "validation") {
                console.log("Validation failed...");
            } else {
                sendMessage(
                    "error",
                    "A backend error occurred during plan update",
                    "ReleasePlanCreator::create"
                );
                console.log(error);
            }
        }
    };

    const takeSnapshot = function() {
        originalSnapshot = {
            name: plan.name,
            description: plan.description,
            owner: plan.owner,
            target_version: plan.target_version,
            view_id: plan.view_id,
            tests: items.filter(v => v.type == "test").map(v => v.id),
            groups: items.filter(v => v.type == "group").map(v => v.id),
            participants: participants ? participants.map(v => v.id) : [],
            assignments: Object.assign({}, plan.assignments),
        };
        originalOptions = $state.snapshot(options);
    };

    const handleCreatePlan = function() {
        plan.participants = participants ? participants.map(v => v.id) : [];
        plan.tests = items.filter(v => v.type == "test").map(v => v.id);
        plan.groups = items.filter(v => v.type == "group").map(v => v.id);
        validatePlan(plan);
        if (checkValidation()) {
            createPlan();
        }
    };

    const handleUpdatePlan = function() {
        plan.participants = participants ? participants.map(v => v.id) : [];
        plan.tests = items.filter(v => v.type == "test").map(v => v.id);
        plan.groups = items.filter(v => v.type == "group").map(v => v.id);
        validatePlan(plan);
        if (checkValidation()) {
            updatePlan();
        }
    };

    const checkValidation = function() {
        for (const rule of Object.values(PLAN_VALIDATION_RULES)) {
            if (!rule.validated && !rule.soft) {
                return false;
            }
        }
        return true;
    };

    const validatePlan = function(plan) {
        for (const rule of Object.values(PLAN_VALIDATION_RULES)) {
            rule.validated = rule.validate(plan);
        }
        PLAN_VALIDATION_RULES = PLAN_VALIDATION_RULES;
    };

    /**
     * @param {string} query
     */
    const testLookup = async function (query) {
        try {
            const params = {
                query: query,
                releaseId: release.id,
            };
            const qs = queryString.stringify(params);
            const response = await fetch("/api/v1/planning/search?" + qs);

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

    const getAllViews = async function () {
        try {
            const response = await fetch("/api/v1/views/all");
            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }
            views = json.response.filter(v => !v.archived || (mode == "edit" && v.id == plan.view_id));
            if (mode == "createFrom" && json.response.some(v => v.archived && v.id == plan.view_id)) {
                plan.view_id = null;
            }
            return views;

        } catch (error) {
            console.log(error);
        }
    };

    const resolvePlan = async function (plan) {
        try {
            const response = await fetch(`/api/v1/planning/plan/${plan.id}/resolve_entities`);

            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }

            return json.response;

        } catch (error) {
            console.log(error);
        }
    };

    /**
     * @param {string} query
     */
    const explodeGroup = async function (groupId) {
        try {
            const response = await fetch(`/api/v1/planning/group/${groupId}/explode`);

            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }
            items = items.filter(v => v.id != groupId);
            items = [...items, ...json.response];
            if (plan.assignments[groupId]) {
                json.response.forEach(v => plan.assignments[v.id] = plan.assignments[groupId]);
                delete plan.assignments[groupId];
            }
            const groupLabels = options[groupId]?.labels ?? [];
            if (groupLabels.length) {
                json.response.forEach(v => options = mergeLabels(options, v.id, groupLabels));
                options = dropEntity(options, groupId);
            }

        } catch (error) {
            console.log(error);
        }
    };

    const handleAllItemSelect = function() {
        items = [
            ...items,
            ...lastHits
                .filter(i => i.id != ADD_ALL_ID
                ).map(item => {
                    return {
                        name: item.pretty_name || item.name,
                        release: item.release?.name,
                        group: item.group?.pretty_name || item.group?.name,
                        type: item.type,
                        id: item.id,
                        test_metadata: item.test_metadata,
                    };
                })];
        testSearcherValue = undefined;
    };

    const handleItemSelect = function(item) {
        if (item.id == ADD_ALL_ID) return handleAllItemSelect();
        items = [...items, {
            name: item.pretty_name || item.name,
            release: item.release?.name,
            group: item.group?.pretty_name || item.group?.name,
            type: item.type,
            test_metadata: item.test_metadata,
            id: item.id,
        }];
        testSearcherValue = undefined;
    };

    const removeSelectedItem = function(id) {
        items = items.filter(v => v.id != id);
        options = dropEntity(options, id);
    };


    const handleClearAll = function() {
        items = [];
        plan.assignments = {};
        options = {};
        labelFilter = [];
    };

    const handleAddLabel = function(id: string, label: string): string | undefined {
        const result = addLabel(options, id, label);
        if (typeof result === "string") return result;
        options = result;
    };

    const toggleLabelFilter = function(label: string) {
        labelFilter = activeFilter.includes(label) ? activeFilter.filter(v => v != label) : [...activeFilter, label];
    };


    const handleGridConfirmation = function(e) {
        const selectedItems = e.detail.items;
        selectedItems.forEach((item) => {
            if (!items.find(i => i.id == item.id)) {
                items.push(item);
            }
        });
        items = items;
        gridViewOpen = false;
    };

    const getUsers = async function () {
        try {
            const response = await fetch("/api/v1/users");

            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }
            users = Object.values(json.response);
            return users;

        } catch (error) {
            console.log(error);
        }
    };


    const fetchVersions = async function() {
        let response = await fetch(`/api/v1/release/${release.id}/versions`);
        if (response.status != 200) {
            return Promise.reject("API Error");
        }
        let json = await response.json();
        if (json.status !== "ok") {
            return Promise.reject(json.exception);
        }

        return json.response;
    };

    interface Props {
        release: any;
        plans?: any;
        mode?: string;
        plan?: any;
    }

    let {
        release,
        plans = [],
        mode = "create",
        plan = $bindable(Object.assign({}, NEW_PLAN_TEMPLATE))
    }: Props = $props();

    onMount(async () => {
        await getUsers();
        await getAllViews();
        if (mode == "edit" || mode == "createFrom") {
            plan.assignments = plan.assignee_mapping;
            options = parseOptions(plan.options);
            participants = users.filter(u => plan.participants.includes(u.id));
            items = await resolvePlan(plan);
            if (mode == "edit") {
                takeSnapshot();
            }
        }
        if (mode == "createFrom" && !plan.created_from) {
            plan.created_from = plan.id;
        }
    });
</script>


{#if gridViewOpen}
    <ModalWindow widthClass="w-75" dismissible={false} on:modalClose={() => (gridViewOpen = false)}>
        {#snippet title()}
                <div >Grid View</div>
            {/snippet}
        {#snippet body()}
                <div >
                <ReleasePlannerGridView existingPlans={plans} {release} selectingFor={plan} {options} on:gridViewConfirmed={handleGridConfirmation}/>
            </div>
            {/snippet}
    </ModalWindow>
{/if}


<div>
    {#if !PLAN_VALIDATION_RULES["name"].validated}
        <div class="alert alert-{PLAN_VALIDATION_RULES["name"].soft ? "warning" : "danger" } mb-2 rounded border p-2">
            <Fa icon={faExclamationCircle} /> {PLAN_VALIDATION_RULES["name"].message}
        </div>
    {/if}
    <div class="d-flex align-items-center mb-2">
        <div class="w-25 fw-bold me-2">Name</div>
        <div class="flex-fill">
            <input class="form-control" type="text" id="ReleasePlanName" bind:value={plan.name}>
        </div>
    </div>
    {#if !PLAN_VALIDATION_RULES["description"].validated}
        <div class="alert alert-{PLAN_VALIDATION_RULES["description"].soft ? "warning" : "danger" } mb-2 rounded border p-2">
            <Fa icon={faExclamationCircle} /> {PLAN_VALIDATION_RULES["description"].message}
        </div>
    {/if}
    <div class="d-flex align-items-center mb-2">
        <div class="w-25 fw-bold me-2 align-self-start">Description</div>
        <div class="flex-fill">
            <textarea class="form-control w-100" id="ReleasePlanDescription" bind:value={plan.description} cols="0" rows="5" placeholder=""></textarea>
        </div>
    </div>
    {#if !PLAN_VALIDATION_RULES["owner"].validated}
        <div class="alert alert-{PLAN_VALIDATION_RULES["owner"].soft ? "warning" : "danger" } mb-2 rounded border p-2">
            <Fa icon={faExclamationCircle} /> {PLAN_VALIDATION_RULES["owner"].message}
        </div>
    {/if}
    <div class="d-flex align-items-center mb-2">
        <div class="w-25 fw-bold me-2">Owner</div>
        <div class="flex-fill">
            <Select
                --item-height="auto"
                --item-line-height="auto"
                value={users.find(u => u.id == plan.owner)}
                onselect={(selected) => plan.owner = selected.id}
                items={users}
                itemFilter={filterUser}
                label="username"
                itemId="id"
            >
                {#snippet item({ item })}
                    <div>
                        <User {item} />
                    </div>
                {/snippet}
            </Select>
        </div>
    </div>
    {#if !PLAN_VALIDATION_RULES["target_version"].validated}
        <div class="alert alert-{PLAN_VALIDATION_RULES["target_version"].soft ? "warning" : "danger" } mb-2 rounded border p-2">
            <Fa icon={faExclamationCircle} /> {PLAN_VALIDATION_RULES["target_version"].message}
        </div>
    {/if}
    <div class="d-flex align-items-center mb-2">
        <datalist id="version-autocomplete">
            {#await fetchVersions()}
                <!-- promise is pending -->
            {:then autocompleteVersions}
                {#each autocompleteVersions as val}
                    <option value="{val}"></option>
                {/each}
            {/await}
        </datalist>
        <div class="w-25 fw-bold me-2">Target Version</div>
        <div class="flex-fill">
            <input class="form-control" type="text" id="ReleasePlanVersionField" list="version-autocomplete" bind:value={plan.target_version}>
        </div>
    </div>
    {#if !PLAN_VALIDATION_RULES["participants"].validated}
        <div class="alert alert-{PLAN_VALIDATION_RULES["participants"].soft ? "warning" : "danger" } mb-2 rounded border p-2">
            <Fa icon={faExclamationCircle} /> {PLAN_VALIDATION_RULES["participants"].message}
        </div>
    {/if}
    <div class="d-flex align-items-center mb-2">
        <div class="w-25 fw-bold me-2">Participants</div>
        <div class="flex-fill">
            <Select
                --item-height="auto"
                --item-line-height="auto"
                bind:value={participants}
                items={users}
                itemFilter={filterUser}
                multiple={true}
                label="username"
                itemId="id"
            >
                {#snippet item({ item })}
                    <div>
                        <User {item} />
                    </div>
                {/snippet}
            </Select>
        </div>
    </div>
    <div class="d-flex align-items-center mb-2">
        <div class="w-25 fw-bold me-2">Existing view</div>
        <div class="flex-fill">
            <Select
                value={views.find(p => p.id == plan.view_id)}
                onselect={(selected) => plan.view_id = selected.id}
                items={views}
                label="display_name"
                itemId="id"
            >
                {#snippet item({ item })}
                    <div>
                        <ViewSelect {item} />
                    </div>
                {/snippet}
            </Select>
        </div>
    </div>
    <div class="mb-2">
        <div class="d-flex align-items-center">
            <div class="flex-fill">
                <Select
                    id="viewSelectComponent"
                    inputAttributes={{ class: "form-control" }}
                    bind:value={testSearcherValue}
                    placeholder="Search for tests..."
                    label="name"
                    itemId="id"
                    loadOptions={testLookup}
                    onselect={handleItemSelect}
                >
                    <div class="text-muted text-center p-2">
                        Type to search. Can be: Test name, Release name, Group name.
                    </div>
                    {#snippet item({ item })}
                        <div>
                            <ViewSelectItem {item} />
                        </div>
                    {/snippet}
                </Select>
            </div>
            <button title="Grid view" aria-label="Grid view" class="ms-2 btn btn-primary" onclick={() => (gridViewOpen = true)}>
                <Fa icon={faThLarge}/>
            </button>
        </div>
    </div>
    {#if !PLAN_VALIDATION_RULES["tests"].validated}
        <div class="alert alert-{PLAN_VALIDATION_RULES["tests"].soft ? "warning" : "danger" } mb-2 rounded border p-2">
            <Fa icon={faExclamationCircle} /> {PLAN_VALIDATION_RULES["tests"].message}
        </div>
    {/if}
    {#if !PLAN_VALIDATION_RULES["groups"].validated}
        <div class="alert alert-{PLAN_VALIDATION_RULES["groups"].soft ? "warning" : "danger" } mb-2 rounded border p-2">
            <Fa icon={faExclamationCircle} /> {PLAN_VALIDATION_RULES["groups"].message}
        </div>
    {/if}
    <div class="border form-control mb-2 bg-light-three" style="min-height: 192px; max-height: 768px; overflow-y: scroll">
        {#if items.length > 0}
            <div class="mb-2">
                <button onclick={handleClearAll} class="w-100 btn btn-sm btn-danger"><Fa icon={faTrash}/>Remove all</button>
            </div>
        {/if}
        <datalist id="plan-label-suggestions">
            {#each counts as { label } (label)}
                <option value={label}></option>
            {/each}
        </datalist>
        <div class="mb-2">
            <PlanLabelFilter {counts} selected={activeFilter} ontoggle={toggleLabelFilter} />
        </div>
        {#each shownItems as planItem}
            <div class="p-2 border rounded bg-white mb-1 d-flex align-items-center">
                <div
                    class="{TYPE_MARKER[planItem.type] ?? "bg-danger"} rounded p-2 fw-bold text-white"
                    title={titleCase(planItem.type)}
                >
                    {titleCase(planItem.type).at(0)}
                </div>
                <div class="ms-2">
                    {planItem.pretty_name || planItem.display_name || planItem.name}
                    {#if planItem.release}
                        <div class="text-muted text-sm">{planItem.release}</div>
                    {/if}
                    {#if planItem.group}
                        <div class="text-muted text-sm">{planItem.group}</div>
                    {/if}
                    {#if planItem.type == "test"}
                        <TestMetadata metadata={planItem.test_metadata} />
                    {/if}
                    <PlanLabelEditor
                        labels={options[planItem.id]?.labels ?? []}
                        listId="plan-label-suggestions"
                        itemName={planItem.pretty_name || planItem.display_name || planItem.name}
                        onadd={(label) => handleAddLabel(planItem.id, label)}
                        onremove={(label) => (options = removeLabel(options, planItem.id, label))}
                    />
                </div>
                <div class="ms-auto" style="min-width: 192px">
                    <Select
                        --item-height="auto"
                        --item-line-height="auto"
                        value={users.find(u => u.id == plan?.assignments?.[planItem.id])}
                        placeholder="Owner"
                        onselect={(selected) => plan.assignments[planItem.id] = selected.id}
                        onclear={() => {
                            delete plan.assignments[planItem.id];
                            plan = plan;
                        }}
                        items={participants}
                        itemFilter={filterUser}
                        label="username"
                        itemId="id"
                    >
                        {#snippet item({ item })}
                            <div>
                                <User {item} />
                            </div>
                        {/snippet}
                    </Select>
                </div>
                {#if planItem.type == "group"}
                    <button title="Split group into tests" aria-label="Split group into tests" class="ms-2 btn btn-sm btn-primary" onclick={() => explodeGroup(planItem.id)}><Fa icon={faExpand}/></button>
                {/if}
                <button title="Remove" aria-label="Remove" class="ms-2 btn btn-sm btn-warning" onclick={() => removeSelectedItem(planItem.id)}><Fa icon={faTrash}/></button>
            </div>
        {:else}
            <div class="text-muted">{items.length > 0 ? "No item carries the selected labels." : "No tests selected."}</div>
        {/each}
    </div>
    <div>
        {#if mode != "edit"}
            <button class="btn btn-success w-100" onclick={handleCreatePlan}>Create</button>
        {:else}
            <button class="btn btn-warning w-100" onclick={handleUpdatePlan}>Edit</button>
        {/if}
    </div>
</div>

<style>
    .text-sm {
        font-size: 0.8em;
    }
</style>
