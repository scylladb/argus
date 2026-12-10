<script module>
    export interface View {
        id: string,
        name: string,
        display_name: string,
        description: string,
        user_id: string,
        plan_id: string,
        tests: string[],
        release_ids: string[],
        group_ids: string[],
        created: string,
        last_updated: string,
        widget_settings: string,
    }

    type UserFavorites = string[];

    const loadUserPref = function<T>(key: string): T | null {
        let stored = window.localStorage.getItem(key);
        if (!stored) return null;
        try {
            let v = JSON.parse(stored);
            return v as T;
        } catch (e) {
            return null;
        }
    }

    const saveUserPref = function<T>(key: string, value: T) {
        const serializedValue = JSON.stringify(value);
        window.localStorage.setItem(key, serializedValue);
    }

    const FAVORITES_KEY = "viewsUserFavorites";
    const CURRENT_TAB_KEY = "viewsCurrentTab";
    const SORT_KEY = "viewsSort";

</script>

<script lang="ts">
    import Fa from "svelte-fa";
    import { onDestroy, onMount } from "svelte";
    import ViewRow from "./ViewRow.svelte";
    import { faArrowDownShortWide, faArrowDownWideShort, faPlus } from "@fortawesome/free-solid-svg-icons";
    import ModalWindow from "../Common/ModalWindow.svelte";
    import ViewsManager from "../AdminPanel/ViewsManager.svelte";
    import { sendMessage } from "../Stores/AlertStore";
    import { userList } from "../Stores/UserlistSubscriber";
    import { fuzzyRank, hasSearchTerms } from "../Common/fuzzyRank";
    import {
        DEFAULT_VIEW_SORT,
        sortViews,
        viewSearchText,
        type UserCollection,
        type ViewEntityNames,
        type ViewSort,
        type ViewSortKey,
    } from "./viewSearch";
    import type { APIError } from "../TestRun/TestRun.svelte";


    interface Props {
        views: View[]
    }

    let { views }: Props = $props();

    const Tab = {
        Automatic: 0,
        User: 1,
        Favorite: 2,
    } as const;
    type Tab = (typeof Tab)[keyof typeof Tab];

    let userFavoriteStore = $state(loadUserPref<UserFavorites>(FAVORITES_KEY) || []);
    let currentTab = $state(loadUserPref<Tab>(CURRENT_TAB_KEY) ?? Tab.Automatic);
    let filterString = $state("");
    let creatingView = $state(false);
    let shouldHighlight: string | null = $state(null);
    const SORT_OPTIONS: { key: ViewSortKey, label: string }[] = [
        { key: "name", label: "Name" },
        { key: "created", label: "Created" },
        { key: "last_updated", label: "Last updated" },
        { key: "owner", label: "Owner" },
    ];

    const loadSort = function(): ViewSort {
        const stored = loadUserPref<ViewSort>(SORT_KEY);
        if (!stored || !SORT_OPTIONS.some((option) => option.key === stored.key)) {
            return { ...DEFAULT_VIEW_SORT };
        }
        return { key: stored.key, descending: Boolean(stored.descending) };
    }

    let sort: ViewSort = $state(loadSort());
    let users: UserCollection = $state({});
    let entityNames: ViewEntityNames = $state({ releases: {}, groups: {} });

    const unsubscribeUsers = userList.subscribe((value) => {
        users = value;
    });

    const isAutomatic = (view: View) => (view.description || "").toLowerCase().includes("automatic view");

    const viewsFor = function(views: View[], predicate: (v: View) => boolean, query: string, sort: ViewSort) {
        const tabViews = views.filter(predicate);
        return fuzzyRank(tabViews, (view) => viewSearchText(view, users, entityNames), query)
            ?? sortViews(tabViews, sort, users);
    }

    let filtering = $derived(hasSearchTerms(filterString));
    let automaticViews = $derived(viewsFor(views, isAutomatic, filterString, sort));
    let userViews = $derived(viewsFor(views, (v) => !isAutomatic(v), filterString, sort));
    let favoriteViews = $derived(viewsFor(views, (v) => isFavorite(v), filterString, sort));

    const toggleSortDirection = function() {
        sort.descending = !sort.descending;
    }

    $effect(() => {
        saveUserPref(SORT_KEY, { key: sort.key, descending: sort.descending });
    });

    const fetchEntityNames = async function() {
        try {
            const response = await fetch("/api/v1/views/entity_names");
            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }
            entityNames = json.response;
        } catch (e) {
            if ((e as APIError)?.status === "error") {
                sendMessage(
                    "error",
                    `API Error when fetching release and group names.\nMessage: ${(e as APIError).response.arguments[0]}`,
                    "Views::fetchEntityNames"
                );
            } else {
                sendMessage(
                    "error",
                    "A backend error occurred during release and group name fetch",
                    "Views::fetchEntityNames"
                );
                console.log(e);
            }
        }
    }

    onMount(() => {
        fetchEntityNames();
    });

    onDestroy(() => {
        unsubscribeUsers();
    });

    const isFavorite = function(view: View): boolean {
        return userFavoriteStore.includes(view.id);
    }

    const toggleFavorite = function(view: View) {
        if (isFavorite(view)) {
            userFavoriteStore = userFavoriteStore.filter(v => v != view.id);
        } else {
            userFavoriteStore.push(view.id);
        }
        saveUserPref(FAVORITES_KEY, userFavoriteStore);
    }

    const onTabChange = function(target: Tab) {
        currentTab = target;
        saveUserPref(CURRENT_TAB_KEY, currentTab);
    }

    const onViewCreate = async function(view: View) {
        creatingView = false;
        try {
            const response = await fetch("/api/v1/views/all");

            const json = await response.json();
            if (json.status != "ok") {
                throw json;
            }

            views = json.response;
            fetchEntityNames();
            shouldHighlight = view.id;
            setTimeout(() => {
                shouldHighlight = null;
            }, 5 * 1000);
            currentTab = Tab.User;
        } catch (e) {
            if ((e as APIError)?.status === "error") {
                sendMessage(
                    "error",
                    `API Error when fetching views.\nMessage: ${(e as APIError).response.arguments[0]}`,
                    "Views::onViewCreate"
                );
            } else {
                sendMessage(
                    "error",
                    "A backend error occurred during view fetch",
                    "Views::onViewCreate"
                );
                console.log(e);
            }
        }
    }

