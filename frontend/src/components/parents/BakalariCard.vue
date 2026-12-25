<script setup lang="ts">
/**
 * The child's school system — Bakaláři or Edookit — on the parent's device: once connected, new
 * homework becomes a lesson by itself (a test when it announces one) and a weak mark a practice quiz —
 * tasks like the ones the parent gives, every few hours or on "Read now".
 *
 *  - Not connected: what it does, then a form for the one the school uses — Bakaláři: find the school by
 *    town (its directory) or type its address; Edookit: type its address — and sign in. The password is
 *    sent for that one sign-in and never kept here.
 *  - Connected: the school, when it was last read (or that it is being read now), how many tasks it
 *    prepared lately; what was read but is NOT a task, with why, and "Prepare" (`prepare` — the view
 *    opens the task form with it); "Read now"; "Disconnect" (asks first, inline).
 *  - The school no longer accepts the sign-in: the same form again, with the school filled in.
 *
 * While a read runs, the status is re-read every few seconds; when it ends, `synced` tells the view
 * to refresh the task list. After a server restart nothing is known of what was read: opening the card
 * reads again (the texts are never stored). 401 = the parent code stopped working (`revoked`). Mobile-first,
 * WCAG 2.2 AA: every state is words (+ icon), never colour alone.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import SaButton from '@/components/common/SaButton.vue'
import SaIcon, { type IconName } from '@/components/common/SaIcon.vue'
import { toast } from '@/components/common/useToasts'
import { api } from '@/lib/api'
import { ApiError } from '@/lib/apiError'
import { parentErrorKey } from '@/lib/errors'
import { dayLabel, dueLabel, examLabel } from '@/lib/format'
import { i18n } from '@/i18n'
import type { BakalariHold, BakalariSchool, BakalariStatus, BakalariWaiting, SchoolSystem } from '@/types/session'

const props = defineProps<{ code: string }>()
const emit = defineEmits<{
  (e: 'synced'): void
  (e: 'prepare', item: BakalariWaiting): void
  (e: 'revoked'): void
}>()

const { t, te } = useI18n()
const uid = Math.random().toString(36).slice(2, 8)

/** While homework is being read, the status is re-read this often, for at most POLL_FOR_MS. */
const POLL_MS = 4_000
const POLL_FOR_MS = 5 * 60_000

const status = ref<BakalariStatus | null>(null)
const state = ref<'loading' | 'ready' | 'failed'>('loading')

/** The system the card speaks about: the connected one, or the one being signed in to. */
const system = ref<SchoolSystem>('bakalari')
/** A text of this card: Edookit's own wording where it has one, else the shared one. */
function tx(key: string, params: Record<string, unknown> = {}): string {
  const own = `parent.edookit.${key}`
  return t(system.value === 'edookit' && te(own) ? own : `parent.bakalari.${key}`, params)
}

function show(s: BakalariStatus): void {
  status.value = s
  if (s.system) system.value = s.system
}

function isRevoked(e: unknown): boolean {
  return e instanceof ApiError && e.status === 401
}

async function load(): Promise<void> {
  state.value = 'loading'
  try {
    const s = await api.parentBakalari(props.code)
    show(s)
    state.value = 'ready'
    if (s.syncing) schedulePoll(true)
    else if (s.connected && s.state === 'ok' && s.waiting === null) void readAgain()
  } catch (e) {
    if (isRevoked(e)) emit('revoked')
    state.value = 'failed'
  }
}
onMounted(load)

/** Nothing known since the server restarted: read, quietly (it also happens by itself later). */
async function readAgain(): Promise<void> {
  try {
    show(await api.parentBakalariSync(props.code))
    schedulePoll(true)
  } catch {
    // The card stays as it is; "Read now" says what is wrong.
  }
}

/** One of the items was just prepared by hand (or turned out to be): show what is left. */
async function refresh(): Promise<void> {
  try {
    show(await api.parentBakalari(props.code))
  } catch (e) {
    if (isRevoked(e)) emit('revoked')
  }
}
defineExpose({ refresh })

