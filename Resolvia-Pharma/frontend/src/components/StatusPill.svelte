<script>
  import { onMount } from 'svelte';
  import { api } from '../lib/api.js';

  /** Analyzer capability state: connecting / ready / off. */
  let state = $state('connecting');
  let detail = $state('Contacting the Resolvia API…');
  let model = $state('');
  let drafting = $state('');

  onMount(async () => {
    try {
      const health = await api.health();
      state = health.analyzer.state;
      model = health.analyzer.model;
      drafting = health.analyzer.drafting;
      detail = health.analyzer.message;
    } catch (error) {
      state = 'off';
      detail = error?.message ?? 'The API is unreachable.';
    }
  });

  const tone = $derived(
    { ready: 'good', connecting: 'info', degraded: 'warn', off: 'crit' }[state] ??
      'neutral'
  );

  // "degraded" means the offline fallback is drafting from templates rather
  // than generating replies. That is the difference a reviewer needs to see
  // before they trust a draft, so it goes in the label, not just the tooltip.
  const label = $derived(
    { ready: model, connecting: 'connecting…', degraded: 'fallback — templated drafts', off: 'unavailable' }[
      state
    ] ?? state
  );
</script>

<span class="pill chip chip--{tone}" title={detail}>
  <span class="dot" aria-hidden="true"></span>
  AI: {label}
</span>

<style>
  .pill {
    font-weight: 650;
  }

  .dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: currentColor;
    flex: none;
  }
</style>
