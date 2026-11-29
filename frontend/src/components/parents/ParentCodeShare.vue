<script setup lang="ts">
/**
 * A parent code handed to another device: the QR of its link (scan with a phone), the code itself to
 * type (a computer), and the link to send (share sheet / clipboard) or the code to copy.
 *
 * Used on the child's device (ParentCodeCard) and on a parent's device for a child it already
 * follows (ParentView, "⋯" → "On another device"). Drawn locally: the code never leaves the device.
 */
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import SaButton from '@/components/common/SaButton.vue'
import { toast } from '@/components/common/useToasts'
import { qrDataUrl, shareOrCopy, writeClipboard } from '@/lib/share'

const props = defineProps<{
  /** The parent code, formatted (`ABCDE-FGHJK`). */
  code: string
  /** How to use it on the other device (under the QR). */
  caption: string
}>()

const { t } = useI18n()
const qrSrc = ref('')

const shareUrl = computed(() => `${window.location.origin}/parent?code=${encodeURIComponent(props.code)}`)

// Never left showing an old code's QR.
watch(
  shareUrl,
  async (url) => {
    qrSrc.value = ''
    const src = await qrDataUrl(url)
    if (url === shareUrl.value) qrSrc.value = src
  },
  { immediate: true },
)

async function copy() {
  if (await writeClipboard(props.code)) toast.success(t('parent_code.copied'))
  else toast.error(t('parent_code.copy_failed'))
}

async function share() {
  const how = await shareOrCopy({ title: t('app.name'), text: t('parent_code.share_text'), url: shareUrl.value })
  if (how === 'copied') toast.success(t('parent_code.link_copied'))
  else if (how === 'failed') toast.error(t('parent_code.copy_failed'))
}
</script>

<template>
  <div class="sa-pshare">
    <figure class="sa-pshare__qr">
      <img v-if="qrSrc" :src="qrSrc" :alt="t('parent_code.qr_alt')" width="240" height="240" />
      <figcaption>{{ caption }}</figcaption>
    </figure>
    <p class="sa-pshare__label">{{ t('parent_code.label') }}</p>
    <code class="sa-pshare__value">{{ code }}</code>
    <div class="sa-pshare__actions">
      <SaButton variant="primary" size="sm" icon="share" @click="share">{{ t('parent_code.share') }}</SaButton>
      <SaButton variant="ghost" size="sm" icon="check" @click="copy">{{ t('parent_code.copy') }}</SaButton>
    </div>
  </div>
</template>

<style scoped>
.sa-pshare {
  display: flex;
  flex-direction: column;
  gap: 0.7rem;
}
.sa-pshare__qr {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.5rem;
  margin: 0;
  text-align: center;
}
/* Always dark-on-white with a quiet zone, whatever the theme — scanners need the contrast. */
.sa-pshare__qr img {
  width: min(240px, 100%);
  height: auto;
  border-radius: 12px;
  background: #ffffff;
  padding: 6px;
  image-rendering: pixelated;
}
.sa-pshare__qr figcaption {
  font-size: 0.85rem;
  line-height: 1.45;
  color: var(--color-ink-soft);
}
.sa-pshare__label {
  margin: 0;
  font-size: 0.85rem;
  font-weight: 700;
  color: var(--color-ink-soft);
}
.sa-pshare__value {
  font-family: ui-monospace, 'Cascadia Code', 'Source Code Pro', monospace;
  font-size: clamp(1.2rem, 6vw, 1.55rem);
  font-weight: 800;
  letter-spacing: 0.1em;
  color: var(--color-ink);
  user-select: all;
  overflow-wrap: anywhere;
}
.sa-pshare__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.sa-pshare__actions > * {
  flex: 1 1 max-content;
}
</style>
