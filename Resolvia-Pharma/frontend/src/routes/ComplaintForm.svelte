<script>
  import { onMount } from 'svelte';
  import { api } from '../lib/api.js';
  import { navigate, notifyError } from '../lib/stores.svelte.js';
  import Spinner from '../components/Spinner.svelte';

  /** The public complaint form.
   *
   *  The email address is mandatory: it is the only channel the approved
   *  reply is delivered on, and the only way the submitter can later look
   *  their case up. */

  const MIN_LENGTH = 30;

  let email = $state('');
  let fullName = $state('');
  let complaint = $state('');
  let language = $state('bg');
  let consent = $state(false);

  let samples = $state([]);
  let submitting = $state(false);
  let receipt = $state(null);
  let fieldErrors = $state({});

  const charCount = $derived(complaint.trim().length);
  const tooShort = $derived(charCount > 0 && charCount < MIN_LENGTH);

  onMount(async () => {
    try {
      samples = await api.publicSamples();
    } catch {
      // The picker is a convenience; the form works without it.
      samples = [];
    }
  });

  function useSample(event) {
    const sample = samples.find((item) => item.id === event.currentTarget.value);
    if (sample) complaint = sample.text;
    event.currentTarget.value = '';
  }

  function validate() {
    const errors = {};
    if (!email.trim()) errors.email = 'An email address is required.';
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim()))
      errors.email = 'Enter a valid email address.';
    if (charCount < MIN_LENGTH)
      errors.complaint = `Please describe the issue in at least ${MIN_LENGTH} characters.`;
    if (!consent) errors.consent = 'We need your consent to reply by email.';
    fieldErrors = errors;
    return Object.keys(errors).length === 0;
  }

  async function submit(event) {
    event.preventDefault();
    if (!validate()) return;

    submitting = true;
    try {
      receipt = await api.submitComplaint({
        email: email.trim(),
        fullName: fullName.trim() || null,
        complaint: complaint.trim(),
        language,
        consent
      });
    } catch (error) {
      notifyError(error);
    } finally {
      submitting = false;
    }
  }

  function startAnother() {
    receipt = null;
    complaint = '';
    consent = false;
    fieldErrors = {};
  }
</script>

<div class="page page--narrow stack">
  {#if receipt}
    <section class="card stack" aria-live="polite">
      <h1>Complaint registered</h1>
      <p class="muted">{receipt.message}</p>

      <div class="reference">
        <span class="faint">Your reference</span>
        <strong class="mono">{receipt.reference}</strong>
      </div>

      {#if receipt.acknowledgementSent}
        <p class="banner banner--good">
          An acknowledgement of receipt has been sent to <strong>{email}</strong>. It
          confirms registration only — the reply on the substance of your complaint
          follows once a member of staff has reviewed and approved it.
        </p>
      {/if}

      <p class="faint">
        Keep the reference. You can check progress on the status page using the
        reference together with the email address you submitted.
      </p>

      <div class="row">
        <button class="btn-primary" onclick={() => navigate('/status')}>
          Check status
        </button>
        <button onclick={startAnother}>Submit another complaint</button>
      </div>
    </section>
  {:else}
    <section class="card stack">
      <header>
        <h1>Submit a complaint</h1>
        <p class="muted">
          Tell us what happened with one of our products. We register every complaint, classify it, and reply
          in writing within the applicable regulatory deadline. Nothing is sent to you
          automatically — a member of staff reviews and approves every reply.
        </p>
      </header>

      <form onsubmit={submit} novalidate>
        <div class="two-up">
          <label class="field">
            <span>Email address <span class="req">*</span></span>
            <input
              type="email"
              bind:value={email}
              autocomplete="email"
              placeholder="name@example.com"
              aria-invalid={Boolean(fieldErrors.email)}
              aria-describedby={fieldErrors.email ? 'err-email' : 'hint-email'}
              required
            />
            {#if fieldErrors.email}
              <small id="err-email" class="error">{fieldErrors.email}</small>
            {:else}
              <small id="hint-email" class="faint">We reply to this address.</small>
            {/if}
          </label>

          <label class="field">
            <span>Full name</span>
            <input type="text" bind:value={fullName} autocomplete="name" />
            <small class="faint">Optional — helps us address the reply.</small>
          </label>
        </div>

        <label class="field">
          <span>Preferred reply language</span>
          <select bind:value={language}>
            <option value="bg">Български</option>
            <option value="en">English</option>
          </select>
        </label>

        {#if samples.length}
          <label class="field">
            <span>Prefill with a sample complaint</span>
            <select onchange={useSample}>
              <option value="">— choose a sample —</option>
              {#each samples as sample (sample.id)}
                <option value={sample.id}>{sample.label}</option>
              {/each}
            </select>
            <small class="faint">
              Demo aid: fills the box below with a fictional Bulgarian complaint.
            </small>
          </label>
        {/if}

        <label class="field">
          <span>What happened? <span class="req">*</span></span>
          <textarea
            bind:value={complaint}
            rows="10"
            placeholder="Describe the problem: which product, what you noticed, and when. Include the batch number and expiry date printed on the pack if you have them."
            aria-invalid={Boolean(fieldErrors.complaint)}
            aria-describedby="hint-complaint"
          ></textarea>
          <small
            id="hint-complaint"
            class:error={Boolean(fieldErrors.complaint) || tooShort}
            class:faint={!fieldErrors.complaint && !tooShort}
          >
            {#if fieldErrors.complaint}
              {fieldErrors.complaint}
            {:else}
              {charCount} characters — at least {MIN_LENGTH} needed.
            {/if}
          </small>
        </label>

        <label class="checkbox field">
          <input type="checkbox" bind:checked={consent} />
          <span>
            I agree that the manufacturer may contact me at the email address above about
            this complaint. <span class="req">*</span>
            {#if fieldErrors.consent}
              <br /><small class="error">{fieldErrors.consent}</small>
            {/if}
          </span>
        </label>

        <div class="row row--between">
          <small class="faint">Include the product name, batch number and expiry date if you have them. Do not attach prescriptions or medical records.</small>
          <button class="btn-primary" type="submit" disabled={submitting}>
            {#if submitting}
              <Spinner label="Submitting" /> Submitting…
            {:else}
              Submit complaint
            {/if}
          </button>
        </div>
      </form>
    </section>
  {/if}

</div>

<style>
  .two-up {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 0 14px;
  }

  @media (max-width: 800px) {
    .two-up {
      grid-template-columns: minmax(0, 1fr);
    }
  }

  .req {
    color: var(--crit);
  }

  .error {
    color: var(--crit);
    font-size: 0.82rem;
  }

  .reference {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 12px 14px;
    border: 1px solid var(--brand);
    background: var(--brand-soft);
    border-radius: var(--radius-sm);
  }

  .reference strong {
    font-size: 1.3rem;
    letter-spacing: 0.02em;
    color: var(--brand-strong);
  }

</style>
