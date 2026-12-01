<script>
  import { toasts, dismissToast } from '../lib/stores.svelte.js';
</script>

<div class="toasts" role="status" aria-live="polite">
  {#each toasts.items as item (item.id)}
    <div class="toast banner banner--{item.kind}">
      <span>{item.message}</span>
      <button class="btn-ghost btn-sm" onclick={() => dismissToast(item.id)} aria-label="Dismiss">
        ✕
      </button>
    </div>
  {/each}
</div>

<style>
  .toasts {
    position: fixed;
    right: 16px;
    bottom: calc(16px + env(safe-area-inset-bottom, 0px));
    z-index: 60;
    display: flex;
    flex-direction: column;
    gap: 8px;
    max-width: min(420px, calc(100vw - 32px));
  }

  .toast {
    display: flex;
    gap: 10px;
    align-items: flex-start;
    justify-content: space-between;
    box-shadow: var(--shadow-lg);
    background: var(--surface);
  }

  .toast span {
    flex: 1;
  }
</style>
