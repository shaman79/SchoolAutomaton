<script setup lang="ts">
/**
 * Home: the tasks a parent gave that aren't finished yet, in ONE compact list at the top — they are
 * what is genuinely waiting, and the card goes away once they are done (or the parent takes them
 * back). The learner's own unfinished lesson/quiz is not here: it is a quiet row below the box for
 * something new (ContinueRow). Each row is a single tap: what it is, how far they are, and what
 * tapping does ("Continue" / "Start" / "Getting ready…"). A ready task opens the lesson/quiz; one
 * still being prepared — or that couldn't be — goes through the loading screen, which waits for it or
 * tries again. Started ones come first, then in the order given. Three rows show; the rest fold away,
 * so the box for something new stays in reach. Homework and tests from the child's school say when
 * they are due.
 * A lesson task can be marked finished (✓, then "Yes" — a slip of the finger must not hide a task):
 * the learner knows it already or did it on paper. A test can't: it is done by doing it, and only a
 * parent can take it off the list. Emits `finished` with the task's id once the server has it.
 */
import { computed, nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import SaButton from '@/components/common/SaButton.vue'
import SaIcon from '@/components/common/SaIcon.vue'
import { toast } from '@/components/common/useToasts'
import { api } from '@/lib/api'
import { friendlyErrorKey } from '@/lib/errors'
import { displayTitle, dueLabel, examLabel, progressLabel, subjectLabel } from '@/lib/format'
import type { Assignment, Mode, SessionProgress } from '@/types/session'

const props = defineProps<{ tasks: Assignment[] }>()
const emit = defineEmits<{ finished: [id: number] }>()

const { t } = useI18n()

interface Row {
  key: string
  id: number
  /** A lesson task's lesson: it can be marked finished. Null for a test (and a lesson not ready). */
  lessonId: number | null
  title: string
  mode: Mode
  subject: string | null
  /** From the child's school: "Homework due Friday", "Test on Friday". */
  due: string
  progress: SessionProgress | null
  kind: 'continue' | 'start' | 'preparing' | 'failed'
  to: { name: string; params: { sessionId: string } }
}

function open(mode: Mode, sessionId: string) {
  return { name: mode === 'test' ? 'test' : 'lesson', params: { sessionId } }
}

function dueText(a: Assignment): string {
  if (a.origin === 'homework' && a.due_on) return t('tasks.homework_due', { when: dueLabel(a.due_on) })
  const when = a.origin === 'exam' ? examLabel(a.due_on) : ''
  return when && t('tasks.exam_due', { when })
}

const rows = computed<Row[]>(() => {
  const started: Row[] = []
  const rest: Row[] = []
  for (const a of props.tasks) {
    const base = {
      key: `t-${a.id}`,
      id: a.id,
      lessonId: a.mode === 'study' ? (a.lesson_id ?? null) : null,
      title: displayTitle(a.title) || t('history.untitled'),
      mode: a.mode,
      subject: a.subject,
      due: dueText(a),
      progress: null,
    }
    if (a.status === 'started') {
      started.push({ ...base, progress: a.progress, kind: 'continue', to: open(a.mode, a.request_id) })
    } else if (a.status === 'ready') {
      rest.push({ ...base, kind: 'start', to: open(a.mode, a.request_id) })
    } else {
      rest.push({
        ...base,
        kind: a.status === 'preparing' ? 'preparing' : 'failed',
        to: { name: 'loading', params: { sessionId: a.request_id } },
      })
    }
  }
  return [...started, ...rest]
})

const FOLDED = 3
const expanded = ref(false)
const shown = computed(() => (expanded.value ? rows.value : rows.value.slice(0, FOLDED)))
const hidden = computed(() => rows.value.length - FOLDED)

function action(r: Row): string {
  if (r.kind === 'continue') return t('common.continue')
  if (r.kind === 'preparing') return t('tasks.preparing')
  return t('tasks.start')
}
function percent(p: SessionProgress): number {
  return p.total ? Math.round((Math.min(p.position, p.total) / p.total) * 100) : 0
}

// --- marking a lesson task finished
const root = ref<HTMLElement | null>(null)
const titleEl = ref<HTMLElement | null>(null)
const confirming = ref<string | null>(null)
const busy = ref(false)

async function ask(r: Row) {
  confirming.value = r.key
  await nextTick()
  root.value?.querySelector<HTMLButtonElement>(`[data-confirm="${r.key}"] button`)?.focus()
}
async function cancel(r: Row) {
  confirming.value = null
  await nextTick()
  root.value?.querySelector<HTMLButtonElement>(`[data-finish="${r.key}"]`)?.focus()
}
async function finish(r: Row) {
  if (busy.value || r.lessonId === null) return
  busy.value = true
  try {
    await api.finishLesson(r.lessonId)
    confirming.value = null
    emit('finished', r.id)
    toast.success(t('tasks.finished_toast', { title: r.title }))
    await nextTick()
    titleEl.value?.focus() // the row is gone: keep the keyboard in the list, not at the page top
  } catch (e) {
    toast.error(t(friendlyErrorKey(e)))
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section v-if="rows.length" ref="root" class="sa-card sa-wait" aria-labelledby="sa-wait-title">
    <h2 id="sa-wait-title" ref="titleEl" class="sa-wait__title" tabindex="-1">
      <SaIcon name="users" :size="16" />{{ t('tasks.waiting_title') }}
    </h2>
    <ul class="sa-wait__list">
      <li v-for="r in shown" :key="r.key">
        <div class="sa-wait__line">
          <RouterLink :to="r.to" class="sa-wait__row" :data-kind="r.kind">
            <span class="sa-wait__main">
              <span class="sa-wait__name">{{ r.title }}</span>
              <span class="sa-wait__meta">
                <span class="sa-wait__badge">{{ t(r.mode === 'test' ? 'history.mode_test' : 'history.mode_study') }}</span>
                <span v-if="r.progress">{{ progressLabel({ mode: r.mode, progress: r.progress }) }}</span>
                <span v-else-if="r.kind === 'failed'">{{ t('tasks.failed_hint') }}</span>
                <span v-else-if="r.due">{{ r.due }}</span>
                <span v-else-if="r.subject">{{ subjectLabel(r.subject) }}</span>
              </span>
              <span v-if="r.progress" class="sa-wait__bar" aria-hidden="true">
                <span :style="{ width: `${percent(r.progress)}%` }" />
              </span>
            </span>
            <span class="sa-wait__action">
              {{ action(r) }}
              <SaIcon :name="r.kind === 'preparing' ? 'clock' : 'back'" :size="16" class="sa-wait__chevron" />
            </span>
          </RouterLink>
          <button
            v-if="r.lessonId !== null"
            type="button"
            class="sa-wait__finish"
            :data-finish="r.key"
            :aria-label="t('tasks.finish', { title: r.title })"
            :title="t('tasks.finish', { title: r.title })"
            :aria-expanded="confirming === r.key"
            :disabled="busy"
            @click="ask(r)"
          >
            <SaIcon name="check" :size="20" />
          </button>
        </div>
        <div
          v-if="confirming === r.key"
          role="group"
          :aria-labelledby="`sa-wait-confirm-${r.id}`"
          class="sa-wait__confirm"
          :data-confirm="r.key"
          @keydown.esc="cancel(r)"
        >
          <p :id="`sa-wait-confirm-${r.id}`" class="sa-wait__confirm-text">
            {{ t('tasks.finish_confirm', { title: r.title }) }}
          </p>
          <div class="sa-wait__confirm-actions">
            <SaButton variant="primary" size="sm" icon="check" :loading="busy" @click="finish(r)">
              {{ t('tasks.finish_yes') }}
            </SaButton>
            <SaButton variant="ghost" size="sm" :disabled="busy" @click="cancel(r)">
              {{ t('tasks.finish_no') }}
            </SaButton>
          </div>
        </div>
      </li>
    </ul>
    <SaButton
      v-if="hidden > 0"
      variant="subtle"
      size="sm"
      class="sa-wait__more"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      {{ expanded ? t('tasks.less') : t('tasks.more', { n: hidden }) }}
    </SaButton>
  </section>
</template>

<style scoped>
.sa-wait {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  padding: 0.9rem 0.6rem 0.6rem;
  border: 2px solid color-mix(in srgb, var(--color-primary) 40%, var(--color-line));
}
.sa-wait__title:focus {
  outline: none;
}
.sa-wait__title {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  margin: 0 0.5rem 0.15rem;
  font-size: 0.8rem;
  font-weight: 800;
  color: var(--color-primary-strong);
}
.sa-wait__list {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
  list-style: none;
}
.sa-wait__list li + li {
  border-top: 1px solid var(--color-line);
}
.sa-wait__line {
  display: flex;
  align-items: center;
  gap: 0.25rem;
}
/* The whole row is the target: at least 44px, its action word at the end; ✓ sits apart from it. */
.sa-wait__row {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 0.75rem;
  min-height: 3.5rem;
  padding: 0.6rem 0.5rem;
  border-radius: var(--radius-btn);
  color: var(--color-ink);
  text-decoration: none;
}
.sa-wait__row:hover {
  background: var(--color-surface-2);
}
.sa-wait__row:focus-visible {
  outline: 3px solid var(--color-primary);
  outline-offset: 1px;
}
.sa-wait__main {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  flex: 1;
  min-width: 0;
}
.sa-wait__name {
  font-size: 1.05rem;
  font-weight: 800;
  line-height: 1.25;
  overflow-wrap: break-word;
}
.sa-wait__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.45rem;
  font-size: 0.82rem;
  font-weight: 600;
  color: var(--color-ink-soft);
}
.sa-wait__badge {
  font-size: 0.72rem;
  font-weight: 700;
  padding: 0 0.4rem;
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--color-primary) 14%, var(--color-surface));
  color: var(--color-primary-strong);
}
.sa-wait__bar {
  display: block;
  height: 0.3rem;
  margin-top: 0.15rem;
  border-radius: var(--radius-pill);
  background: var(--color-surface-2);
  overflow: hidden;
}
.sa-wait__bar > span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--color-primary);
}
.sa-wait__action {
  display: inline-flex;
  align-items: center;
  gap: 0.2rem;
  flex: none;
  font-weight: 800;
  color: var(--color-primary-strong);
}
.sa-wait__row[data-kind='preparing'] .sa-wait__action {
  font-weight: 600;
  color: var(--color-ink-soft);
}
.sa-wait__chevron {
  transform: rotate(180deg);
}
.sa-wait__row[data-kind='preparing'] .sa-wait__chevron {
  transform: none;
}
.sa-wait__more {
  align-self: center;
}
.sa-wait__finish {
  display: grid;
  place-items: center;
  flex: none;
  width: var(--tap-min);
  min-height: var(--tap-min);
  border: 0;
  border-radius: var(--radius-btn);
  background: none;
  color: var(--color-ink-soft);
  cursor: pointer;
}
.sa-wait__finish:hover {
  background: var(--color-surface-2);
  color: var(--color-ink);
}
.sa-wait__finish:focus-visible {
  outline: 3px solid var(--color-primary);
  outline-offset: 1px;
}
.sa-wait__confirm {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  margin: 0 0.5rem 0.6rem;
  padding: 0.75rem;
  border-radius: var(--radius-btn);
  background: var(--color-surface-2);
}
.sa-wait__confirm-text {
  margin: 0;
  font-weight: 700;
  overflow-wrap: break-word;
}
.sa-wait__confirm-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
</style>