// ------------------------------------------------------------------ reading in progress
let pollTimer: ReturnType<typeof setTimeout> | null = null
let pollUntil = 0
function stopPoll(): void {
  if (pollTimer) clearTimeout(pollTimer)
  pollTimer = null
}
function schedulePoll(fresh = false): void {
  if (fresh) pollUntil = Date.now() + POLL_FOR_MS
  stopPoll()
  if (!status.value?.syncing || Date.now() > pollUntil) return
  pollTimer = setTimeout(() => void poll(), POLL_MS)
}
async function poll(): Promise<void> {
  try {
    const s = await api.parentBakalari(props.code)
    const finished = status.value?.syncing && !s.syncing
    show(s)
    if (finished) emit('synced')
  } catch (e) {
    if (isRevoked(e)) {
      emit('revoked')
      return
    }
  }
  schedulePoll()
}
onBeforeUnmount(stopPoll)

// ------------------------------------------------------------------ connecting
const formOpen = ref(false)
const town = ref('')
const schools = ref<BakalariSchool[] | null>(null)
const searching = ref(false)
const searchNote = ref<string | null>(null)
const manual = ref(false)
const schoolUrl = ref('')
const schoolName = ref('')
const username = ref('')
const password = ref('')
const busy = ref(false)
const error = ref<string | null>(null)
const firstField = ref<HTMLInputElement | null>(null)
const userField = ref<HTMLInputElement | null>(null)

const relogin = computed(() => status.value?.state === 'login_needed')
const hasSchool = computed(() => !!schoolUrl.value.trim())

async function openForm(kind: SchoolSystem = system.value): Promise<void> {
  if (kind !== system.value) {
    // The other system's school and name mean nothing here.
    schoolUrl.value = ''
    schoolName.value = ''
    username.value = ''
    manual.value = false
    system.value = kind
  }
  formOpen.value = true
  error.value = null
  password.value = ''
  if (kind === 'edookit') manual.value = !relogin.value // it has no list of schools to search
  if (relogin.value && status.value?.school_url) {
    schoolUrl.value = status.value.school_url
    schoolName.value = status.value.school ?? ''
  }
  await nextTick()
  ;(hasSchool.value ? userField.value : firstField.value)?.focus()
}
function closeForm(): void {
  formOpen.value = false
  password.value = ''
  error.value = null
}

async function search(): Promise<void> {
  const q = town.value.trim()
  if (q.length < 2 || searching.value) return
  searching.value = true
  searchNote.value = null
  schools.value = null
  try {
    const found = await api.parentBakalariSchools(props.code, q)
    schools.value = found
    if (!found.length) searchNote.value = t('parent.bakalari.no_schools', { town: q })
  } catch (e) {
    if (isRevoked(e)) emit('revoked')
    else {
      searchNote.value = t('parent.bakalari.search_failed')
      manual.value = true
    }
  } finally {
    searching.value = false
  }
}

async function pick(s: BakalariSchool): Promise<void> {
  schoolUrl.value = s.url
  schoolName.value = s.name
  schools.value = null
  await nextTick()
  userField.value?.focus()
}
async function changeSchool(): Promise<void> {
  schoolUrl.value = ''
  schoolName.value = ''
  if (system.value === 'edookit') manual.value = true
  await nextTick()
  firstField.value?.focus()
}

const ERRORS: Record<string, string> = {
  bakalari_login_failed: 'err.login_failed',
  bakalari_extra_step: 'err.extra_step',
  bakalari_bad_address: 'err.bad_address',
  bakalari_unreachable: 'err.unreachable',
}

async function connect(): Promise<void> {
  if (busy.value || !hasSchool.value || !username.value.trim() || !password.value) return
  busy.value = true
  error.value = null
  try {
    show(await api.parentBakalariConnect(props.code, {
      system: system.value,
      school_url: schoolUrl.value.trim(),
      username: username.value.trim(),
      password: password.value,
    }))
    closeForm()
    toast.success(tx('connected_toast'))
    schedulePoll(true)
  } catch (e) {
    password.value = ''
    if (isRevoked(e)) emit('revoked')
    else if (e instanceof ApiError && typeof e.detail === 'string' && ERRORS[e.detail]) error.value = tx(ERRORS[e.detail])
    else error.value = t(parentErrorKey(e))
  } finally {
    busy.value = false
  }
}

