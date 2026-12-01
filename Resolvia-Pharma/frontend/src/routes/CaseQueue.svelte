<script>
  import { onMount, untrack } from 'svelte';
  import { api } from '../lib/api.js';
  import { navigate, notifyError, toast } from '../lib/stores.svelte.js';
  import CaseChips from '../components/CaseChips.svelte';
  import Chip from '../components/Chip.svelte';
  import Spinner from '../components/Spinner.svelte';
  import {
    CHANNEL_LABELS,
    STATUS_LABELS,
    dateOnly,
    daysRemainingText,
    label,
    relative,
    URGENCY_TONES
  } from '../lib/format.js';

  /** The case queue, plus agent-console intake for complaints that arrive by
   *  phone or post. */

  let { initialFilters = {} } = $props();

  let cases = $state([]);
  let loading = $state(true);

  // Seeded once from the URL, then owned by the filter controls. App.svelte
  // keys this component on the route, so a new URL remounts it rather than
  // mutating filters the user is part-way through editing. untrack states
  // that one-time read deliberately.
  let filters = $state(
    untrack(() => ({
      scope: initialFilters.scope ?? 'all',
      status: initialFilters.status ?? '',
      severity: initialFilters.severity ?? '',
      routing: initialFilters.routing ?? '',
      search: initialFilters.search ?? ''
    }))
  );

  let showIntake = $state(false);
  let intake = $state({ email: '', fullName: '', complaint: '', language: 'bg' });
  let samples = $state([]);
  let creating = $state(false);

  const STATUS_OPTIONS = Object.entries(STATUS_LABELS);

  async function load() {
    loading = true;
    try {
      cases = await api.listCases({
        scope: filters.scope,
        status: filters.status || undefined,
        severity: filters.severity || undefined,
        routing: filters.routing || undefined,
        search: filters.search || undefined,
        limit: 200
      });
    } catch (error) {
      notifyError(error);
    } finally {
      loading = false;
    }
  }

  onMount(async () => {
    await load();
    try {
      samples = await api.adminSamples();
    } catch {
      samples = [];
    }
  });

  function reset() {
    filters = { scope: 'all', status: '', severity: '', routing: '', search: '' };
    load();
  }

  function pickSample(event) {
    const sample = samples.find((item) => item.id === event.currentTarget.value);
    if (sample) intake.complaint = sample.text;
    event.currentTarget.value = '';
  }

  async function createCase(event) {
    event.preventDefault();
    creating = true;
    try {
      const created = await api.createCase({
        email: intake.email.trim(),
        fullName: intake.fullName.trim() || null,
        complaint: intake.complaint.trim(),
        language: intake.language,
        analyzeNow: true
      });
      toast(`Created ${created.reference}.`);
      showIntake = false;
      intake = { email: '', fullName: '', complaint: '', language: 'bg' };
      navigate(`/admin/cases/${created.id}`);
    } catch (error) {
      notifyError(error);
    } finally {
      creating = false;
    }
  }
</script>

