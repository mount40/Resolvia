<script>
  import { onMount } from 'svelte';
  import {
    can,
    initRouter,
    initTheme,
    match,
    navigate,
    refreshSession,
    route,
    session,
    signOut
  } from './lib/stores.svelte.js';

  import StatusPill from './components/StatusPill.svelte';
  import ThemeToggle from './components/ThemeToggle.svelte';
  import Toasts from './components/Toasts.svelte';
  import Spinner from './components/Spinner.svelte';

  import AdminLogin from './routes/AdminLogin.svelte';
  import AuditLog from './routes/AuditLog.svelte';
  import CaseDetail from './routes/CaseDetail.svelte';
  import CaseQueue from './routes/CaseQueue.svelte';
  import ComplaintForm from './routes/ComplaintForm.svelte';
  import Dashboard from './routes/Dashboard.svelte';
  import MailConsole from './routes/MailConsole.svelte';
  import PolicyLibrary from './routes/PolicyLibrary.svelte';
  import StatusLookup from './routes/StatusLookup.svelte';
  import SystemStatus from './routes/SystemStatus.svelte';

  onMount(() => {
    initTheme();
    initRouter();
    refreshSession();
  });

  /** Split "/admin/cases?status=x" into its path and query parts. */
  const parsed = $derived.by(() => {
    const [path, search] = route.path.split('?');
    return { path, params: Object.fromEntries(new URLSearchParams(search ?? '')) };
  });

  const isAdminArea = $derived(parsed.path.startsWith('/admin'));
  const caseParams = $derived(match('/admin/cases/:id', parsed.path));

  const PUBLIC_NAV = [
    { path: '/', label: 'Submit a complaint' },
    { path: '/status', label: 'Check status' }
  ];

  const ADMIN_NAV = [
    { path: '/admin', label: 'Dashboard', permission: 'case.view' },
    { path: '/admin/cases', label: 'Cases', permission: 'case.view' },
    { path: '/admin/policies', label: 'Policy library', permission: 'policy.view' },
    { path: '/admin/mail', label: 'Mail', permission: 'mail.view' },
    { path: '/admin/audit', label: 'Audit log', permission: 'audit.view' },
    { path: '/admin/system', label: 'System', permission: 'settings.view' }
  ];

  const visibleAdminNav = $derived(ADMIN_NAV.filter((item) => can(item.permission)));

  const isActive = (path) =>
    path === '/admin' ? parsed.path === '/admin' : parsed.path.startsWith(path);
</script>

<div class="shell">
  <header class="topbar">
    <div class="topbar__inner">
      <button class="brand" onclick={() => navigate(isAdminArea ? '/admin' : '/')}>
        <span class="brand__mark" aria-hidden="true">R</span>
        <span class="brand__text">
          <strong>Resolvia</strong>
          <span class="faint">Demo Pharma · Complaint Aide</span>
        </span>
      </button>

      <nav aria-label="Primary">
        {#if isAdminArea && session.user}
          {#each visibleAdminNav as item (item.path)}
            <button
              class="navlink"
              class:active={isActive(item.path)}
              onclick={() => navigate(item.path)}
            >
              {item.label}
            </button>
          {/each}
        {:else}
          {#each PUBLIC_NAV as item (item.path)}
            <button
              class="navlink"
              class:active={parsed.path === item.path}
              onclick={() => navigate(item.path)}
            >
              {item.label}
            </button>
          {/each}
        {/if}
      </nav>

      <div class="topbar__right">
        {#if isAdminArea}<StatusPill />{/if}
        <ThemeToggle />
        {#if session.user}
          <div class="who">
            <span class="who__name">{session.user.fullName}</span>
            <span class="faint">{session.user.role}</span>
          </div>
          <button class="btn-ghost btn-sm" onclick={signOut}>Sign out</button>
        {:else if !isAdminArea}
          <button class="btn-ghost btn-sm" onclick={() => navigate('/admin')}>
            Staff sign-in
          </button>
        {/if}
      </div>
    </div>
  </header>

  <main>
    {#if parsed.path === '/'}
      <ComplaintForm />
    {:else if parsed.path === '/status'}
      <StatusLookup />
    {:else if session.loading}
      <div class="page"><div class="empty"><Spinner label="Checking session" /> Checking your session…</div></div>
    {:else if !session.user}
      <AdminLogin />
    {:else if caseParams}
      {#key caseParams.id}
        <CaseDetail caseId={caseParams.id} />
      {/key}
    {:else if parsed.path === '/admin/cases'}
      {#key route.path}
        <CaseQueue initialFilters={parsed.params} />
      {/key}
    {:else if parsed.path === '/admin/policies'}
      <PolicyLibrary />
    {:else if parsed.path === '/admin/mail'}
      <MailConsole />
    {:else if parsed.path === '/admin/audit'}
      <AuditLog />
    {:else if parsed.path === '/admin/system'}
      <SystemStatus />
    {:else if parsed.path === '/admin'}
      <Dashboard />
    {:else}
      <div class="page">
        <div class="empty">
          Nothing lives at <code class="mono">{parsed.path}</code>.
          <div class="row" style="justify-content:center;margin-top:12px">
            <button onclick={() => navigate('/')}>Public form</button>
            <button onclick={() => navigate('/admin')}>Admin panel</button>
          </div>
        </div>
      </div>
    {/if}
  </main>
</div>

<Toasts />

<style>
  .topbar {
    position: sticky;
    top: env(safe-area-inset-top, 0px);
    z-index: 30;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
  }

  .topbar__inner {
    max-width: var(--max-width);
    margin: 0 auto;
    padding: 10px 20px;
    display: flex;
    align-items: center;
    gap: 16px;
    flex-wrap: wrap;
  }

  .brand {
    display: flex;
    align-items: center;
    gap: 9px;
    background: none;
    border: none;
    padding: 0;
    color: inherit;
  }

  .brand__mark {
    width: 30px;
    height: 30px;
    border-radius: 8px;
    background: var(--brand);
    color: var(--on-brand);
    display: grid;
    place-items: center;
    font-weight: 800;
    flex: none;
  }

  .brand__text {
    display: flex;
    flex-direction: column;
    line-height: 1.1;
    text-align: left;
  }

  .brand__text .faint {
    font-size: 0.72rem;
  }

  nav {
    display: flex;
    gap: 2px;
    flex: 1;
    flex-wrap: wrap;
  }

  .navlink {
    background: none;
    border: none;
    color: var(--text-muted);
    padding: 6px 10px;
    border-radius: var(--radius-sm);
    font-size: 0.9rem;
  }

  .navlink:hover {
    background: var(--surface-2);
    color: var(--text);
  }

  .navlink.active {
    background: var(--brand-soft);
    color: var(--brand-strong);
  }

  .topbar__right {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }

  .who {
    display: flex;
    flex-direction: column;
    line-height: 1.15;
    text-align: right;
  }

  .who__name {
    font-size: 0.85rem;
    font-weight: 650;
  }

  .who .faint {
    font-size: 0.72rem;
  }

  main {
    flex: 1;
  }

  @media (max-width: 800px) {
    .topbar__inner {
      padding: 10px 14px;
      gap: 10px;
    }

    nav {
      order: 3;
      width: 100%;
      overflow-x: auto;
      flex-wrap: nowrap;
    }

    .navlink {
      white-space: nowrap;
    }

    .who {
      display: none;
    }
  }
</style>
