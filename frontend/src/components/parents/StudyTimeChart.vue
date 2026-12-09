<script setup lang="ts">
/**
 * Time spent learning per day (or per month in the year view) as thin columns — one series, so one
 * colour and no legend (the heading names it). A column is chosen to show that day's (month's) work
 * below; choosing it again, or "Whole period" there, shows everything. Hover / focus shows its time.
 *
 * Keyboard and screen readers: one radio group with a single tab stop — the arrow keys move between
 * the columns (each named with its day and time), Space/Enter chooses. On a phone the 30 columns of a
 * month are narrower than a finger: the list below groups the same work by day, so nothing depends
 * on hitting one.
 */
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { calendarDay, durationLabel } from '@/lib/format'
import type { TimeBucket } from '@/types/session'

const props = defineProps<{ buckets: TimeBucket[]; bucket: 'day' | 'month'; selected: string | null }>()
const emit = defineEmits<{ (e: 'select', start: string | null): void }>()

const { t, d } = useI18n()

/** Top of the scale, in minutes: a round step just above the busiest column. */
const NICE_MINUTES = [5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 300, 480, 600, 900, 1200, 1800, 2400, 3600, 6000]

const columns = computed(() =>
  props.buckets.map((b) => {
    const seconds = b.lesson_seconds + b.quiz_seconds + b.review_seconds
    const day = calendarDay(b.start)
    const when = props.bucket === 'month' ? d(day, 'month') : d(day, 'weekday_day')
    const time = seconds > 0 ? durationLabel(seconds) : t('parents.time.none')
    return { start: b.start, seconds, when, label: `${when}: ${time}` }
  }),
)
const topMinutes = computed(() => {
  const most = Math.max(0, ...columns.value.map((c) => c.seconds)) / 60
  return NICE_MINUTES.find((m) => m >= most) ?? Math.ceil(most / 600) * 600
})
function heightPct(seconds: number): number {
  if (seconds <= 0) return 0
  // Even a minute stays visible (2%), never taller than the scale.
  return Math.min(100, Math.max(2, (seconds / 60 / topMinutes.value) * 100))
}

/** A few axis labels under their columns: a week every weekday, a month its ends and middle, a year
 *  every 3rd month (ending with this one). The outer ones sit flush with the plot's edges. */
const ticks = computed(() => {
  const n = columns.value.length
  const shown = (i: number) =>
    props.bucket === 'month' ? i % 3 === (n - 1) % 3 : n <= 7 || i === 0 || i === n - 1 || i === Math.floor((n - 1) / 2)
  return columns.value.flatMap((c, i) => {
    if (!shown(i)) return []
    const day = calendarDay(c.start)
    const text = props.bucket === 'month' ? d(day, 'month_short') : n <= 7 ? d(day, 'weekday_narrow') : d(day, 'day')
    const edge = n > 7 && props.bucket === 'day' ? (i === 0 ? 'start' : i === n - 1 ? 'end' : null) : null
    return [{ key: c.start, text, edge, left: `${((i + 0.5) / n) * 100}%` }]
  })
})

// ------------------------------------------------------------------ the one tab stop + arrow keys
const columnEls = ref<HTMLElement[]>([])
const hovered = ref<number | null>(null)
const focusIndex = computed(() => {
  const i = columns.value.findIndex((c) => c.start === props.selected)
  return i >= 0 ? i : columns.value.length - 1
})
function choose(i: number): void {
  const start = columns.value[i].start
  emit('select', start === props.selected ? null : start)
}
function onKey(e: KeyboardEvent, i: number): void {
  const last = columns.value.length - 1
  const next = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: last }[e.key]
  if (next === undefined) return
  e.preventDefault()
  const to = Math.min(last, Math.max(0, next))
  columnEls.value[to]?.focus()
  emit('select', columns.value[to].start)
}
const tip = computed(() => (hovered.value === null ? null : columns.value[hovered.value]))
</script>

