<script>
  import { onMount } from 'svelte';
  import { api } from '../lib/api.js';
  import { can, notifyError, toast } from '../lib/stores.svelte.js';
  import Chip from '../components/Chip.svelte';
  import Spinner from '../components/Spinner.svelte';
  import { dateTime } from '../lib/format.js';

  /** The policy library the analyzer must cite from.
   *  Server-side and versioned, replacing the per-browser localStorage store
   *  the concept demo used. */

  let policies = $state([]);
  let loading = $state(true);
  let includeInactive = $state(false);
  let busy = $state(null);

  let form = $state({ title: '', text: '', changeNote: '' });
  let editing = $state({});
  let revisions = $state({});
  let fileInput = $state(null);

  const editable = $derived(can('policy.manage'));

  async function load() {
    loading = true;
    try {
      policies = await api.listPolicies(includeInactive);
    } catch (error) {
      notifyError(error);
    } finally {
      loading = false;
    }
  }

  onMount(load);

  async function create(event) {
    event.preventDefault();
    busy = 'create';
    try {
      await api.createPolicy({
        title: form.title.trim(),
        text: form.text.trim(),
        changeNote: form.changeNote.trim() || null
      });
      form = { title: '', text: '', changeNote: '' };
      toast('Policy added.');
      await load();
    } catch (error) {
      notifyError(error);
    } finally {
      busy = null;
    }
  }

  async function upload(event) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    busy = 'upload';
    try {
      const created = await api.uploadPolicy(file);
      toast(`Uploaded “${created.title}”.`);
      await load();
    } catch (error) {
      notifyError(error);
    } finally {
      busy = null;
      if (fileInput) fileInput.value = '';
    }
  }

  function startEdit(policy) {
    editing = {
      ...editing,
      [policy.id]: { title: policy.title, text: policy.text, changeNote: '' }
    };
  }

  function cancelEdit(id) {
    const next = { ...editing };
    delete next[id];
    editing = next;
  }

  async function save(policy) {
    const draft = editing[policy.id];
    busy = policy.id;
    try {
      await api.updatePolicy(policy.id, {
        title: draft.title.trim(),
        text: draft.text.trim(),
        changeNote: draft.changeNote.trim() || null
      });
      cancelEdit(policy.id);
      toast('Saved.');
      await load();
    } catch (error) {
      notifyError(error);
    } finally {
      busy = null;
    }
  }

  async function retire(policy) {
    busy = policy.id;
    try {
      await api.retirePolicy(policy.id);
      toast(`“${policy.title}” retired. Existing citations stay traceable.`);
      await load();
    } catch (error) {
      notifyError(error);
    } finally {
      busy = null;
    }
  }

  async function toggleRevisions(policy) {
    if (revisions[policy.id]) {
      const next = { ...revisions };
      delete next[policy.id];
      revisions = next;
      return;
    }
    try {
      revisions = { ...revisions, [policy.id]: await api.policyRevisions(policy.id) };
    } catch (error) {
      notifyError(error);
    }
  }
</script>

