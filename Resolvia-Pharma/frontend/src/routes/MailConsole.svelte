<script>
  import { onMount } from 'svelte';
  import { api } from '../lib/api.js';
  import { navigate, notifyError, toast } from '../lib/stores.svelte.js';
  import Chip from '../components/Chip.svelte';
  import Spinner from '../components/Spinner.svelte';
  import { dateTime, relative } from '../lib/format.js';

  /** Both directions of the email channel in one place: what the service has
   *  produced, what has arrived, and a harness for exercising the inbound
   *  path without a mail server. */

  let status = $state(null);
  let outbox = $state([]);
  let inbox = $state([]);
  let loading = $state(true);
  let polling = $state(false);
  let dropping = $state(false);
  let tab = $state('outbox');

  let drop = $state({
    fromAddress: 'customer@example.invalid',
    fromName: 'Test Patient',
    subject: 'Натрошени таблетки в опаковката',
    body: ''
  });

  async function load() {
    loading = true;
    try {
      const [statusData, out, inb] = await Promise.all([
        api.mailStatus(),
        api.outbox(),
        api.inbox()
      ]);
      status = statusData;
      outbox = out;
      inbox = inb;
    } catch (error) {
      notifyError(error);
    } finally {
      loading = false;
    }
  }

  onMount(async () => {
    await load();
    try {
      const samples = await api.adminSamples();
      drop.body = samples.find((s) => s.categoryHint === 'product_quality')?.text ?? '';
    } catch {
      drop.body = '';
    }
  });

  async function poll() {
    polling = true;
    try {
      const result = await api.pollMail();
      const summary =
        `${result.processed} processed · ${result.complaints} complaint(s) · ` +
        `${result.approvals} approval(s) · ${result.rejected} rejected · ` +
        `${result.skipped} already seen`;
      toast(summary, result.rejected > 0 ? 'warn' : 'good', 8000);
      for (const note of result.notes) toast(note, 'warn', 9000);
      await load();
    } catch (error) {
      notifyError(error);
    } finally {
      polling = false;
    }
  }

  async function dropMessage(event) {
    event.preventDefault();
    dropping = true;
    try {
      const result = await api.dropTestMail({ ...drop });
      toast(`Written to the maildrop. ${result.hint}`);
    } catch (error) {
      notifyError(error);
    } finally {
      dropping = false;
    }
  }

  const statusTone = (value) =>
    ({ sent: 'good', simulated: 'info', queued: 'neutral', failed: 'crit', blocked: 'crit' })[
      value
    ] ?? 'neutral';

  const inboundTone = (value) =>
    ({ processed: 'good', pending: 'neutral', rejected: 'crit' })[value] ?? 'neutral';
</script>

