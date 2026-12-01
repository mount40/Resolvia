<script>
  import { onMount } from 'svelte';
  import { api } from '../lib/api.js';
  import { can, navigate, notifyError, toast } from '../lib/stores.svelte.js';
  import CaseChips from '../components/CaseChips.svelte';
  import Chip from '../components/Chip.svelte';
  import ConfirmDialog from '../components/ConfirmDialog.svelte';
  import SlaBox from '../components/SlaBox.svelte';
  import Spinner from '../components/Spinner.svelte';
  import {
    ACTION_LABELS,
    CHANNEL_LABELS,
    dateTime,
    label,
    relative,
    STATUS_LABELS
  } from '../lib/format.js';

  /** The triage console for one case: what the analyzer concluded, what it
   *  grounded that in, and the review actions available to this role. */

  let { caseId } = $props();

  let record = $state(null);
  let loading = $state(true);
  let draft = $state('');
  let draftDirty = $state(false);
  let busy = $state(null);
  let confirmOpen = $state(false);
  let note = $state('');
  let users = $state([]);
  let approvalTemplate = $state(null);

  /** AbortController for the in-flight analysis, so it can be cancelled. */
  let analysisAbort = null;

  async function load() {
    loading = true;
    try {
      record = await api.getCase(caseId);
      draft = record.customerDraft ?? '';
      draftDirty = false;
    } catch (error) {
      notifyError(error);
      record = null;
    } finally {
      loading = false;
    }
  }

  onMount(async () => {
    await load();
    if (can('case.assign')) {
      try {
        users = await api.users();
      } catch {
        users = [];
      }
    }
  });

  function apply(updated) {
    record = updated;
    draft = updated.customerDraft ?? '';
    draftDirty = false;
  }

  async function run(name, work, successMessage) {
    busy = name;
    try {
      const updated = await work();
      if (updated) apply(updated);
      if (successMessage) toast(successMessage);
    } catch (error) {
      if (error?.name !== 'AbortError') notifyError(error);
    } finally {
      busy = null;
    }
  }

  const analyze = () =>
    run(
      'analyze',
      () => {
        analysisAbort = new AbortController();
        return api.analyzeCase(record.id, { signal: analysisAbort.signal });
      },
      'Analysis re-run.'
    );

  function cancelAnalysis() {
    analysisAbort?.abort();
    analysisAbort = null;
    toast('Analysis cancelled.', 'warn');
  }

  const saveDraft = () =>
    run('save', () => api.saveDraft(record.id, draft), 'Draft saved.');

  const requestChanges = () =>
    run(
      'changes',
      () => api.requestChanges(record.id, note || 'Changes requested.'),
      'Sent back for rework.'
    ).then(() => (note = ''));

  const routeToCompliance = () =>
    run(
      'route',
      () => api.routeToCompliance(record.id, note || 'Routed for human handling.'),
      'Logged as routed to compliance.'
    ).then(() => (note = ''));

  const closeCase = () =>
    run('close', () => api.closeCase(record.id, note || 'Closed.'), 'Case closed.').then(
      () => (note = '')
    );

  const assign = (event) => {
    const userId = event.currentTarget.value || null;
    run('assign', () => api.assignCase(record.id, userId), 'Assignment updated.');
  };

  async function confirmApproval() {
    busy = 'approve';
    try {
      const updated = await api.approveCase(record.id, draft);
      apply(updated);
      confirmOpen = false;
      toast(`Reply approved and queued to ${updated.complainantEmail}.`);
    } catch (error) {
      confirmOpen = false;
      notifyError(error);
    } finally {
      busy = null;
    }
  }

  async function showApprovalTemplate() {
    try {
      approvalTemplate = await api.approvalTemplate(record.reference);
    } catch (error) {
      notifyError(error);
    }
  }

  const sentReply = $derived(record?.emails?.find((mail) => mail.kind === 'case_reply'));
  const canApproveNow = $derived(Boolean(record?.canApprove) && draft.trim().length > 0);
</script>

