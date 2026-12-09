<script setup lang="ts">
/**
 * LoadingView — the playful "we're building it" screen. Drives generation via useGeneration
 * (which wraps the frozen generation store + SSE). Shows an animated mascot/spinner, a live
 * checklist of plan sections that tick off as `section` SSE events arrive, an accessible
 * progress bar, and rotating encouraging copy. Navigates to /lesson or /test on ready. Every way
 * this can fail (couldn't start, the server reported a failure, the connection dropped and polling
 * couldn't recover, far too slow) ends in a friendly, localized reason with Retry — never an endless
 * spinner. All motion is reduced-motion aware.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'

import SaButton from '@/components/common/SaButton.vue'
import ProgressBar from '@/components/common/ProgressBar.vue'
import SaIcon from '@/components/common/SaIcon.vue'
import { useGeneration } from '@/composables/useGeneration'
import { useReducedMotion } from '@/composables/useReducedMotion'

const props = defineProps<{ sessionId: string }>()
const { t, tm } = useI18n()
const router = useRouter()
const { reduced } = useReducedMotion()

const g = useGeneration(props.sessionId)

// Rotating encouragement messages (only when motion is allowed; otherwise a single steady line).
const encouragements = [
  'loading.cheer_1',
  'loading.cheer_2',
  'loading.cheer_3',
  'loading.cheer_4',
]
const cheerIdx = ref(0)

// "Víš, že…?" — something to read during the 30-60 s a lesson takes to build. A random start so a
// returning child doesn't always see the same first fact; the child can tap for another.
const facts = computed<string[]>(() => {
  const raw = tm('loading.fact_list') as unknown
  return Array.isArray(raw) ? (raw as string[]) : []
})
const factIdx = ref(Math.floor(Math.random() * 1000))
const fact = computed(() => (facts.value.length ? facts.value[factIdx.value % facts.value.length] : ''))
function nextFact() {
  factIdx.value++
}
let cheerTimer: ReturnType<typeof setInterval> | null = null

const headline = computed(() => {
  switch (g.phase.value) {
    case 'ready':
      return t('loading.almost')
    case 'planning':
      return t('loading.planning')
    case 'building':
      return g.resultMode.value === 'test' ? t('loading.building_test') : t('loading.thinking')
    case 'error':
      return t('loading.error_title')
    default:
      return t('loading.starting')
  }
})

// Navigate the moment we know where to go.
watch(
  () => g.destination.value,
  (dest) => {
    if (dest) router.replace(dest)
  },
)

// The reason, in words a child understands (the server's own message is never shown).
const errorText = computed(() => t(`loading.err_${g.errorCode.value ?? 'failed'}`))
// Retrying can't help with today's budget or a lesson that doesn't exist — offer a way on instead.
const canRetry = computed(() => g.errorCode.value !== 'budget' && g.errorCode.value !== 'not_found')
const retrying = ref(false)

function startCheers() {
  if (reduced.value || cheerTimer) return
  cheerTimer = setInterval(() => {
    cheerIdx.value = (cheerIdx.value + 1) % encouragements.length
  }, 3200)
}
function stopCheers() {
  if (cheerTimer) clearInterval(cheerTimer)
  cheerTimer = null
}

async function retry() {
  if (retrying.value) return
  retrying.value = true
  startCheers()
  try {
    await g.retry()
  } finally {
    retrying.value = false
  }
}

onMounted(() => {
  void g.begin() // never rejects: failures surface as g.isError + g.errorCode
  startCheers()
})

watch(
  () => g.isError.value,
  (err) => {
    if (err) stopCheers()
  },
)

// Leaving the screen: no timer may keep ticking (the generation stream is closed by useGeneration).
onBeforeUnmount(stopCheers)
</script>

<template>
  <section class="sa-loading">
    <!-- ERROR STATE -->
    <template v-if="g.isError.value">
      <div class="sa-loading__mascot sa-loading__mascot--sad" aria-hidden="true">😟</div>
      <div role="alert" class="sa-loading__alert">
        <h2 class="sa-loading__title">{{ headline }}</h2>
        <p class="sa-loading__sub">{{ errorText }}</p>
      </div>
      <div class="sa-loading__actions">
        <SaButton v-if="canRetry" variant="primary" icon="sparkle" :loading="retrying" @click="retry">
          {{ t('common.retry') }}
        </SaButton>
        <SaButton v-else-if="g.errorCode.value === 'budget'" variant="primary" icon="books" :to="{ name: 'history' }">
          {{ t('loading.my_lessons') }}
        </SaButton>
        <SaButton :variant="canRetry || g.errorCode.value === 'budget' ? 'ghost' : 'primary'" icon="home" to="/">
          {{ t('common.back') }}
        </SaButton>
      </div>
    </template>

    <!-- WORKING / READY STATE -->
    <template v-else>
      <div
        class="sa-loading__mascot"
        :class="{ 'sa-loading__mascot--bob': !reduced }"
        aria-hidden="true"
      >
        {{ g.isReady.value ? '🎉' : '🧠' }}
      </div>

      <h2 class="sa-loading__title">{{ headline }}</h2>

      <!-- aria-live so screen-reader users hear the encouragement update -->
      <p class="sa-loading__sub" role="status" aria-live="polite">
        {{ t(encouragements[cheerIdx]) }}
      </p>

      <div class="sa-loading__bar">
        <ProgressBar
          :indeterminate="g.progressPct.value === null"
          :value="g.progressPct.value ?? 0"
          tone="primary"
          size="lg"
          :label="t('loading.progress_label')"
        />
      </div>

      <!-- Something to do while waiting. -->
      <div v-if="fact" class="sa-card sa-loading__fact">
        <p class="sa-loading__fact-title"><SaIcon name="hint" :size="18" /> {{ t('loading.fact_title') }}</p>
        <p class="sa-loading__fact-text" aria-live="polite">{{ fact }}</p>
        <button type="button" class="sa-loading__fact-next" @click="nextFact">{{ t('loading.fact_next') }}</button>
      </div>

      <!-- Live checklist of plan sections (ticks off as `section` events arrive). -->
      <ul v-if="g.checklist.value.length" class="sa-loading__list" :aria-label="t('loading.plan_label')">
        <li
          v-for="s in g.checklist.value"
          :key="s.ordinal"
          class="sa-loading__item"
          :class="{ 'sa-loading__item--done': s.done }"
        >
          <span class="sa-loading__tick" aria-hidden="true">{{ s.done ? '✓' : '○' }}</span>
          <span class="sa-loading__item-label">{{ s.title || s.kind }}</span>
          <span v-if="s.done" class="sr-only">{{ t('loading.section_done') }}</span>
        </li>
      </ul>
    </template>
  </section>
</template>

<style scoped>
.sa-loading {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 1rem;
  padding: 3rem 0 4rem;
  text-align: center;
}
.sa-loading__fact {
  width: 100%;
  max-width: 30rem;
  padding: 0.9rem 1rem;
  text-align: left;
  border-left: 4px solid var(--color-sun);
}
.sa-loading__fact-title {
  margin: 0 0 0.3rem;
  font-weight: 700;
}
.sa-loading__fact-text {
  margin: 0;
}
.sa-loading__fact-next {
  min-height: var(--tap-min);
  margin-top: 0.3rem;
  padding: 0 0.2rem;
  border: 0;
  background: none;
  font: inherit;
  font-weight: 600;
  color: var(--color-primary);
  text-decoration: underline;
  cursor: pointer;
}
.sa-loading__mascot {
  font-size: 3.5rem;
  line-height: 1;
}
.sa-loading__mascot--bob {
  animation: sa-bob 2.4s ease-in-out infinite;
}
.sa-loading__title {
  font-size: 1.4rem;
  font-weight: 800;
}
.sa-loading__alert {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.5rem;
}
.sa-loading__sub {
  margin: 0;
  color: var(--color-ink-soft);
  max-width: 36ch;
}
.sa-loading__bar {
  width: 100%;
  max-width: 24rem;
}
.sa-loading__list {
  width: 100%;
  max-width: 24rem;
  list-style: none;
  margin: 0.5rem 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  text-align: start;
}
.sa-loading__item {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  padding: 0.5rem 0.75rem;
  border-radius: var(--radius-btn);
  background: var(--color-surface-2);
  color: var(--color-ink-soft);
  transition: background 0.25s ease, color 0.25s ease;
}
.sa-loading__item--done {
  background: color-mix(in srgb, var(--color-mint) 14%, var(--color-surface));
  color: var(--color-ink);
  font-weight: 600;
}
.sa-loading__tick {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.4rem;
  height: 1.4rem;
  flex: none;
  border-radius: var(--radius-pill);
  font-size: 0.85rem;
}
.sa-loading__item--done .sa-loading__tick {
  background: var(--color-mint);
  color: var(--color-on-mint);
}
.sa-loading__item-label {
  text-transform: capitalize;
}
.sa-loading__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.6rem;
  justify-content: center;
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
@keyframes sa-bob {
  0%,
  100% {
    transform: translateY(0);
  }
  50% {
    transform: translateY(-10px);
  }
}
:root[data-reduced-motion='true'] .sa-loading__mascot--bob,
:root[data-reduced-motion='true'] .sa-loading__item {
  animation: none;
  transition: none;
}
</style>
