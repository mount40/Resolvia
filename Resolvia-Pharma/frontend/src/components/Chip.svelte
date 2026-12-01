<script>
  /** Small status pill. `tone` maps to the chip--* palette in app.css. */
  let { tone = 'neutral', title = null, children } = $props();
</script>

<span class="chip chip--{tone}" {title}>{@render children()}</span>