{#if loading}
  <div class="page"><div class="empty"><Spinner label="Loading case" /> Loading case…</div></div>
{:else if !record}
  <div class="page">
    <div class="empty">
      This case could not be loaded. It may not exist, or your role may not have
      access to it.
      <div class="row" style="justify-content:center;margin-top:12px">
        <button onclick={() => navigate('/admin/cases')}>Back to the queue</button>
      </div>
    </div>
  </div>
{:else}
  <div class="page stack">
    <header class="row row--between">
      <div>
        <button class="btn-ghost btn-sm" onclick={() => navigate('/admin/cases')}>
          ← Queue
        </button>
        <h1 class="mono ref">{record.reference}</h1>
        <p class="muted">
          {label(CHANNEL_LABELS, record.channel)} · received {dateTime(record.receivedAt)}
          ({relative(record.receivedAt)})
        </p>
      </div>
      <div class="row">
        {#if busy === 'analyze'}
          <button class="btn-danger" onclick={cancelAnalysis}>Stop</button>
        {/if}
        <button onclick={analyze} disabled={Boolean(busy)}>
          {#if busy === 'analyze'}<Spinner label="Analyzing" /> Analyzing…{:else}Re-run analysis{/if}
        </button>
      </div>
    </header>

    <CaseChips item={record} />

    {#if record.analysisErrorCode}
      <p class="banner banner--crit">
        <strong>Analysis failed ({record.analysisErrorCode}).</strong>
        {record.analysisErrorMessage}
      </p>
    {/if}

    <div class="split">
      <!-- Left column: what the customer said and what the analyzer made of it -->
      <div class="stack">
        <section class="card stack">
          <h2>Complaint</h2>
          <p class="prewrap complaint">{record.complaintText}</p>
          <dl class="meta">
            <div>
              <dt>Complainant</dt>
              <dd>
                {record.complainantName ?? '—'}
                <div class="faint mono">{record.complainantEmail}</div>
              </dd>
            </div>
            <div>
              <dt>Reply language</dt>
              <dd>{record.replyLanguage === 'bg' ? 'Български' : 'English'}</dd>
            </div>
            <div>
              <dt>Assigned to</dt>
              <dd>
                {#if can('case.assign')}
                  <select onchange={assign} disabled={Boolean(busy)}>
                    <option value="">Unassigned</option>
                    {#each users as user (user.id)}
                      <option value={user.id} selected={record.assignedTo?.includes(user.email)}>
                        {user.fullName}
                      </option>
                    {/each}
                  </select>
                {:else}
                  {record.assignedTo ?? 'Unassigned'}
                {/if}
              </dd>
            </div>
          </dl>
        </section>

        <section class="card stack">
          <h2>Regulatory deadline</h2>
          <SlaBox sla={record.sla} />
        </section>

        <section class="card stack">
          <div class="card__head">
            <h2>Basis</h2>
            {#if record.analyzerName}
              <span class="faint">
                {record.analyzerName}{record.analyzerModel ? ` · ${record.analyzerModel}` : ''}
                {#if record.confidence != null}
                  · {Math.round(record.confidence * 100)}% confidence
                {/if}
              </span>
            {/if}
          </div>

          <div class="basis">
            <span class="faint">Company policy relied on</span>
            {#if record.citedPolicyTitle && record.citedPolicyTitle !== 'No matching policy on file'}
              <strong>{record.citedPolicyTitle}</strong>
              {#if record.citedPolicyExcerpt}
                <blockquote>{record.citedPolicyExcerpt}</blockquote>
              {/if}
            {:else}
              <p class="banner banner--warn">
                No matching policy on file. The reply must not state a policy
                position — add a clause to the library and re-run, or handle this
                one manually.
              </p>
            {/if}
          </div>

          {#if record.internalSummary}
            <div class="basis">
              <span class="faint">Internal summary for the handler</span>
              <p class="prewrap">{record.internalSummary}</p>
            </div>
          {/if}
        </section>
      </div>

      <!-- Right column: the decision -->
      <div class="stack">
        {#if record.handlingPlan?.length}
          <section class="card stack">
            <div class="card__head">
              <h2>Suggested handling</h2>
              <span class="faint">Internal — never sent to the customer</span>
            </div>
            <p class="faint">
              {record.routing === 'human_required'
                ? 'How to work this case.'
                : 'Work through these before approving the draft.'}
            </p>

            <ol class="plan">
              {#each record.handlingPlan as step, index (index)}
                <li>
                  <h3>{step.title}</h3>
                  <p class="prewrap">{step.detail}</p>
                  {#if step.checklist?.length}
                    <ul class="plan__check">
                      {#each step.checklist as item, itemIndex (itemIndex)}
                        <li>{item}</li>
                      {/each}
                    </ul>
                  {/if}
                </li>
              {/each}
            </ol>

            {#if record.suggestedReply}
              <details class="starter">
                <summary>Suggested wording to adapt</summary>
                <p class="banner banner--warn">
                  A starting point only. It has not been approved and cannot be
                  sent from here — copy it, get the right sign-off, then paste it
                  into the reply.
                </p>
                <p class="prewrap starter__body">{record.suggestedReply}</p>
              </details>
            {/if}
          </section>
        {/if}

        {#if record.routing === 'human_required'}
          <section class="card stack">
            <h2>Human handling required</h2>
            <p class="banner banner--warn">
              No customer draft was generated for this case, and the console will
              not produce one. Handle it directly and log the outcome.
            </p>
            {#if record.handoffNote}
              <p class="prewrap handoff">{record.handoffNote}</p>
            {/if}

            {#if record.status !== 'closed'}
              <label class="field">
                <span>Note for the log</span>
                <textarea bind:value={note} rows="3" placeholder="What did you do?"></textarea>
              </label>
              <div class="row">
                <button
                  class="btn-primary"
                  onclick={routeToCompliance}
                  disabled={Boolean(busy)}
                >
                  {#if busy === 'route'}<Spinner label="Logging" />{/if}
                  Log as routed to compliance
                </button>
                {#if can('case.close')}
                  <button onclick={closeCase} disabled={Boolean(busy)}>Close case</button>
                {/if}
              </div>
            {:else}
              <p class="faint">Closed {dateTime(record.closedAt)}.</p>
            {/if}
          </section>
        {:else}
          <section class="card stack">
            <div class="card__head">
              <h2>Draft reply</h2>
              <Chip tone={record.status === 'sent' ? 'good' : 'brand'}>
                {label(STATUS_LABELS, record.status)}
              </Chip>
            </div>

            {#if record.status === 'sent'}
              <p class="banner banner--good">
                Approved by {record.approvedBy} on {dateTime(record.approvedAt)}
                ({record.approvalChannel}) and sent to
                <span class="mono">{record.complainantEmail}</span>.
              </p>
              <p class="prewrap sent-body">{sentReply?.bodyText ?? draft}</p>
            {:else}
              <label class="field">
                <span class="sr-only">Draft reply text</span>
                <textarea
                  bind:value={draft}
                  oninput={() => (draftDirty = true)}
                  rows="16"
                  disabled={Boolean(busy)}
                ></textarea>
              </label>

              {#if record.approvalBlockedReason}
                <p class="banner banner--warn">{record.approvalBlockedReason}</p>
              {/if}

              <div class="row row--between">
                <div class="row">
                  {#if can('case.edit_draft')}
                    <button onclick={saveDraft} disabled={Boolean(busy) || !draftDirty}>
                      {#if busy === 'save'}<Spinner label="Saving" />{/if} Save draft
                    </button>
                  {/if}
                  <button onclick={analyze} disabled={Boolean(busy)}>Regenerate</button>
                </div>
                <button
                  class="btn-primary"
                  onclick={() => (confirmOpen = true)}
                  disabled={!canApproveNow || Boolean(busy)}
                >
                  Approve &amp; send
                </button>
              </div>

              {#if draftDirty}
                <p class="faint">
                  Unsaved changes. Approving sends the text exactly as it appears
                  above.
                </p>
              {/if}
            {/if}
          </section>

          {#if record.status !== 'sent' && record.status !== 'closed'}
            <section class="card stack">
              <h2>Other actions</h2>
              <label class="field">
                <span>Note for the log</span>
                <textarea bind:value={note} rows="2"></textarea>
              </label>
              <div class="row">
                <button onclick={requestChanges} disabled={Boolean(busy)}>
                  Request changes
                </button>
                <button onclick={routeToCompliance} disabled={Boolean(busy)}>
                  Route to compliance
                </button>
                {#if can('case.close')}
                  <button class="btn-ghost" onclick={closeCase} disabled={Boolean(busy)}>
                    Close without replying
                  </button>
                {/if}
              </div>
            </section>
          {/if}
        {/if}

        <section class="card stack">
          <div class="card__head">
            <h2>Email</h2>
            <button class="btn-ghost btn-sm" onclick={showApprovalTemplate}>
              Approve-by-email format
            </button>
          </div>

          {#if approvalTemplate}
            <div class="template">
              <p class="banner banner--{approvalTemplate.enabled ? 'info' : 'warn'}">
                {approvalTemplate.enabled
                  ? 'Email approval is enabled on this deployment.'
                  : 'Email approval is disabled. Messages in this format are logged and rejected.'}
              </p>
              <p class="faint">{approvalTemplate.caveat}</p>
              <pre class="mono">To: {approvalTemplate.to}
Subject: {approvalTemplate.subject}

{approvalTemplate.body}</pre>
            </div>
          {/if}

          {#if record.emails.length === 0}
            <p class="empty">No email has been generated for this case yet.</p>
          {:else}
            <ul class="mails">
              {#each record.emails as mail (mail.id)}
                <li>
                  <div class="row row--between">
                    <strong>{mail.subject}</strong>
                    <Chip tone={mail.status === 'failed' ? 'crit' : mail.status === 'sent' ? 'good' : 'info'}>
                      {mail.status}
                    </Chip>
                  </div>
                  <div class="faint">
                    {mail.kind} · {mail.backend} · {dateTime(mail.createdAt)}
                  </div>
                  {#if mail.artifactPath}
                    <div class="faint mono path">{mail.artifactPath}</div>
                  {/if}
                  {#if mail.error}
                    <div class="banner banner--crit">{mail.error}</div>
                  {/if}
                  <details>
                    <summary>Show message body</summary>
                    <p class="prewrap body">{mail.bodyText}</p>
                  </details>
                </li>
              {/each}
            </ul>
          {/if}
        </section>

        <section class="card stack">
          <h2>Audit trail</h2>
          <ol class="audit">
            {#each record.auditTrail as event (event.id)}
              <li>
                <div class="row row--between">
                  <strong>{label(ACTION_LABELS, event.action)}</strong>
                  <span class="faint">{dateTime(event.createdAt)}</span>
                </div>
                <div class="faint">{event.actorLabel}</div>
                {#if Object.keys(event.detail ?? {}).length}
                  <details>
                    <summary>Detail</summary>
                    <pre class="mono">{JSON.stringify(event.detail, null, 2)}</pre>
                  </details>
                {/if}
              </li>
            {/each}
          </ol>
        </section>
      </div>
    </div>
  </div>

  <ConfirmDialog
    open={confirmOpen}
    title="Send this reply to the complainant?"
    confirmLabel="Approve and send"
    busy={busy === 'approve'}
    onconfirm={confirmApproval}
    oncancel={() => (confirmOpen = false)}
  >
    <p>
      The text in the draft box will be emailed to
      <strong class="mono">{record.complainantEmail}</strong> and the approval will
      be recorded against your account. This cannot be withdrawn.
    </p>
    <p>
      Confirm that you have read the reply, that it matches the cited policy, and
      that it promises no specific outcome.
    </p>
  </ConfirmDialog>
{/if}

<style>
  .ref {
    margin: 4px 0 2px;
  }

  .complaint {
    background: var(--surface-2);
    border-left: 3px solid var(--border-strong);
    padding: 12px 14px;
    border-radius: var(--radius-sm);
    margin: 0;
  }

  .meta {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
    gap: 12px;
    margin: 0;
  }

  .meta dt {
    font-size: 0.73rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--text-muted);
  }

  .meta dd {
    margin: 2px 0 0;
  }

  .basis {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  blockquote {
    margin: 4px 0 0;
    padding: 8px 12px;
    border-left: 3px solid var(--brand);
    background: var(--brand-soft);
    border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
    font-style: italic;
  }

  .handoff,
  .sent-body {
    background: var(--surface-2);
    padding: 12px 14px;
    border-radius: var(--radius-sm);
    margin: 0;
  }

  .plan {
    margin: 0;
    padding-left: 24px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  .plan > li {
    padding-left: 4px;
  }

  .plan > li::marker {
    color: var(--brand);
    font-weight: 700;
  }

  .plan h3 {
    margin: 0 0 4px;
    font-size: 0.95rem;
  }

  .plan p {
    margin: 0;
    font-size: 0.9rem;
    color: var(--text-muted);
  }

  .plan__check {
    margin: 8px 0 0;
    padding-left: 18px;
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 0.87rem;
  }

  .plan__check li::marker {
    color: var(--text-faint);
  }

  .starter summary {
    cursor: pointer;
    font-weight: 600;
    font-size: 0.9rem;
  }

  .starter__body {
    background: var(--surface-2);
    padding: 12px 14px;
    border-radius: var(--radius-sm);
    margin: 0;
    font-size: 0.9rem;
  }

  .mails,
  .audit {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .mails li,
  .audit li {
    border: 1px solid var(--border);
    border-radius: var(--radius-sm);
    padding: 10px 12px;
    background: var(--surface-2);
  }

  .path {
    word-break: break-all;
  }

  details summary {
    cursor: pointer;
    font-size: 0.85rem;
    color: var(--text-muted);
    margin-top: 6px;
  }

  pre {
    overflow-x: auto;
    background: var(--surface-3);
    padding: 10px;
    border-radius: var(--radius-sm);
    font-size: 0.8rem;
    margin: 6px 0 0;
  }

  .body {
    font-size: 0.88rem;
    margin: 6px 0 0;
  }

  .template pre {
    white-space: pre-wrap;
  }
</style>
