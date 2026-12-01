<script>
  import Chip from './Chip.svelte';
  import {
    FLAG_LABELS,
    FLAG_TONES,
    STATUS_LABELS,
    STATUS_TONES,
    label,
    severityTone
  } from '../lib/format.js';

  /** The chip row shown on both the queue and the case detail. */
  let { item, showStatus = true, showCategory = true } = $props();
</script>

<div class="chips">
  {#if showStatus}
    <Chip tone={STATUS_TONES[item.status] ?? 'neutral'}>
      {label(STATUS_LABELS, item.status)}
    </Chip>
  {/if}

  {#if showCategory && item.categoryLabel}
    <Chip tone="brand">{item.categoryLabel}</Chip>
  {/if}

  {#if item.severity}
    <Chip tone={severityTone(item.severity)} title="Severity">
      {item.severity}
    </Chip>
  {/if}

  {#if item.routing === 'human_required'}
    <Chip tone="warn" title="Routing">Human required</Chip>
  {/if}

  {#each item.regulatoryFlags ?? [] as flag (flag)}
    <Chip tone={FLAG_TONES[flag] ?? 'neutral'} title="Regulatory flag">
      {label(FLAG_LABELS, flag)}
    </Chip>
  {/each}
</div>

<style>
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
</style>
