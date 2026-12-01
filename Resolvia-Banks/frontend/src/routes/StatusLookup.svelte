<script>
  import { api } from '../lib/api.js';
  import { dateOnly, dateTime, STATUS_LABELS, label } from '../lib/format.js';
  import Spinner from '../components/Spinner.svelte';

  /** Public status lookup. Requires the reference *and* the submitting email,
   *  and the API returns nothing internal — no category, summary or draft. */

  let reference = $state('');
  let email = $state('');
  let loading = $state(false);
  let result = $state(null);
  let error = $state(null);

  const PUBLIC_STATUS_TEXT = {
    received: 'Registered. Not yet triaged.',
    analyzing: 'Being triaged.',
    analysis_failed: 'Registered. Awaiting manual triage by a member of staff.',
    awaiting_review: 'A reply has been prepared and is awaiting staff review.',
    changes_requested: 'A reply is being revised by staff.',
    routed_compliance: 'Assigned to a specialist team for handling.',
    approved: 'Reply approved and being sent.',
    sending: 'Reply approved and being sent.',
    sent: 'A written reply has been sent to your email address.',
    send_failed: 'The reply was approved but delivery failed. Staff have been notified.',
    closed: 'Closed.'
  };

  async function lookup(event) {
    event.preventDefault();
    error = null;
    result = null;
    loading = true;
    try {
      result = await api.complaintStatus(reference.trim(), email.trim());
    } catch (err) {
      error =
        err?.status === 404
          ? 'No complaint matches that reference and email address. Check both and try again.'
          : (err?.message ?? 'Lookup failed.');
    } finally {
      loading = false;
    }
  }
</script>

<div class="page page--narrow stack">
  <section class="card stack">
    <header>
      <h1>Check a complaint</h1>
      <p class="muted">
        Enter the reference we gave you together with the email address you used.
        Both are needed.
      </p>
    </header>

    <form onsubmit={lookup}>
      <label class="field">
        <span>Reference</span>
        <input
          type="text"
          bind:value={reference}
          placeholder="BG-BNK-2026-0001"
          class="mono"
          required
        />
      </label>

      <label class="field">
        <span>Email address used</span>
        <input type="email" bind:value={email} autocomplete="email" required />
      </label>

      <button class="btn-primary" type="submit" disabled={loading}>
        {#if loading}<Spinner label="Looking up" /> Looking up…{:else}Check status{/if}
      </button>
    </form>

    {#if error}
      <p class="banner banner--crit">{error}</p>
    {/if}

    {#if result}
      <div class="result stack" aria-live="polite">
        <div class="row row--between">
          <strong class="mono">{result.reference}</strong>
          <span class="faint">Received {dateTime(result.receivedAt)}</span>
        </div>
        <p class="banner banner--info">
          {PUBLIC_STATUS_TEXT[result.status] ?? label(STATUS_LABELS, result.status)}
        </p>
        <dl>
          <div>
            <dt>We will reply by</dt>
            <dd>{dateOnly(result.deadlineDate)}</dd>
          </div>
          <div>
            <dt>Reply sent</dt>
            <dd>{result.replySentAt ? dateTime(result.replySentAt) : 'Not yet'}</dd>
          </div>
        </dl>
      </div>
    {/if}
  </section>
</div>

<style>
  .result {
    border-top: 1px solid var(--border);
    padding-top: 16px;
  }

  dl {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 12px;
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
    font-weight: 600;
  }
</style>
