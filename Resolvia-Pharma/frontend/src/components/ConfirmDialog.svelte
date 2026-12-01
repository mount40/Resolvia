<script>
  /** Modal confirmation. Used for the one irreversible action in the UI:
   *  approving a reply, which sends it to the complainant. */
  let {
    open = false,
    title = 'Are you sure?',
    confirmLabel = 'Confirm',
    tone = 'primary',
    busy = false,
    onconfirm,
    oncancel,
    children
  } = $props();

  let dialog = $state(null);

  $effect(() => {
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  });

  function handleCancel(event) {
    event.preventDefault();
    if (!busy) oncancel?.();
  }
</script>

<dialog bind:this={dialog} oncancel={handleCancel}>
  <h2>{title}</h2>
  <div class="body">{@render children()}</div>
  <div class="row row--between actions">
    <button onclick={() => oncancel?.()} disabled={busy}>Cancel</button>
    <button
      class={tone === 'danger' ? 'btn-danger' : 'btn-primary'}
      onclick={() => onconfirm?.()}
      disabled={busy}
    >
      {busy ? 'Working…' : confirmLabel}
    </button>
  </div>
</dialog>

<style>
  dialog {
    border: 1px solid var(--border-strong);
    border-radius: var(--radius);
    background: var(--surface);
    color: var(--text);
    box-shadow: var(--shadow-lg);
    padding: 20px;
    max-width: min(520px, calc(100vw - 32px));
    width: 100%;
  }

  dialog::backdrop {
    background: rgba(8, 12, 20, 0.5);
  }

  .body {
    font-size: 0.92rem;
    color: var(--text-muted);
  }

  .actions {
    margin-top: 18px;
  }
</style>
