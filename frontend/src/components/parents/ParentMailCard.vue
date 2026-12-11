<script setup lang="ts">
/**
 * Emails about the followed child, on the parent's device: the addresses that get them (any parent
 * following the child sees all), which ones each gets — the weekly overview on Sunday evening, a short
 * note on evenings with news — and a form to add one (with no address yet the card is the intro and
 * the form; once there is one, both fold behind "Add another address"). An address gets nothing but a
 * confirmation link until that link is opened; "send the link again" for one still waiting. The emails go out at 18:00
 * in this device's time zone, in the language of this screen, and never name the child.
 *
 * 401 = the parent code stopped working (`revoked`). Mobile-first, WCAG 2.2 AA: states are words + icon.
 */
import { nextTick, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import SaButton from '@/components/common/SaButton.vue'
import SaIcon from '@/components/common/SaIcon.vue'
import { toast } from '@/components/common/useToasts'
import { api } from '@/lib/api'
import { ApiError } from '@/lib/apiError'
import { parentErrorKey } from '@/lib/errors'
import type { ParentMail } from '@/types/session'

const props = defineProps<{ code: string }>()
const emit = defineEmits<{ (e: 'revoked'): void }>()

const { t, locale } = useI18n()
const uid = Math.random().toString(36).slice(2, 8)

const state = ref<'loading' | 'ready' | 'failed'>('loading')
const mails = ref<ParentMail[]>([])
const address = ref('')
const weekly = ref(true)
const evening = ref(false)
const busy = ref(false)
const error = ref<string | null>(null)
const formOpen = ref(false)
const addressField = ref<HTMLInputElement | null>(null)

const ERRORS: Record<string, string> = {
  mail_off: 'parent.mail.err.mail_off',
  already_added: 'parent.mail.err.already_added',
  too_many: 'parent.mail.err.too_many',
  wait: 'parent.mail.err.wait',
  mail_failed: 'parent.mail.err.mail_failed',
}

function errorText(e: unknown): string {
  const key = e instanceof ApiError && typeof e.detail === 'string' ? ERRORS[e.detail] : undefined
  return t(key ?? parentErrorKey(e))
}

function isRevoked(e: unknown): boolean {
  return e instanceof ApiError && e.status === 401
}

async function load(): Promise<void> {
  state.value = 'loading'
  try {
    mails.value = await api.parentMails(props.code)
    state.value = 'ready'
  } catch (e) {
    if (isRevoked(e)) emit('revoked')
    state.value = 'failed'
  }
}
onMounted(load)

/** Ask for the confirmation link to be (re)sent to an address. */
async function send(to: string, choices: { weekly: boolean; evening: boolean }): Promise<ParentMail> {
  return api.parentAddMail(props.code, {
    address: to,
    language: locale.value === 'cs' ? 'cs' : 'en',
    time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    ...choices,
  })
}

async function add(): Promise<void> {
  const to = address.value.trim()
  if (busy.value || !to) return
  busy.value = true
  error.value = null
  try {
    const added = await send(to, { weekly: weekly.value, evening: evening.value })
    mails.value = [...mails.value.filter((m) => m.id !== added.id), added]
    address.value = ''
    formOpen.value = false
    toast.success(t('parent.mail.sent', { address: added.address }))
  } catch (e) {
    if (isRevoked(e)) emit('revoked')
    else error.value = errorText(e)
  } finally {
    busy.value = false
  }
}

async function sendAgain(m: ParentMail): Promise<void> {
  try {
    await send(m.address, { weekly: m.weekly, evening: m.evening })
    toast.success(t('parent.mail.sent', { address: m.address }))
  } catch (e) {
    if (isRevoked(e)) emit('revoked')
    else toast.error(errorText(e))
  }
}

async function change(m: ParentMail, choice: 'weekly' | 'evening', on: boolean): Promise<void> {
  const before = { weekly: m.weekly, evening: m.evening }
  m[choice] = on
  try {
    Object.assign(m, await api.parentChangeMail(props.code, m.id, { weekly: m.weekly, evening: m.evening }))
  } catch (e) {
    Object.assign(m, before)
    if (isRevoked(e)) emit('revoked')
    else toast.error(errorText(e))
  }
}

async function remove(m: ParentMail): Promise<void> {
  try {
    await api.parentRemoveMail(props.code, m.id)
    mails.value = mails.value.filter((x) => x.id !== m.id)
    toast.info(t('parent.mail.removed', { address: m.address }))
  } catch (e) {
    if (isRevoked(e)) emit('revoked')
    else toast.error(errorText(e))
  }
}

async function openForm(): Promise<void> {
  formOpen.value = true
  await nextTick()
  addressField.value?.focus()
}
function closeForm(): void {
  formOpen.value = false
  error.value = null
}

function checked(event: Event): boolean {
  return (event.target as HTMLInputElement).checked
}
</script>

<template>
  <section class="sa-card sa-pmail" :aria-labelledby="`sa-pmail-${uid}`" :aria-busy="state === 'loading'">
    <h2 :id="`sa-pmail-${uid}`" class="sa-pmail__h2"><SaIcon name="mail" :size="20" /> {{ t('parent.mail.title') }}</h2>

    <p v-if="state === 'loading'" class="sa-pmail__muted" role="status">{{ t('common.loading') }}</p>

    <div v-else-if="state === 'failed'" class="sa-pmail__row">
      <p class="sa-pmail__muted">{{ t('parent.mail.load_error') }}</p>
      <SaButton variant="ghost" size="sm" @click="load">{{ t('common.retry') }}</SaButton>
    </div>

    <template v-else>
      <p v-if="!mails.length" class="sa-pmail__text">{{ t('parent.mail.intro') }}</p>

      <ul v-if="mails.length" class="sa-pmail__list">
        <li v-for="m in mails" :key="m.id" class="sa-pmail__item">
          <p class="sa-pmail__address">{{ m.address }}</p>
          <p class="sa-pmail__status">
            <SaIcon :name="m.confirmed ? 'check' : 'clock'" :size="16" />
            <span>{{ m.confirmed ? t('parent.mail.confirmed') : t('parent.mail.waiting') }}</span>
          </p>
          <label class="sa-pmail__check">
            <input type="checkbox" :checked="m.weekly" @change="change(m, 'weekly', checked($event))" />
            <span>{{ t('parent.mail.weekly') }}</span>
          </label>
          <label class="sa-pmail__check">
            <input type="checkbox" :checked="m.evening" @change="change(m, 'evening', checked($event))" />
            <span>{{ t('parent.mail.evening') }}</span>
          </label>
          <div class="sa-pmail__row sa-pmail__actions">
            <SaButton v-if="!m.confirmed" variant="subtle" size="sm" @click="sendAgain(m)">
              {{ t('parent.mail.send_again') }}
            </SaButton>
            <SaButton variant="subtle" size="sm" class="sa-pmail__quiet" @click="remove(m)">
              {{ t('parent.mail.remove') }}
            </SaButton>
          </div>
        </li>
      </ul>

      <SaButton
        v-if="mails.length && !formOpen"
        variant="subtle"
        size="sm"
        icon="mail"
        class="sa-pmail__more"
        @click="openForm"
      >
        {{ t('parent.mail.add_another') }}
      </SaButton>
      <form v-else class="sa-pmail__form" @submit.prevent="add">
        <label :for="`sa-pmail-address-${uid}`" class="sa-pmail__label">{{ t('parent.mail.address_label') }}</label>
        <input
          :id="`sa-pmail-address-${uid}`"
          ref="addressField"
          v-model="address"
          type="email"
          class="sa-pmail__input"
          autocomplete="email"
          inputmode="email"
          required
          :aria-describedby="error ? `sa-pmail-error-${uid}` : undefined"
        />
        <label class="sa-pmail__check">
          <input v-model="weekly" type="checkbox" />
          <span>{{ t('parent.mail.weekly') }}</span>
        </label>
        <label class="sa-pmail__check">
          <input v-model="evening" type="checkbox" />
          <span>{{ t('parent.mail.evening') }}</span>
        </label>
        <p v-if="error" :id="`sa-pmail-error-${uid}`" class="sa-pmail__error" role="alert">{{ error }}</p>
        <div class="sa-pmail__row">
          <SaButton type="submit" variant="primary" :loading="busy" :disabled="!address.trim()">
            {{ t('parent.mail.add') }}
          </SaButton>
          <SaButton v-if="mails.length" variant="ghost" :disabled="busy" @click="closeForm">{{ t('parent.cancel') }}</SaButton>
        </div>
      </form>
    </template>
  </section>
</template>

<style scoped>
.sa-pmail {
  display: flex;
  flex-direction: column;
  gap: 0.7rem;
  padding: 1.1rem;
}
.sa-pmail__h2 {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin: 0;
  font-size: 1.2rem;
  font-weight: 700;
  line-height: 1.25;
}
.sa-pmail__h2 :deep(svg) {
  color: var(--color-primary);
}
.sa-pmail__text,
.sa-pmail__muted,
.sa-pmail__error {
  margin: 0;
  line-height: 1.45;
}
.sa-pmail__muted {
  font-size: 0.9rem;
  color: var(--color-ink-soft);
}
.sa-pmail__error {
  font-weight: 600;
  color: var(--color-ink);
}
.sa-pmail__row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.sa-pmail__list {
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.sa-pmail__item {
  display: flex;
  flex-direction: column;
  gap: 0.1rem;
}
.sa-pmail__item + .sa-pmail__item {
  padding-top: 0.6rem;
  border-top: 1px solid var(--color-line);
}
.sa-pmail__address {
  margin: 0;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.sa-pmail__status {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  margin: 0 0 0.15rem;
  font-size: 0.85rem;
  color: var(--color-ink-soft);
}
/* Rare actions under an address: text buttons, lined up with the address. */
.sa-pmail__actions {
  margin-left: -0.85rem;
}
.sa-pmail__actions .sa-pmail__quiet {
  color: var(--color-ink-soft);
}
.sa-pmail__more {
  align-self: flex-start;
  margin-left: -0.85rem;
}
.sa-pmail__form {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}
.sa-pmail__label {
  margin: 0.2rem 0 0;
  font-weight: 700;
}
.sa-pmail__input {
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
.sa-pmail__input:focus {
  outline: none;
  border-color: var(--color-primary);
  background: var(--color-surface);
}
.sa-pmail__check {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  min-height: var(--tap-min);
  line-height: 1.35;
  cursor: pointer;
}
.sa-pmail__check input {
  flex-shrink: 0;
  width: 1.3rem;
  height: 1.3rem;
  accent-color: var(--color-primary);
}
</style>