// ------------------------------------------------------------------ connected
const syncBusy = ref(false)
const confirmOff = ref(false)

async function syncNow(): Promise<void> {
  if (syncBusy.value) return
  syncBusy.value = true
  try {
    show(await api.parentBakalariSync(props.code))
    schedulePoll(true)
  } catch (e) {
    if (isRevoked(e)) emit('revoked')
    else toast.error(t(parentErrorKey(e)))
  } finally {
    syncBusy.value = false
  }
}

async function disconnect(): Promise<void> {
  if (syncBusy.value) return
  syncBusy.value = true
  try {
    await api.parentBakalariDisconnect(props.code)
    stopPoll()
    confirmOff.value = false
    status.value = { ...(status.value as BakalariStatus), connected: false, system: null, state: null, syncing: false }
    toast.info(tx('disconnected'))
  } catch (e) {
    if (isRevoked(e)) emit('revoked')
    else toast.error(t(parentErrorKey(e)))
  } finally {
    syncBusy.value = false
  }
}

// ------------------------------------------------------------------ read, but not a task
/** Set aside for good reason — there to look up, folded. */
const ASIDE: BakalariHold[] = ['unsuitable', 'done']
const waiting = computed(() => (status.value?.waiting ?? []).filter((w) => !ASIDE.includes(w.hold)))
const aside = computed(() => (status.value?.waiting ?? []).filter((w) => ASIDE.includes(w.hold)))

const HOLD_ICON: Record<BakalariHold, IconName> = {
  next: 'clock',
  full: 'clock',
  budget: 'clock',
  vague: 'hint',
  unsuitable: 'hint',
  other_class: 'users',
  done: 'check',
}
/** "Fyzika · na pátek" / "Fyzika · písemka v pátek" / "Český jazyk · slabší známka" */
function itemTitle(w: BakalariWaiting): string {
  const when =
    w.kind === 'mark'
      ? t('parent.bakalari.item_mark')
      : w.kind === 'exam'
        ? t('parent.bakalari.item_exam', { when: examLabel(w.due_on) }).trim()
        : dueLabel(w.due_on)
  return [w.subject || t('parent.bakalari.item_no_subject'), when].filter(Boolean).join(' · ')
}

/** Nothing connected or being connected: the card stands for either system. */
const title = computed(() => {
  const named = formOpen.value || status.value?.connected
  return named ? tx('title') : t('parent.bakalari.title_choose')
})

const lastRead = computed(() => {
  const at = status.value?.last_ok_at
  if (!at) return t('parent.bakalari.never')
  const day = dayLabel(at)
  const time = i18n.global.d(new Date(at), 'time')
  return t('parent.bakalari.last_ok', { when: `${day} ${time}`.trim() })
})
</script>

