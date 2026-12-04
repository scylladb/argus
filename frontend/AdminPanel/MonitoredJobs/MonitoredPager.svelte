<script lang="ts">
    interface Props {
        page: number;
        pages: number;
        onPage: (page: number) => void;
    }

    let { page, pages, onPage }: Props = $props();

    const WINDOW = 3;
    const numbers = $derived(
        Array.from({ length: pages }, (_, index) => index).filter((index) => Math.abs(index - page) <= WINDOW)
    );
</script>

{#if pages > 1}
    <nav class="d-flex flex-wrap align-items-center gap-1" aria-label="Pages">
        <button class="btn btn-sm btn-outline-secondary" disabled={page === 0} onclick={() => onPage(page - 1)}>
            Previous
        </button>
        {#each numbers as number (number)}
            <button
                class="btn btn-sm"
                class:btn-primary={number === page}
                class:btn-outline-secondary={number !== page}
                aria-current={number === page ? "page" : undefined}
                onclick={() => onPage(number)}
            >
                {number + 1}
            </button>
        {/each}
        <button class="btn btn-sm btn-outline-secondary" disabled={page >= pages - 1} onclick={() => onPage(page + 1)}>
            Next
        </button>
    </nav>
{/if}