<div class="page stack">
  <header class="row row--between">
    <div>
      <h1>Case queue</h1>
      <p class="muted">{cases.length} case{cases.length === 1 ? '' : 's'} shown.</p>
    </div>
    <div class="row">
      <button onclick={() => (showIntake = !showIntake)}>
        {showIntake ? 'Close intake' : 'Log a complaint'}
      </button>
      <button onclick={load} disabled={loading}>
        {#if loading}<Spinner label="Refreshing" />{/if} Refresh
      </button>
    </div>
  </header>

  {#if showIntake}
    <section class="card stack">
      <h2>Agent console intake</h2>
      <p class="faint">
        For complaints that arrive by phone or post. The customer email address is
        still required — it is where the approved reply will go.
      </p>
      <form onsubmit={createCase}>
        <div class="intake-grid">
          <label class="field">
            <span>Customer email</span>
            <input type="email" bind:value={intake.email} required />
          </label>
          <label class="field">
            <span>Customer name</span>
            <input type="text" bind:value={intake.fullName} />
          </label>
          <label class="field">
            <span>Reply language</span>
            <select bind:value={intake.language}>
              <option value="bg">Български</option>
              <option value="en">English</option>
            </select>
          </label>
          {#if samples.length}
            <label class="field">
              <span>Prefill from sample</span>
              <select onchange={pickSample}>
                <option value="">— choose —</option>
                {#each samples as sample (sample.id)}
                  <option value={sample.id}>{sample.label}</option>
                {/each}
              </select>
            </label>
          {/if}
        </div>
        <label class="field">
          <span>Complaint text</span>
          <textarea bind:value={intake.complaint} rows="7" required></textarea>
        </label>
        <button class="btn-primary" type="submit" disabled={creating}>
          {#if creating}<Spinner label="Creating" /> Creating…{:else}Create and triage{/if}
        </button>
      </form>
    </section>
  {/if}

  <section class="card stack">
    <div class="filters">
      <label class="field">
        <span>Scope</span>
        <select bind:value={filters.scope} onchange={load}>
          <option value="all">All cases</option>
          <option value="open">Open</option>
          <option value="mine">Assigned to me</option>
          <option value="overdue">Overdue</option>
        </select>
      </label>
      <label class="field">
        <span>Status</span>
        <select bind:value={filters.status} onchange={load}>
          <option value="">Any status</option>
          {#each STATUS_OPTIONS as [value, text] (value)}
            <option {value}>{text}</option>
          {/each}
        </select>
      </label>
      <label class="field">
        <span>Severity</span>
        <select bind:value={filters.severity} onchange={load}>
          <option value="">Any</option>
          <option value="high">High</option>
          <option value="medium">Medium</option>
          <option value="low">Low</option>
        </select>
      </label>
      <label class="field">
        <span>Routing</span>
        <select bind:value={filters.routing} onchange={load}>
          <option value="">Any</option>
          <option value="auto_draft">Draft prepared</option>
          <option value="human_required">Human required</option>
        </select>
      </label>
      <label class="field grow">
        <span>Search</span>
        <input
          type="search"
          bind:value={filters.search}
          placeholder="Reference, email or text"
          onkeydown={(event) => event.key === 'Enter' && load()}
        />
      </label>
      <div class="field actions">
        <span class="sr-only">Actions</span>
        <button onclick={load}>Apply</button>
        <button class="btn-ghost" onclick={reset}>Reset</button>
      </div>
    </div>
  </section>

  {#if loading && cases.length === 0}
    <div class="empty"><Spinner label="Loading cases" /> Loading cases…</div>
  {:else if cases.length === 0}
    <div class="empty">
      No cases match these filters. Submit one from the public complaint form, or
      drop a message into the maildrop from the mail console.
    </div>
  {:else}
    <section class="card card--flush">
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Reference</th>
              <th>Received</th>
              <th>Channel</th>
              <th>Classification</th>
              <th>Deadline</th>
              <th>Complainant</th>
            </tr>
          </thead>
          <tbody>
            {#each cases as item (item.id)}
              <tr class="clickable" onclick={() => navigate(`/admin/cases/${item.id}`)}>
                <td>
                  <strong class="mono">{item.reference}</strong>
                  {#if item.assignedTo}
                    <div class="faint">→ {item.assignedTo}</div>
                  {/if}
                </td>
                <td>
                  {relative(item.receivedAt)}
                  <div class="faint">{dateOnly(item.receivedAt)}</div>
                </td>
                <td>{label(CHANNEL_LABELS, item.channel)}</td>
                <td><CaseChips {item} /></td>
                <td>
                  {#if item.deadlineDate}
                    {dateOnly(item.deadlineDate)}
                    <div>
                      <Chip tone={URGENCY_TONES[item.urgency] ?? 'neutral'}>
                        {daysRemainingText({
                          daysRemaining: item.daysRemaining,
                          dayBasis: 'calendar'
                        })}
                      </Chip>
                    </div>
                  {:else}
                    <span class="faint">—</span>
                  {/if}
                </td>
                <td class="muted">{item.complainantEmail}</td>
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
    grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 0 12px;
    align-items: end;
  }

  .filters .field {
    margin-bottom: 8px;
  }

  .grow {
    grid-column: span 2;
  }

  .actions {
    display: flex;
    gap: 8px;
  }

  .intake-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 0 12px;
  }

  @media (max-width: 800px) {
    .grow {
      grid-column: span 1;
    }
  }
</style>
