<script>
  import { theme, applyTheme } from '../lib/stores.svelte.js';

  const OPTIONS = [
    { value: 'light', label: 'Light', icon: '☀' },
    { value: 'dark', label: 'Dark', icon: '☾' },
    { value: 'system', label: 'System', icon: '◐' }
  ];
</script>

<div class="toggle" role="group" aria-label="Colour theme">
  {#each OPTIONS as option (option.value)}
    <button
      class="btn-ghost btn-sm"
      class:active={theme.value === option.value}
      aria-pressed={theme.value === option.value}
      title={option.label}
      onclick={() => applyTheme(option.value)}
    >
      <span aria-hidden="true">{option.icon}</span>
      <span class="sr-only">{option.label}</span>
    </button>
  {/each}
</div>

<style>
  .toggle {
    display: inline-flex;
    gap: 2px;
    border: 1px solid var(--border);
    border-radius: var(--radius-sm);
    padding: 2px;
    background: var(--surface-2);
  }

  .active {
    background: var(--surface);
    color: var(--text);
    box-shadow: var(--shadow);
  }
</style>
