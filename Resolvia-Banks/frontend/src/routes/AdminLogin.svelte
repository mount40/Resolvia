<script>
  import { navigate, signIn, toast } from '../lib/stores.svelte.js';
  import Spinner from '../components/Spinner.svelte';

  let email = $state('');
  let password = $state('');
  let busy = $state(false);
  let error = $state(null);

  /** Matches the accounts seeded by backend/app/seed.py. */
  const DEMO_ACCOUNTS = [
    { email: 'agent@resolvia.invalid', role: 'Complaints agent' },
    { email: 'compliance@resolvia.invalid', role: 'Compliance reviewer' },
    { email: 'dpo@resolvia.invalid', role: 'Data Protection Officer' },
    { email: 'admin@resolvia.invalid', role: 'Administrator' }
  ];

  async function submit(event) {
    event.preventDefault();
    error = null;
    busy = true;
    try {
      const user = await signIn(email.trim(), password);
      toast(`Signed in as ${user.fullName}.`);
      navigate('/admin');
    } catch (err) {
      error = err?.message ?? 'Sign-in failed.';
    } finally {
      busy = false;
    }
  }

  function prefill(account) {
    email = account.email;
    password = 'resolvia-demo';
  }
</script>

<div class="page page--narrow stack">
  <section class="card stack">
    <header>
      <h1>Sign in</h1>
      <p class="muted">
        The complaints console is restricted. Roles differ in what they can see and
        do — only a compliance reviewer or an administrator can approve a reply.
      </p>
    </header>

    <form onsubmit={submit}>
      <label class="field">
        <span>Email address</span>
        <input type="email" bind:value={email} autocomplete="username" required />
      </label>
      <label class="field">
        <span>Password</span>
        <input
          type="password"
          bind:value={password}
          autocomplete="current-password"
          required
        />
      </label>

      {#if error}
        <p class="banner banner--crit">{error}</p>
      {/if}

      <button class="btn-primary" type="submit" disabled={busy}>
        {#if busy}<Spinner label="Signing in" /> Signing in…{:else}Sign in{/if}
      </button>
    </form>
  </section>

  <section class="card stack">
    <h2>Demo accounts</h2>
    <p class="faint">
      Seeded on first start with the password
      <code class="mono">resolvia-demo</code>, configurable through
      <code class="mono">RESOLVIA_SEED_DEMO_PASSWORD</code>. Turn seeding off with
      <code class="mono">RESOLVIA_SEED_DEMO_USERS=false</code> before any real
      deployment.
    </p>
    <ul class="accounts">
      {#each DEMO_ACCOUNTS as account (account.email)}
        <li>
          <button class="btn-ghost btn-sm" onclick={() => prefill(account)}>
            <span class="mono">{account.email}</span>
            <span class="faint"> — {account.role}</span>
          </button>
        </li>
      {/each}
    </ul>
  </section>
</div>

<style>
  .accounts {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .accounts button {
    width: 100%;
    text-align: left;
    font-weight: 500;
  }
</style>