<template>
  <div class="sa-tchart">
    <p class="sa-tchart__scale" aria-hidden="true">{{ durationLabel(topMinutes * 60) }}</p>
    <div
      class="sa-tchart__plot"
      role="radiogroup"
      :aria-label="t(bucket === 'month' ? 'parents.time_chart_month' : 'parents.time_chart_day')"
      @pointerleave="hovered = null"
    >
      <button
        v-for="(c, i) in columns"
        :key="c.start"
        ref="columnEls"
        type="button"
        role="radio"
        class="sa-tchart__col"
        :class="{ 'sa-tchart__col--chosen': c.start === selected, 'sa-tchart__col--dim': selected && c.start !== selected }"
        :aria-checked="c.start === selected"
        :aria-label="c.label"
        :tabindex="i === focusIndex ? 0 : -1"
        @click="choose(i)"
        @keydown="onKey($event, i)"
        @pointerenter="hovered = i"
        @focus="hovered = i"
        @blur="hovered = null"
      >
        <span class="sa-tchart__bar" :style="{ height: `${heightPct(c.seconds)}%` }" />
      </button>
      <p v-if="tip" class="sa-tchart__tip" aria-hidden="true">{{ tip.label }}</p>
    </div>
    <div class="sa-tchart__axis" aria-hidden="true">
      <span
        v-for="tick in ticks"
        :key="tick.key"
        class="sa-tchart__tick"
        :class="tick.edge && `sa-tchart__tick--${tick.edge}`"
        :style="tick.edge ? undefined : { left: tick.left }"
      >{{ tick.text }}</span>
    </div>
  </div>
</template>

<style scoped>
.sa-tchart {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
.sa-tchart__scale {
  margin: 0;
  font-size: 0.75rem;
  color: var(--color-ink-soft);
}
/* The plot: a hairline at the top of the scale and the baseline; columns grow from the baseline. */
.sa-tchart__plot {
  position: relative;
  display: flex;
  align-items: stretch;
  gap: 2px;
  height: 8.5rem;
  border-top: 1px solid var(--color-line);
  border-bottom: 1px solid var(--color-line);
}
.sa-tchart__col {
  position: relative;
  display: flex;
  flex: 1 1 0;
  align-items: flex-end;
  justify-content: center;
  min-width: 0;
  padding: 0;
  border: 0;
  background: none;
  cursor: pointer;
}
.sa-tchart__col:hover,
.sa-tchart__col:focus-visible {
  background: var(--color-surface-2);
}
.sa-tchart__col:focus-visible {
  outline: 2px solid var(--color-primary);
  outline-offset: 1px;
}
.sa-tchart__bar {
  display: block;
  width: 100%;
  max-width: 24px;
  border-radius: 4px 4px 0 0;
  background: var(--color-primary);
}
/* The chosen column is also marked by its tick below and named in the list heading — not colour alone. */
.sa-tchart__col--dim .sa-tchart__bar {
  background: color-mix(in srgb, var(--color-primary) 35%, var(--color-surface));
}
.sa-tchart__col--chosen {
  background: var(--color-bg-tint);
}
.sa-tchart__col--chosen::after {
  content: '';
  position: absolute;
  bottom: -5px;
  left: 50%;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--color-ink);
  transform: translateX(-50%);
}
.sa-tchart__tip {
  position: absolute;
  top: 0.25rem;
  left: 50%;
  margin: 0;
  padding: 0.2rem 0.55rem;
  border-radius: var(--radius-pill);
  background: var(--color-ink);
  color: var(--color-surface);
  font-size: 0.8rem;
  font-weight: 600;
  white-space: nowrap;
  transform: translateX(-50%);
  pointer-events: none;
}
.sa-tchart__axis {
  position: relative;
  height: 1.1rem;
  margin-top: 0.2rem;
}
.sa-tchart__tick {
  position: absolute;
  top: 0;
  font-size: 0.72rem;
  line-height: 1.2;
  white-space: nowrap;
  color: var(--color-ink-soft);
  transform: translateX(-50%);
}
.sa-tchart__tick--start {
  left: 0;
  transform: none;
}
.sa-tchart__tick--end {
  right: 0;
  transform: none;
}
</style>