<div class="page stack">
  <header class="row row--between">
    <div>
      <h1>Policy library</h1>
      <p class="muted">
        {policies.length} document{policies.length === 1 ? '' : 's'}. The analyzer
        must quote one of these verbatim or say “No matching policy on file”. It
        cannot invent a citation.
      </p>
    </div>
    <label class="checkbox">
      <input type="checkbox" bind:checked={includeInactive} onchange={load} />
      <span>Show retired</span>
    </label>
  </header>

  {#if editable}
    <section class="card stack">
      <h2>Add a document</h2>
      <form onsubmit={create}>
        <label class="field">
          <span>Title</span>
          <input type="text" bind:value={form.title} required minlength="3" />
        </label>
        <label class="field">
          <span>Text</span>
          <textarea bind:value={form.text} rows="6" required minlength="10"></textarea>
        </label>
        <label class="field">
          <span>Change note</span>
          <input type="text" bind:value={form.changeNote} placeholder="Why this was added" />
        </label>
        <div class="row row--between">
          <label class="upload">
            <span class="btn-like">Upload .txt / .md</span>
            <input
              type="file"
              accept=".txt,.md,text/plain,text/markdown"
              bind:this={fileInput}
              onchange={upload}
              disabled={busy === 'upload'}
            />
            <small class="faint">Title defaults to the filename.</small>
          </label>
          <button class="btn-primary" type="submit" disabled={busy === 'create'}>
            {#if busy === 'create'}<Spinner label="Saving" /> Saving…{:else}Add document{/if}
          </button>
        </div>
      </form>
    </section>
  {:else}
    <p class="banner banner--info">
      Your role can read the library but not change it. A compliance reviewer or
      administrator maintains it.
    </p>
  {/if}

  {#if loading}
    <div class="empty"><Spinner label="Loading" /> Loading library…</div>
  {:else if policies.length === 0}
    <div class="empty">
      The library is empty. Until a clause is added, every analysis will report
      “No matching policy on file” rather than state a policy position.
    </div>
  {:else}
    <div class="stack">
      {#each policies as policy (policy.id)}
        <section class="card stack" class:retired={!policy.isActive}>
          {#if editing[policy.id]}
            <label class="field">
              <span>Title</span>
              <input type="text" bind:value={editing[policy.id].title} />
            </label>
            <label class="field">
              <span>Text</span>
              <textarea bind:value={editing[policy.id].text} rows="8"></textarea>
            </label>
            <label class="field">
              <span>Change note</span>
              <input type="text" bind:value={editing[policy.id].changeNote} />
            </label>
            <div class="row">
              <button
                class="btn-primary"
                onclick={() => save(policy)}
                disabled={busy === policy.id}
              >
                {#if busy === policy.id}<Spinner label="Saving" />{/if} Save
              </button>
              <button onclick={() => cancelEdit(policy.id)}>Cancel</button>
            </div>
          {:else}
            <div class="card__head">
              <h2>{policy.title}</h2>
              <div class="row">
                <Chip tone={policy.isActive ? 'good' : 'neutral'}>
                  {policy.isActive ? 'Active' : 'Retired'}
                </Chip>
                <Chip tone="neutral">v{policy.version}</Chip>
              </div>
            </div>

            <p class="prewrap text">{policy.text}</p>

            <div class="row row--between">
              <span class="faint">
                Updated {dateTime(policy.updatedAt)}
                {#if policy.updatedBy}by {policy.updatedBy}{/if}
                · {policy.revisionCount} revision{policy.revisionCount === 1 ? '' : 's'}
              </span>
              <div class="row">
                <button class="btn-ghost btn-sm" onclick={() => toggleRevisions(policy)}>
                  {revisions[policy.id] ? 'Hide history' : 'History'}
                </button>
                {#if editable}
                  <button class="btn-sm" onclick={() => startEdit(policy)}>Edit</button>
                  {#if policy.isActive}
                    <button
                      class="btn-danger btn-sm"
                      onclick={() => retire(policy)}
                      disabled={busy === policy.id}
                    >
                      Retire
                    </button>
                  {/if}
                {/if}
              </div>
            </div>

            {#if revisions[policy.id]}
              <ol class="revisions">
                {#each revisions[policy.id] as revision (revision.id)}
                  <li>
                    <strong>v{revision.version}</strong>
                    <span class="faint">
                      {dateTime(revision.createdAt)}
                      {#if revision.createdBy}· {revision.createdBy}{/if}
                    </span>
                    {#if revision.changeNote}
                      <div class="muted">{revision.changeNote}</div>
                    {/if}
                  </li>
                {/each}
              </ol>
            {/if}
          {/if}
        </section>
      {/each}
    </div>
  {/if}
</div>

<style>
  .retired {
    opacity: 0.72;
  }

  .text {
    background: var(--surface-2);
    padding: 12px 14px;
    border-radius: var(--radius-sm);
    margin: 0;
    font-size: 0.92rem;
  }

  .upload {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .upload input[type='file'] {
    font-size: 0.8rem;
    max-width: 260px;
  }

  .btn-like {
    font-size: 0.85rem;
    font-weight: 600;
  }

  .revisions {
    margin: 0;
    padding-left: 20px;
    font-size: 0.85rem;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
</style>
