<script>
  import { onMount } from 'svelte';
  import { api } from '../lib/api.js';
  import { can, notifyError, toast } from '../lib/stores.svelte.js';
  import Chip from '../components/Chip.svelte';
  import Spinner from '../components/Spinner.svelte';

  /** Configuration, the regulatory rule table, and the demo limitations the
   *  product outline asks to be stated explicitly rather than buried. */

  let status = $state(null);
  let loading = $state(true);
  let reloading = $state(false);

  async function load() {
    loading = true;
    try {
      status = await api.systemStatus();
    } catch (error) {
      notifyError(error);
    } finally {
      loading = false;
    }
  }

  onMount(load);

  async function reloadRules() {
    reloading = true;
    try {
      const result = await api.reloadRules();
      toast(`Regulatory rules reloaded (version ${result.version}).`);
      await load();
    } catch (error) {
      notifyError(error);
    } finally {
      reloading = false;
    }
  }
</script>

<div class="page stack">
  <header class="row row--between">
    <div>
      <h1>System</h1>
      <p class="muted">What this deployment is configured to do.</p>
    </div>
    {#if can('user.manage')}
      <button onclick={reloadRules} disabled={reloading}>
        {#if reloading}<Spinner label="Reloading" />{/if} Reload regulatory rules
      </button>
    {/if}
  </header>

  {#if loading}
    <div class="empty"><Spinner label="Loading" /> Loading…</div>
  {:else if status}
    <div class="split">
      <section class="card stack">
        <h2>Analyzer</h2>
        <div class="row">
          <Chip
            tone={{ ready: 'good', degraded: 'warn', off: 'crit' }[
              status.analyzer.state
            ] ?? 'info'}
          >
            {status.analyzer.state}
          </Chip>
          <Chip tone="neutral">{status.analyzer.engine}</Chip>
          <Chip tone={status.analyzer.drafting === 'generated' ? 'good' : 'warn'}>
            {status.analyzer.drafting === 'generated'
              ? 'replies are generated'
              : 'replies are templated'}
          </Chip>
        </div>
        <p class="muted">{status.analyzer.message}</p>
        {#if status.analyzer.drafting !== 'generated'}
          <p class="banner banner--warn">
            This deployment is running the offline fallback. It classifies on
            keywords and produces fixed holding replies rather than drafting a
            response to what the customer actually wrote. Configure an API key
            before using it on real complaints.
          </p>
        {/if}
        <dl>
          <div><dt>Model</dt><dd class="mono">{status.analyzer.model}</dd></div>
          <div><dt>Environment</dt><dd>{status.environment}</dd></div>
        </dl>
      </section>

      <section class="card stack">
        <h2>Email channel</h2>
        <dl>
          <div>
            <dt>Outbound</dt>
            <dd>
              {status.email.outboundBackend}
              <Chip tone={status.email.outboundSimulated ? 'info' : 'warn'}>
                {status.email.outboundSimulated ? 'simulated' : 'live'}
              </Chip>
            </dd>
          </div>
          <div><dt>From</dt><dd class="mono">{status.email.fromAddress}</dd></div>
          <div><dt>Outbox</dt><dd class="mono path">{status.email.outboxPath}</dd></div>
          <div><dt>Inbound</dt><dd>{status.email.inboundBackend}</dd></div>
          <div><dt>Maildrop</dt><dd class="mono path">{status.email.maildropPath}</dd></div>
          <div>
            <dt>Poller</dt>
            <dd>
              {status.email.pollerEnabled
                ? `every ${status.email.pollSeconds}s`
                : 'off — poll manually'}
            </dd>
          </div>
          <div>
            <dt>Email approvals</dt>
            <dd>
              <Chip tone={status.email.emailApprovalsEnabled ? 'warn' : 'good'}>
                {status.email.emailApprovalsEnabled ? 'enabled' : 'disabled'}
              </Chip>
            </dd>
          </div>
        </dl>
      </section>
    </div>

    <section class="card stack">
      <div class="card__head">
        <h2>Regulatory rules</h2>
        <Chip tone="neutral">version {status.rules.version}</Chip>
      </div>
      <p class="banner banner--warn">{status.rules.disclaimer}</p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Family</th>
              <th>Deadline</th>
              <th>Escalation</th>
              <th>Customer escalatable</th>
              <th>Outer ceiling</th>
            </tr>
          </thead>
          <tbody>
            {#each status.rules.deadlineRules as rule (rule.family)}
              <tr>
                <td><strong>{rule.family}</strong></td>
                <td>{rule.deadlineDays} {rule.dayBasis} days</td>
                <td>{rule.escalationBody}</td>
                <td>{rule.customerEscalatable ? 'Yes' : 'No — internal only'}</td>
                <td>
                  {rule.secondaryCeilingDays
                    ? `${rule.secondaryCeilingDays} business days`
                    : '—'}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>

      <div>
        <span class="faint">Forced to human review</span>
        <div class="row">
          {#each status.rules.forcedHumanFlags as flag (flag)}
            <Chip tone="crit">{flag}</Chip>
          {/each}
        </div>
      </div>

      <div>
        <span class="faint">Categories</span>
        <div class="row">
          {#each status.rules.categories as category (category.key)}
            <Chip tone="neutral" title={`${category.family} · default ${category.defaultSeverity}`}>
              {category.labelEn}
            </Chip>
          {/each}
        </div>
      </div>
    </section>

    <section class="card stack">
      <h2>Not production-ready</h2>
      <p class="muted">
        Things that would have to change before this handles a real customer
        complaint.
      </p>
      <ul class="limits">
        {#each status.demoLimitations as limitation, index (index)}
          <li>{limitation}</li>
        {/each}
      </ul>
    </section>
  {/if}
</div>

<style>
  dl {
    display: grid;
    gap: 10px;
    margin: 0;
  }

  dt {
    font-size: 0.73rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--text-muted);
  }

  dd {
    margin: 2px 0 0;
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .path {
    word-break: break-all;
    font-size: 0.8rem;
  }

  .limits {
    margin: 0;
    padding-left: 20px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    color: var(--text-muted);
  }
</style>
