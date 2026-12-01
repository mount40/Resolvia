<script>
  import Chip from './Chip.svelte';
  import { dateOnly, daysRemainingText, URGENCY_TONES } from '../lib/format.js';

  /** Renders the computed regulatory deadline for one case. */
  let { sla, compact = false } = $props();

  const tone = $derived(URGENCY_TONES[sla?.urgency] ?? 'neutral');
</script>

{#if sla}
  <div class="sla sla--{tone}" class:compact>
    <div class="sla__head">
      <div>
        <div class="sla__date">{dateOnly(sla.deadlineDate)}</div>
        <div class="sla__days">{daysRemainingText(sla)}</div>
      </div>
      <Chip {tone}>
        {sla.urgency === 'breached' ? 'Overdue' : sla.urgency}
      </Chip>
    </div>

    {#if !compact}
      <dl class="sla__meta">
        <div>
          <dt>Standard deadline</dt>
          <dd>{sla.deadlineDays} {sla.dayBasis} days from receipt</dd>
        </div>
        <div>
          <dt>Escalation</dt>
          <dd>
            {sla.escalationBody}
            {#if !sla.customerEscalatable}
              <span class="faint"> — internal only, never offered to the customer</span>
            {/if}
          </dd>
        </div>
        <div>
          <dt>Applicable law</dt>
          <dd>{sla.applicableLaw}</dd>
        </div>
      </dl>

      {#if sla.secondaryNote}
        <p class="banner banner--info sla__ceiling">{sla.secondaryNote}</p>
      {/if}
    {/if}
  </div>
{/if}

<style>
  .sla {
    border: 1px solid var(--border-strong);
    border-left-width: 4px;
    border-radius: var(--radius-sm);
    padding: 12px 14px;
    background: var(--surface-2);
  }

  .sla--good {
    border-left-color: var(--good);
  }
  .sla--warn {
    border-left-color: var(--warn);
  }
  .sla--crit {
    border-left-color: var(--crit);
  }

  .sla__head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
  }

  .sla__date {
    font-size: 1.15rem;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
  }

  .sla__days {
    color: var(--text-muted);
    font-size: 0.87rem;
  }

  .sla__meta {
    margin: 12px 0 0;
    display: grid;
    gap: 8px;
  }

  .sla__meta dt {
    font-size: 0.73rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--text-muted);
  }

  .sla__meta dd {
    margin: 2px 0 0;
    font-size: 0.88rem;
  }

  .sla__ceiling {
    margin: 12px 0 0;
  }
</style>
