<script>
  import { onMount } from 'svelte';
  import { api } from '../lib/api.js';
  import { navigate, notifyError } from '../lib/stores.svelte.js';
  import Chip from '../components/Chip.svelte';
  import Spinner from '../components/Spinner.svelte';
  import { ACTION_LABELS, dateTime, label } from '../lib/format.js';

  /** The persisted audit trail. In the concept demo this lived in memory and
   *  vanished on reload; here it is a table. */

  let events = $state([]);
  let loading = $state(true);
  let action = $state('');
  let caseReference = $state('');

  const ACTIONS = Object.keys(ACTION_LABELS);

  const TONES = {
    draft_approved: 'good',
    reply_sent: 'good',
    reply_send_failed: 'crit',
    analysis_failed: 'crit',
    inbound_email_rejected: 'crit',
    routed_to_compliance: 'warn',
    changes_requested: 'warn',
    policy_retired: 'warn',
    policy_deleted: 'crit'
  };

  async function load() {
    loading = true;
    try {
      events = await api.auditLog({
        action: action || undefined,
        case_reference: caseReference.trim() || undefined,
        limit: 400
      });
    } catch (error) {
      notifyError(error);
    } finally {
      loading = false;
    }
  }

  onMount(load);
</script>

<div class="page stack">
  <header class="row row--between">
    <div>
      <h1>Audit log</h1>
      <p class="muted">
        {events.length} event{events.length === 1 ? '' : 's'}. Stored in the
        database, not in memory — it survives a restart.
      </p>
    </div>
    <button onclick={load} disabled={loading}>
      {#if loading}<Spinner label="Refreshing" />{/if} Refresh
    </button>
  </header>

  <section class="card">
    <div class="filters">
      <label class="field">
        <span>Action</span>
        <select bind:value={action} onchange={load}>
          <option value="">Any action</option>
          {#each ACTIONS as key (key)}
            <option value={key}>{ACTION_LABELS[key]}</option>
          {/each}
        </select>
      </label>
      <label class="field">
        <span>Case reference</span>
        <input
          type="search"
          bind:value={caseReference}
          placeholder="BG-BNK-2026-0001"
          class="mono"
          onkeydown={(event) => event.key === 'Enter' && load()}
        />
      </label>
      <div class="field actions">
        <span class="sr-only">Actions</span>
        <button onclick={load}>Apply</button>
        <button
          class="btn-ghost"
          onclick={() => {
            action = '';
            caseReference = '';
            load();
          }}
        >
          Reset
        </button>
      </div>
    </div>
  </section>

  {#if loading && events.length === 0}
    <div class="empty"><Spinner label="Loading" /> Loading…</div>
  {:else if events.length === 0}
    <div class="empty">No events match these filters.</div>
  {:else}
    <section class="card card--flush">
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>When</th>
              <th>Action</th>
              <th>Case</th>
              <th>Actor</th>
              <th>Detail</th>
            </tr>
          </thead>
          <tbody>
            {#each events as event (event.id)}
              <tr>
                <td class="nowrap">{dateTime(event.createdAt)}</td>
                <td>
                  <Chip tone={TONES[event.action] ?? 'neutral'}>
                    {label(ACTION_LABELS, event.action)}
                  </Chip>
                </td>
                <td>
                  {#if event.caseReference}
                    <button
                      class="btn-ghost btn-sm mono"
                      onclick={() => navigate(`/admin/cases/${event.caseReference}`)}
                    >
                      {event.caseReference}
                    </button>
                  {:else}
                    <span class="faint">—</span>
                  {/if}
                </td>
                <td class="muted">{event.actorLabel}</td>
                <td>
                  {#if Object.keys(event.detail ?? {}).length}
                    <details>
                      <summary>view</summary>
                      <pre class="mono">{JSON.stringify(event.detail, null, 2)}</pre>
                    </details>
                  {:else}
                    <span class="faint">—</span>
                  {/if}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </section>
  {/if}
</div>

<style>
  .filters {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
    gap: 0 12px;
    align-items: end;
  }

  .filters .field {
    margin-bottom: 0;
  }

  .actions {
    display: flex;
    gap: 8px;
  }

  .nowrap {
    white-space: nowrap;
  }

  details summary {
    cursor: pointer;
    color: var(--text-muted);
  }

  pre {
    margin: 6px 0 0;
    background: var(--surface-3);
    padding: 8px;
    border-radius: var(--radius-sm);
    font-size: 0.78rem;
    max-width: 420px;
    overflow-x: auto;
  }
</style>
