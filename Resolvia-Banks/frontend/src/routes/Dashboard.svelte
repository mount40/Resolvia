<script>
  import { onMount } from 'svelte';
  import { api } from '../lib/api.js';
  import { navigate, notifyError, session } from '../lib/stores.svelte.js';
  import CaseChips from '../components/CaseChips.svelte';
  import Spinner from '../components/Spinner.svelte';
  import { dateOnly, daysRemainingText, relative } from '../lib/format.js';

  /** Overview for whoever just signed in: what is new, what needs approving,
   *  and what is about to breach a deadline. */

  let stats = $state(null);
  let newCases = $state([]);
  let awaiting = $state([]);
  let overdue = $state([]);
  let loading = $state(true);

  async function load() {
    loading = true;
    try {
      const [statsData, latest, review, late] = await Promise.all([
        api.caseStats(),
        api.listCases({ scope: 'open', limit: 8 }),
        api.listCases({ status: 'awaiting_review', limit: 8 }),
        api.listCases({ scope: 'overdue', limit: 8 })
      ]);
      stats = statsData;
      newCases = latest;
      awaiting = review;
      overdue = late;
    } catch (error) {
      notifyError(error);
    } finally {
      loading = false;
    }
  }

  onMount(load);

  const tiles = $derived(
    stats
      ? [
          { label: 'Open cases', value: stats.open, tone: 'brand', to: '/admin/cases?scope=open' },
          {
            label: 'Awaiting review',
            value: stats.awaitingReview,
            tone: 'warn',
            to: '/admin/cases?status=awaiting_review'
          },
          {
            label: 'With compliance',
            value: stats.routedToCompliance,
            tone: 'info',
            to: '/admin/cases?status=routed_compliance'
          },
          { label: 'Overdue', value: stats.overdue, tone: 'crit', to: '/admin/cases?scope=overdue' },
          { label: 'Replies sent', value: stats.sent, tone: 'good', to: '/admin/cases?status=sent' }
        ]
      : []
  );
</script>

<div class="page stack">
  <header class="row row--between">
    <div>
      <h1>Complaints dashboard</h1>
      <p class="muted">
        Signed in as {session.user?.fullName} — {session.user?.role}.
      </p>
    </div>
    <button onclick={load} disabled={loading}>
      {#if loading}<Spinner label="Refreshing" />{/if} Refresh
    </button>
  </header>

  {#if loading && !stats}
    <div class="empty"><Spinner label="Loading dashboard" /> Loading…</div>
  {:else}
    <div class="grid-cards">
      {#each tiles as tile (tile.label)}
        <button class="tile tile--{tile.tone}" onclick={() => navigate(tile.to)}>
          <span class="tile__value">{tile.value}</span>
          <span class="tile__label">{tile.label}</span>
        </button>
      {/each}
    </div>

    <div class="split">
      <section class="card stack">
        <div class="card__head">
          <h2>Needs a decision</h2>
          <button class="btn-ghost btn-sm" onclick={() => navigate('/admin/cases?status=awaiting_review')}>
            View all
          </button>
        </div>
        {#if awaiting.length === 0}
          <p class="empty">Nothing is waiting for review.</p>
        {:else}
          <ul class="case-list">
            {#each awaiting as item (item.id)}
              <li>
                <button class="case-row" onclick={() => navigate(`/admin/cases/${item.id}`)}>
                  <div class="row row--between">
                    <strong class="mono">{item.reference}</strong>
                    <span class="faint">{relative(item.receivedAt)}</span>
                  </div>
                  <CaseChips {item} showStatus={false} />
                  <p class="excerpt">{item.excerpt}</p>
                </button>
              </li>
            {/each}
          </ul>
        {/if}
      </section>

      <section class="card stack">
        <div class="card__head">
          <h2>Deadline breached</h2>
          <button class="btn-ghost btn-sm" onclick={() => navigate('/admin/cases?scope=overdue')}>
            View all
          </button>
        </div>
        {#if overdue.length === 0}
          <p class="empty">No case has passed its deadline.</p>
        {:else}
          <ul class="case-list">
            {#each overdue as item (item.id)}
              <li>
                <button class="case-row" onclick={() => navigate(`/admin/cases/${item.id}`)}>
                  <div class="row row--between">
                    <strong class="mono">{item.reference}</strong>
                    <span class="overdue">
                      {daysRemainingText({ daysRemaining: item.daysRemaining, dayBasis: 'calendar' })}
                    </span>
                  </div>
                  <CaseChips {item} />
                  <p class="faint">Due {dateOnly(item.deadlineDate)}</p>
                </button>
              </li>
            {/each}
          </ul>
        {/if}
      </section>
    </div>

    <section class="card stack">
      <div class="card__head">
        <h2>Latest open cases</h2>
        <button class="btn-ghost btn-sm" onclick={() => navigate('/admin/cases')}>
          Open the queue
        </button>
      </div>
      {#if newCases.length === 0}
        <p class="empty">
          No open cases. Submit one from the public form to see the pipeline run.
        </p>
      {:else}
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Reference</th>
                <th>Received</th>
                <th>Classification</th>
                <th>Deadline</th>
              </tr>
            </thead>
            <tbody>
              {#each newCases as item (item.id)}
                <tr class="clickable" onclick={() => navigate(`/admin/cases/${item.id}`)}>
                  <td class="mono">{item.reference}</td>
                  <td>{relative(item.receivedAt)}</td>
                  <td><CaseChips {item} /></td>
                  <td>{dateOnly(item.deadlineDate)}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {/if}
    </section>
  {/if}
</div>

<style>
  .tile {
    display: flex;
    flex-direction: column;
    gap: 2px;
    align-items: flex-start;
    padding: 14px 16px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-left: 4px solid var(--border-strong);
    border-radius: var(--radius);
    box-shadow: var(--shadow);
    text-align: left;
  }

  .tile--brand {
    border-left-color: var(--brand);
  }
  .tile--warn {
    border-left-color: var(--warn);
  }
  .tile--info {
    border-left-color: var(--info);
  }
  .tile--crit {
    border-left-color: var(--crit);
  }
  .tile--good {
    border-left-color: var(--good);
  }

  .tile__value {
    font-size: 1.8rem;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    line-height: 1.1;
  }

  .tile__label {
    font-size: 0.8rem;
    color: var(--text-muted);
    font-weight: 600;
  }

  .case-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .case-row {
    width: 100%;
    display: flex;
    flex-direction: column;
    gap: 6px;
    text-align: left;
    font-weight: 500;
    background: var(--surface-2);
    border-color: var(--border);
    padding: 10px 12px;
  }

  .excerpt {
    margin: 0;
    font-size: 0.85rem;
    color: var(--text-muted);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }

  .overdue {
    color: var(--crit);
    font-size: 0.82rem;
    font-weight: 650;
  }
</style>