<template>
  <section class="sa-card sa-bak" :aria-labelledby="`sa-bak-${uid}`" :aria-busy="state === 'loading'">
    <h2 :id="`sa-bak-${uid}`" class="sa-bak__h2"><SaIcon name="books" :size="20" /> {{ title }}</h2>

    <p v-if="state === 'loading'" class="sa-bak__muted" role="status">{{ t('common.loading') }}</p>

    <div v-else-if="state === 'failed'" class="sa-bak__row">
      <p class="sa-bak__muted">{{ t('parent.bakalari.load_error') }}</p>
      <SaButton variant="ghost" size="sm" @click="load">{{ t('common.retry') }}</SaButton>
    </div>

    <template v-else-if="status">
      <!-- ============================================== the sign-in form (connect / again) -->
      <form v-if="formOpen" class="sa-bak__form" @submit.prevent="connect">
        <p v-if="relogin" class="sa-bak__text">{{ tx('login_needed') }}</p>

        <!-- The school: picked from the directory, or typed -->
        <div v-if="hasSchool && !manual" class="sa-bak__school">
          <p class="sa-bak__label">{{ t('parent.bakalari.school_label') }}</p>
          <p class="sa-bak__school-name">{{ schoolName || schoolUrl }}</p>
          <SaButton variant="ghost" size="sm" :disabled="busy" @click="changeSchool">
            {{ t('parent.bakalari.change_school') }}
          </SaButton>
        </div>
        <template v-else-if="!manual">
          <label :for="`sa-bak-town-${uid}`" class="sa-bak__label">{{ t('parent.bakalari.town_label') }}</label>
          <div class="sa-bak__search">
            <input
              :id="`sa-bak-town-${uid}`"
              ref="firstField"
              v-model="town"
              class="sa-bak__input"
              autocomplete="address-level2"
              :placeholder="t('parent.bakalari.town_placeholder')"
              :aria-describedby="searchNote ? `sa-bak-note-${uid}` : undefined"
              @keydown.enter.prevent="search"
            />
            <SaButton variant="primary" size="sm" :loading="searching" :disabled="town.trim().length < 2" @click="search">
              {{ t('parent.bakalari.search') }}
            </SaButton>
          </div>
          <p v-if="searchNote" :id="`sa-bak-note-${uid}`" class="sa-bak__muted" role="status">{{ searchNote }}</p>
          <ul v-if="schools?.length" class="sa-bak__schools" :aria-label="t('parent.bakalari.results')">
            <li v-for="s in schools" :key="s.url">
              <button type="button" class="sa-bak__pick" @click="pick(s)">
                <span class="sa-bak__pick-name">{{ s.name }}</span>
                <span class="sa-bak__pick-town">{{ s.town }}</span>
              </button>
            </li>
          </ul>
        </template>
        <template v-if="manual">
          <label :for="`sa-bak-url-${uid}`" class="sa-bak__label">{{ tx('url_label') }}</label>
          <input
            :id="`sa-bak-url-${uid}`"
            ref="firstField"
            v-model="schoolUrl"
            class="sa-bak__input"
            :type="system === 'edookit' ? 'text' : 'url'"
            inputmode="url"
            autocomplete="url"
            autocapitalize="off"
            spellcheck="false"
            :placeholder="system === 'edookit' ? 'https://skola.edookit.net' : 'https://bakalari.skola.cz'"
            :aria-describedby="`sa-bak-url-hint-${uid}`"
            @input="schoolName = ''"
          />
          <p :id="`sa-bak-url-hint-${uid}`" class="sa-bak__muted">{{ tx('url_hint') }}</p>
        </template>
        <button v-if="system === 'bakalari'" type="button" class="sa-bak__link" @click="manual = !manual">
          {{ manual ? t('parent.bakalari.find_school') : t('parent.bakalari.manual') }}
        </button>

        <!-- The sign-in -->
        <label :for="`sa-bak-user-${uid}`" class="sa-bak__label">{{ tx('username') }}</label>
        <input
          :id="`sa-bak-user-${uid}`"
          ref="userField"
          v-model="username"
          class="sa-bak__input"
          autocomplete="username"
          autocapitalize="off"
          spellcheck="false"
          :aria-describedby="system === 'edookit' ? `sa-bak-user-hint-${uid}` : undefined"
        />
        <p v-if="system === 'edookit'" :id="`sa-bak-user-hint-${uid}`" class="sa-bak__muted">
          {{ t('parent.edookit.username_hint') }}
        </p>
        <label :for="`sa-bak-pass-${uid}`" class="sa-bak__label">{{ t('parent.bakalari.password') }}</label>
        <input
          :id="`sa-bak-pass-${uid}`"
          v-model="password"
          class="sa-bak__input"
          type="password"
          autocomplete="current-password"
          :aria-describedby="error ? `sa-bak-err-${uid}` : `sa-bak-privacy-${uid}`"
        />
        <p :id="`sa-bak-privacy-${uid}`" class="sa-bak__muted">{{ tx('privacy') }}</p>
        <p v-if="error" :id="`sa-bak-err-${uid}`" class="sa-bak__error" role="alert">{{ error }}</p>
        <div class="sa-bak__row">
          <SaButton
            type="submit"
            variant="primary"
            :loading="busy"
            :disabled="busy || !hasSchool || !username.trim() || !password"
          >
            {{ busy ? t('parent.bakalari.submitting') : t('parent.bakalari.submit') }}
          </SaButton>
          <SaButton variant="ghost" :disabled="busy" @click="closeForm">{{ t('parent.cancel') }}</SaButton>
        </div>
      </form>

      <!-- ============================================== not connected -->
      <template v-else-if="!status.connected">
        <p class="sa-bak__text">{{ t('parent.bakalari.intro') }}</p>
        <div class="sa-bak__row">
          <SaButton variant="primary" size="sm" @click="openForm('bakalari')">{{ t('parent.bakalari.connect') }}</SaButton>
          <SaButton variant="primary" size="sm" @click="openForm('edookit')">{{ t('parent.edookit.connect') }}</SaButton>
        </div>
      </template>

      <!-- ============================================== connected -->
      <template v-else>
        <p class="sa-bak__text">{{ t('parent.bakalari.connected_to', { school: status.school ?? '' }) }}</p>

        <div v-if="relogin" class="sa-bak__warn" role="alert">
          <p class="sa-bak__warn-title"><SaIcon name="lock" :size="18" /> {{ t('parent.bakalari.login_needed_title') }}</p>
          <p>{{ tx('login_needed') }}</p>
          <SaButton variant="primary" size="sm" @click="openForm()">{{ t('parent.bakalari.relogin') }}</SaButton>
        </div>
        <template v-else>
          <p class="sa-bak__status" role="status">
            <SaIcon :name="status.syncing ? 'clock' : status.state === 'unreachable' ? 'hint' : 'check'" :size="16" />
            <span>
              {{
                status.syncing
                  ? tx('syncing')
                  : status.state === 'unreachable'
                    ? tx('unreachable')
                    : lastRead
              }}
            </span>
          </p>
          <p class="sa-bak__muted">
            {{ t('parent.bakalari.prepared', { n: status.prepared }) }}
          </p>

          <!-- What was read but isn't a task: why, and preparing it by hand -->
          <template v-for="group in [
            { id: 'waiting', items: waiting },
            { id: 'aside', items: aside },
          ]" :key="group.id">
            <component
              :is="group.id === 'aside' ? 'details' : 'div'"
              v-if="group.items.length"
              class="sa-bak__group"
              :data-group="group.id"
            >
              <component :is="group.id === 'aside' ? 'summary' : 'h3'" class="sa-bak__group-title">
                {{ tx(`group_${group.id}`, { n: group.items.length }) }}
              </component>
              <ul class="sa-bak__items">
                <li v-for="w in group.items" :key="w.key" class="sa-bak__item" :data-hold="w.hold">
                  <p class="sa-bak__item-title">
                    {{ itemTitle(w) }}
                    <span class="sa-bak__badge">{{ t(w.mode === 'test' ? 'parent.mode_test' : 'parent.mode_study') }}</span>
                  </p>
                  <p class="sa-bak__item-text">{{ w.text || t('parent.bakalari.item_no_text') }}</p>
                  <p v-if="!status.syncing" class="sa-bak__why">
                    <SaIcon :name="HOLD_ICON[w.hold]" :size="16" />
                    <span>{{ tx(`hold.${w.hold}`) }}</span>
                  </p>
                  <SaButton
                    v-if="w.hold !== 'budget'"
                    variant="subtle"
                    size="sm"
                    icon="sparkle"
                    class="sa-bak__prepare"
                    :disabled="status.syncing"
                    :aria-label="t('parent.bakalari.prepare_for', { name: itemTitle(w) })"
                    @click="emit('prepare', w)"
                  >
                    {{ t('parent.bakalari.prepare') }}
                  </SaButton>
                </li>
              </ul>
            </component>
          </template>
        </template>

        <div v-if="confirmOff" class="sa-bak__confirm" role="group" :aria-labelledby="`sa-bak-off-${uid}`">
          <p :id="`sa-bak-off-${uid}`">{{ tx('disconnect_confirm') }}</p>
          <div class="sa-bak__row">
            <SaButton variant="primary" size="sm" :loading="syncBusy" @click="disconnect">
              {{ t('parent.bakalari.disconnect') }}
            </SaButton>
            <SaButton variant="ghost" size="sm" :disabled="syncBusy" @click="confirmOff = false">
              {{ t('parent.keep') }}
            </SaButton>
          </div>
        </div>
        <div v-else class="sa-bak__row">
          <SaButton
            v-if="!relogin"
            variant="ghost"
            size="sm"
            icon="refresh"
            :loading="syncBusy || status.syncing"
            :disabled="syncBusy || status.syncing"
            @click="syncNow"
          >
            {{ t('parent.bakalari.sync_now') }}
          </SaButton>
          <SaButton variant="subtle" size="sm" class="sa-bak__quiet" @click="confirmOff = true">
            {{ t('parent.bakalari.disconnect') }}
          </SaButton>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