</script>

{#if creatingView}
<ModalWindow dismissible={false} on:modalClose={() => creatingView = false}>
    {#snippet title()}
            <div>Creating new View</div>
        {/snippet}
    {#snippet body()}
        <ViewsManager enableManager={false} createCallback={onViewCreate} />
    {/snippet}
</ModalWindow>
{/if}

<div class="container rounded shadow-sm bg-white my-2">
    <div class="p-2">
        <div class="d-flex align-items-center bg-light-one rounded-top">
            <div class="d-flex align-items-center btn-group p-1 w-75">
                <button class:active={currentTab == Tab.Automatic} class="btn btn-primary" onclick={() => onTabChange(Tab.Automatic)}>Automatic</button>
                <button class:active={currentTab == Tab.User} class="btn btn-primary" onclick={() => onTabChange(Tab.User)}>User-Generated</button>
                <button class:active={currentTab == Tab.Favorite} class="btn btn-primary" onclick={() => onTabChange(Tab.Favorite)}>Favorite</button>
            </div>
            <button class="ms-auto me-2 btn btn-success" onclick={() => creatingView = true}><Fa icon={faPlus}/> New View</button>
        </div>
        <div class="p-2 rounded-bottom bg-light-one">
            <div class="p-2 rounded bg-white mb-2 d-flex flex-wrap align-items-center gap-2">
                <input type="text" class="form-control flex-fill w-auto" placeholder="Filter views..." aria-label="Filter views" bind:value={filterString}>
                <div class="d-flex align-items-center gap-2">
                    <label for="viewsSortKey" class="text-nowrap">Sort by</label>
                    <select id="viewsSortKey" class="form-select w-auto" disabled={filtering} bind:value={sort.key}>
                        {#each SORT_OPTIONS as option (option.key)}
                            <option value={option.key}>{option.label}</option>
                        {/each}
                    </select>
                    <button
                        class="btn btn-outline-secondary"
                        disabled={filtering}
                        title={sort.descending ? "Descending" : "Ascending"}
                        aria-label={sort.descending ? "Sort descending" : "Sort ascending"}
                        onclick={toggleSortDirection}
                    >
                        <Fa icon={sort.descending ? faArrowDownWideShort : faArrowDownShortWide}/>
                    </button>
                    {#if filtering}
                        <span class="text-muted text-nowrap small">by relevance</span>
                    {/if}
                </div>
            </div>
            {#snippet viewList(list: View[], emptyText: string)}
                {#each list as view (view.id)}
                    <ViewRow {shouldHighlight} {view} {toggleFavorite} {isFavorite}/>
                {:else}
                    <div class="p-4 text-center text-muted">
                        {filtering ? "No views match the filter." : emptyText}
                    </div>
                {/each}
            {/snippet}
            <div class:d-none={currentTab != Tab.Automatic}>
                {@render viewList(automaticViews, "No automatic views.")}
            </div>
            <div class:d-none={currentTab != Tab.User}>
                {@render viewList(userViews, "No user-generated views.")}
            </div>
            <div class:d-none={currentTab != Tab.Favorite}>
                {@render viewList(favoriteViews, "No favorite views.")}
            </div>
        </div>
    </div>
</div>
