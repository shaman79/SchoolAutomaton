<script setup lang="ts">
/**
 * Where the links in parents' emails land: `/mail/confirm` (the address starts getting emails) or
 * `/mail/stop` (it gets none any more). The address's id and token ride in the URL fragment (`#m=…&t=…`)
 * so they reach no server log; this page posts them and says what happened. It works on any device —
 * no resume or parent code is needed.
 */
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'

import SaButton from '@/components/common/SaButton.vue'
import SaIcon from '@/components/common/SaIcon.vue'
import { api } from '@/lib/api'
import { ApiError } from '@/lib/apiError'

const { t } = useI18n()
const route = useRoute()
const action = computed(() => (route.params.action === 'stop' ? 'stop' : 'confirm'))

const state = ref<'working' | 'done' | 'bad' | 'failed'>('working')

async function run(): Promise<void> {
  const fields = new URLSearchParams(route.hash.slice(1))
  const id = Number(fields.get('m'))
  const token = fields.get('t')
  if (!Number.isInteger(id) || id <= 0 || !token) {
    state.value = 'bad'
    return
  }
  state.value = 'working'
  try {
    await api.mailLink(action.value, { id, token })
    state.value = 'done'
  } catch (e) {
    state.value = e instanceof ApiError && e.status === 404 ? 'bad' : 'failed'
  }
}
onMounted(run)
</script>

<template>
  <section class="flex flex-col items-center gap-4 py-16 text-center" aria-live="polite">
    <p v-if="state === 'working'" role="status">{{ t('common.loading') }}</p>

    <template v-else>
      <span class="grid place-items-center rounded-full p-4 text-[var(--color-primary)]" style="background: var(--color-bg-tint)">
        <SaIcon :name="state === 'done' ? 'check' : 'mail'" :size="34" />
      </span>
      <h1 class="text-2xl font-bold">{{ t(`mail_link.${state === 'done' ? action : state}_title`) }}</h1>
      <p class="max-w-prose text-[var(--color-ink-soft)]">{{ t(`mail_link.${state === 'done' ? action : state}_body`) }}</p>
      <SaButton v-if="state === 'failed'" variant="primary" icon="refresh" @click="run">{{ t('common.retry') }}</SaButton>
      <SaButton v-else variant="primary" to="/parent" icon="users">{{ t('mail_link.open') }}</SaButton>
    </template>
  </section>
</template>