.sa-bak {
  display: flex;
  flex-direction: column;
  gap: 0.7rem;
  padding: 1.1rem;
}
.sa-bak__h2 {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin: 0;
  font-size: 1.2rem;
  font-weight: 700;
  line-height: 1.25;
}
.sa-bak__h2 :deep(svg) {
  color: var(--color-primary);
}
.sa-bak__text,
.sa-bak__muted {
  margin: 0;
  line-height: 1.45;
}
.sa-bak__muted {
  font-size: 0.9rem;
  color: var(--color-ink-soft);
}
.sa-bak__form {
  display: flex;
  flex-direction: column;
  gap: 0.55rem;
}
.sa-bak__label {
  margin: 0.2rem 0 0;
  font-weight: 700;
}
.sa-bak__input {
  width: 100%;
  min-height: var(--tap-min);
  border-radius: var(--radius-btn);
  border: 2px solid var(--color-line);
  background: var(--color-surface-2);
  padding: 0.6rem 0.8rem;
  font: inherit;
  font-size: 1.05rem;
  color: var(--color-ink);
}
.sa-bak__input:focus {
  outline: none;
  border-color: var(--color-primary);
  background: var(--color-surface);
}
.sa-bak__search {
  display: flex;
  gap: 0.5rem;
  align-items: center;
}
.sa-bak__search .sa-bak__input {
  flex: 1;
  min-width: 0;
}
.sa-bak__schools {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  max-height: 18rem;
  overflow-y: auto;
  margin: 0;
  padding: 0;
}
.sa-bak__pick {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  width: 100%;
  min-height: var(--tap-min);
  padding: 0.55rem 0.75rem;
  border: 1px solid var(--color-line);
  border-radius: var(--radius-btn);
  background: var(--color-surface);
  font: inherit;
  text-align: left;
  color: var(--color-ink);
  cursor: pointer;
}
.sa-bak__pick:hover,
.sa-bak__pick:focus-visible {
  border-color: var(--color-primary);
  background: color-mix(in srgb, var(--color-primary) 8%, var(--color-surface));
}
.sa-bak__pick-name {
  font-weight: 700;
  line-height: 1.3;
}
.sa-bak__pick-town {
  font-size: 0.85rem;
  color: var(--color-ink-soft);
}
.sa-bak__school {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.75rem;
}
.sa-bak__school .sa-bak__label {
  flex-basis: 100%;
}
.sa-bak__school-name {
  margin: 0;
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
  line-height: 1.35;
}
.sa-bak__link {
  align-self: flex-start;
  min-height: var(--tap-min);
  padding: 0 0.1rem;
  border: 0;
  background: none;
  font: inherit;
  font-size: 0.95rem;
  font-weight: 700;
  color: var(--color-primary-strong);
  text-decoration: underline;
  text-underline-offset: 0.2em;
  cursor: pointer;
}
.sa-bak__error {
  margin: 0;
  font-size: 0.9rem;
  font-weight: 600;
  line-height: 1.45;
  color: var(--color-coral);
}
.sa-bak__row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.sa-bak__status {
  display: flex;
  align-items: flex-start;
  gap: 0.35rem;
  margin: 0;
  line-height: 1.4;
}
.sa-bak__status :deep(svg) {
  flex-shrink: 0;
  margin-top: 0.15rem;
}
.sa-bak__group {
  border-top: 1px solid var(--color-line);
}
.sa-bak__group-title {
  display: flex;
  align-items: center;
  margin: 0;
  padding-top: 0.85rem;
  font-size: 0.75rem;
  font-weight: 700;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--color-ink-soft);
}
summary.sa-bak__group-title {
  min-height: var(--tap-min);
  padding-top: 0;
  font-size: 0.95rem;
  letter-spacing: normal;
  text-transform: none;
  cursor: pointer;
  list-style: none;
}
summary.sa-bak__group-title::-webkit-details-marker {
  display: none;
}
summary.sa-bak__group-title::after {
  content: '';
  margin-left: auto;
  margin-right: 0.9rem;
  width: 0.5rem;
  height: 0.5rem;
  border-right: 2px solid currentColor;
  border-bottom: 2px solid currentColor;
  transform: rotate(45deg);
}
.sa-bak__group[open] > summary.sa-bak__group-title::after {
  transform: rotate(-135deg);
}
summary.sa-bak__group-title:focus-visible {
  outline: 3px solid var(--color-primary);
  outline-offset: 2px;
  border-radius: 4px;
}
.sa-bak__items {
  margin: 0;
  padding: 0;
  list-style: none;
}
.sa-bak__item {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  padding: 0.7rem 0;
}
.sa-bak__item + .sa-bak__item {
  border-top: 1px solid var(--color-line);
}
.sa-bak__item-title {
  margin: 0;
  font-weight: 600;
  line-height: 1.35;
}
.sa-bak__badge {
  display: inline-block;
  margin-left: 0.3rem;
  padding: 0 0.4rem;
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--color-primary) 14%, var(--color-surface));
  color: var(--color-primary-strong);
  font-size: 0.7rem;
  font-weight: 700;
  vertical-align: 0.1em;
}
/* The teacher's own words; a long assignment is cut off here and whole in the task form. */
.sa-bak__item-text {
  display: -webkit-box;
  margin: 0;
  overflow: hidden;
  font-size: 0.925rem;
  line-height: 1.45;
  color: var(--color-ink-soft);
  white-space: pre-line;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  line-clamp: 3;
}
.sa-bak__why {
  display: flex;
  align-items: flex-start;
  gap: 0.35rem;
  margin: 0;
  font-size: 0.85rem;
  line-height: 1.4;
  color: var(--color-ink-soft);
}
.sa-bak__why :deep(svg) {
  flex-shrink: 0;
  margin-top: 0.15rem;
}
.sa-bak__prepare {
  align-self: flex-start;
  margin-left: -0.85rem; /* the text lines up with the item's; the padding stays as the tap area */
}
/* Rarely wanted, so it doesn't compete with "Read now". */
.sa-bak__row .sa-bak__quiet {
  color: var(--color-ink-soft);
}
.sa-bak__warn,
.sa-bak__confirm {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.5rem;
  padding: 0.9rem;
  border-radius: var(--radius-btn);
  border: 1px solid color-mix(in srgb, var(--color-sun) 45%, var(--color-line));
  background: color-mix(in srgb, var(--color-sun) 12%, var(--color-surface));
}
.sa-bak__warn p,
.sa-bak__confirm p {
  margin: 0;
  line-height: 1.45;
}
.sa-bak__warn-title {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  font-weight: 800;
}
</style>