<div class="page stack">
  <header class="row row--between">
    <div>
      <h1>Mail console</h1>
      <p class="muted">Outbound replies, inbound complaints and approvals.</p>
    </div>
    <div class="row">
      <button onclick={poll} disabled={polling}>
        {#if polling}<Spinner label="Polling" /> Polling…{:else}Poll inbound now{/if}
      </button>
      <button onclick={load} disabled={loading}>Refresh</button>
    </div>
  </header>

  {#if status}
    <section class="card">
      <div class="grid-cards">
        <div class="stat">
          <span class="faint">Outbound</span>
          <strong>{status.outboundBackend}</strong>
          <Chip tone={status.outboundSimulated ? 'info' : 'warn'}>
            {status.outboundSimulated ? 'Simulated' : 'Live SMTP'}
          </Chip>
        </div>
        <div class="stat">
          <span class="faint">Inbound</span>
          <strong>{status.inboundBackend}</strong>
          <Chip tone={status.pollerEnabled ? 'good' : 'neutral'}>
            {status.pollerEnabled ? `auto every ${status.pollSeconds}s` : 'manual poll'}
          </Chip>
        </div>
        <div class="stat">
          <span class="faint">Acknowledgements</span>
          <strong>{status.acknowledgementsEnabled ? 'On' : 'Off'}</strong>
        </div>
        <div class="stat">
          <span class="faint">Email approvals</span>
          <strong>{status.emailApprovalsEnabled ? 'Enabled' : 'Disabled'}</strong>
          <Chip tone={status.emailApprovalsEnabled ? 'warn' : 'good'}>
            {status.emailApprovalsEnabled ? 'weaker auth' : 'UI approval only'}
          </Chip>
        </div>
      </div>

      {#if status.outboundSimulated}
        <p class="banner banner--info paths">
          Nothing is delivered to a real mailbox. Messages are written as
          <code>.eml</code> files to
          <code class="mono">{status.outboxPath}</code>, and the inbound channel
          reads <code class="mono">{status.maildropPath}</code>.
        </p>
      {:else}
        <p class="banner banner--warn paths">
          SMTP delivery is active. Approved replies leave this machine.
        </p>
      {/if}
    </section>
  {/if}

  <div class="tabs" role="tablist">
    <button role="tab" aria-selected={tab === 'outbox'} onclick={() => (tab = 'outbox')}>
      Outbox ({outbox.length})
    </button>
    <button role="tab" aria-selected={tab === 'inbox'} onclick={() => (tab = 'inbox')}>
      Inbound ({inbox.length})
    </button>
    <button role="tab" aria-selected={tab === 'harness'} onclick={() => (tab = 'harness')}>
      Test harness
    </button>
  </div>

  {#if loading}
    <div class="empty"><Spinner label="Loading" /> Loading…</div>
  {:else if tab === 'outbox'}
    {#if outbox.length === 0}
      <div class="empty">Nothing has been generated yet.</div>
    {:else}
      <ul class="mails">
        {#each outbox as mail (mail.id)}
          <li class="card">
            <div class="row row--between">
              <strong>{mail.subject}</strong>
              <div class="row">
                <Chip tone="neutral">{mail.kind}</Chip>
                <Chip tone={statusTone(mail.status)}>{mail.status}</Chip>
              </div>
            </div>
            <div class="faint">
              To {mail.toAddress} · {mail.backend} · {dateTime(mail.createdAt)}
            </div>
            {#if mail.artifactPath}
              <div class="faint mono path">{mail.artifactPath}</div>
            {/if}
            {#if mail.error}<div class="banner banner--crit">{mail.error}</div>{/if}
            <details>
              <summary>Message body</summary>
              <p class="prewrap body">{mail.bodyText}</p>
            </details>
          </li>
        {/each}
      </ul>
    {/if}
  {:else if tab === 'inbox'}
    {#if inbox.length === 0}
      <div class="empty">
        Nothing has arrived. Use the test harness to write a message into the
        maildrop, then poll.
      </div>
    {:else}
      <ul class="mails">
        {#each inbox as mail (mail.id)}
          <li class="card">
            <div class="row row--between">
              <strong>{mail.subject || '(no subject)'}</strong>
              <div class="row">
                <Chip tone={mail.kind === 'approval' ? 'warn' : 'brand'}>{mail.kind}</Chip>
                <Chip tone={inboundTone(mail.status)}>{mail.status}</Chip>
              </div>
            </div>
            <div class="faint">
              From {mail.fromName ? `${mail.fromName} ` : ''}&lt;{mail.fromAddress}&gt; ·
              {mail.source} · {relative(mail.receivedAt)}
            </div>
            {#if mail.caseReference}
              <button
                class="btn-ghost btn-sm"
                onclick={() => navigate(`/admin/cases/${mail.caseReference}`)}
              >
                → {mail.caseReference}
              </button>
            {/if}
            {#if mail.note}
              <div class="banner banner--{mail.status === 'rejected' ? 'crit' : 'good'}">
                {mail.note}
              </div>
            {/if}
            <details>
              <summary>Message body</summary>
              <p class="prewrap body">{mail.bodyText}</p>
            </details>
          </li>
        {/each}
      </ul>
    {/if}
  {:else}
    <section class="card stack">
      <h2>Write a message into the maildrop</h2>
      <p class="faint">
        Produces the same <code>.eml</code> file a mail server would deliver, so the
        inbound path runs end to end with no mailbox. Send a complaint, or — if
        email approvals are enabled — an approval with the subject
        <code class="mono">APPROVE BG-SPH-YYYY-NNNN</code> and an
        <code class="mono">Approval-Token</code> line in the body.
      </p>
      <form onsubmit={dropMessage}>
        <div class="two-up">
          <label class="field">
            <span>From address</span>
            <input type="email" bind:value={drop.fromAddress} required />
          </label>
          <label class="field">
            <span>From name</span>
            <input type="text" bind:value={drop.fromName} />
          </label>
        </div>
        <label class="field">
          <span>Subject</span>
          <input type="text" bind:value={drop.subject} />
        </label>
        <label class="field">
          <span>Body</span>
          <textarea bind:value={drop.body} rows="8" required></textarea>
        </label>
        <div class="row">
          <button class="btn-primary" type="submit" disabled={dropping}>
            {#if dropping}<Spinner label="Writing" /> Writing…{:else}Write to maildrop{/if}
          </button>
          <button onclick={poll} disabled={polling}>Poll now</button>
        </div>
      </form>
    </section>
  {/if}
</div>

<style>
  .stat {
    display: flex;
    flex-direction: column;
    gap: 3px;
    align-items: flex-start;
  }

  .stat strong {
    font-size: 1.05rem;
  }

  .paths {
    margin: 14px 0 0;
    word-break: break-word;
  }

  .tabs {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
  }

  .tabs [aria-selected='true'] {
    background: var(--brand);
    color: var(--on-brand);
    border-color: var(--brand);
  }

  .mails {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .mails li {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .path {
    word-break: break-all;
  }

  details summary {
    cursor: pointer;
    color: var(--text-muted);
    font-size: 0.85rem;
  }

  .body {
    background: var(--surface-2);
    padding: 10px 12px;
    border-radius: var(--radius-sm);
    font-size: 0.87rem;
    margin: 6px 0 0;
  }

  .two-up {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 0 12px;
  }

  @media (max-width: 800px) {
    .two-up {
      grid-template-columns: minmax(0, 1fr);
    }
  }
</style>
