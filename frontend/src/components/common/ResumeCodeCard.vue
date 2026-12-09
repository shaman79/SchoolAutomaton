<script setup lang="ts">
/**
 * Shows the learner THEIR resume/continuation code (anonymous, no account) so they can save it and
 * continue on any device. Surfaced on Home (`line`: one quiet row — the code, Copy, Share) and in
 * Settings (the full card, with the QR and why to save it). Copy-to-clipboard with a toast.
 * Renders nothing if there's no code yet (a profile is created lazily on first prompt).
 */
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import SaButton from './SaButton.vue'
import SaIcon from './SaIcon.vue'
import { toast } from './useToasts'
import { qrDataUrl, shareOrCopy, writeClipboard } from '@/lib/share'
import { useSessionStore } from '@/stores/session'

withDefaults(defineProps<{ compact?: boolean; line?: boolean }>(), { compact: false, line: false })

const { t } = useI18n()
const session = useSessionStore()
const code = computed(() => session.resumeCode ?? '')

// A shareable continue link with the code baked in — paste to a parent/another device and one tap
// resumes (ResumeView reads ?code=; a device that already has a different code asks first). The code
// travels in the URL on purpose; it is the anonymous credential, the same thing the learner would
// otherwise type by hand.
const shareUrl = computed(() =>
  code.value
    ? `${window.location.origin}/resume?code=${encodeURIComponent(code.value)}`
    : '',
)

// QR of the same continue link: scan it with a parent's phone (or the tablet at school) to carry on
// there without typing. Rendered locally to a PNG data URL — the link never leaves the device, and
// data: images are already allowed by the CSP. Built lazily, only once the learner opens it.
const qrOpen = ref(false)
const qrSrc = ref('')

async function renderQr() {
  if (!qrOpen.value || !shareUrl.value) return
  qrSrc.value = await qrDataUrl(shareUrl.value)
}

function toggleQr() {
  qrOpen.value = !qrOpen.value
  void renderQr()
}

// A new code (resume on this device, new learner) must never leave the old QR on screen.
watch(shareUrl, () => {
  qrSrc.value = ''
  void renderQr()
})

async function copy() {
  if (!code.value) return
  if (await writeClipboard(code.value)) toast.success(t('resume.copied'))
  else toast.error(t('resume.copy_failed'))
}

async function shareLink() {
  if (!shareUrl.value) return
  // Prefer the native share sheet (great on phones — straight to Messages/WhatsApp/email).
  const how = await shareOrCopy({ title: t('app.name'), text: t('resume.share_text'), url: shareUrl.value })
  if (how === 'copied') toast.success(t('resume.link_copied'))
  else if (how === 'failed') toast.error(t('resume.copy_failed'))
}
</script>

<template>
  <section v-if="code && line" class="sa-code-line" aria-labelledby="sa-code-line-title">
    <h2 id="sa-code-line-title" class="sa-code-line__title">
      <SaIcon name="key" :size="18" /> {{ t('resume.your_code') }}
    </h2>
    <code class="sa-code-line__value">{{ code }}</code>
    <span class="sa-code-line__actions">
      <SaButton variant="subtle" size="sm" icon="check" @click="copy">{{ t('resume.copy') }}</SaButton>
      <SaButton variant="subtle" size="sm" icon="share" @click="shareLink">{{ t('resume.share') }}</SaButton>
    </span>
  </section>
  <section v-else-if="code" class="sa-code" :class="{ 'sa-code--compact': compact }" aria-labelledby="sa-code-title">
    <div class="sa-code__head">
      <SaIcon name="key" :size="20" class="sa-code__key" />
      <h2 id="sa-code-title" class="sa-code__title">{{ t('resume.your_code') }}</h2>
    </div>
    <div class="sa-code__row">
      <code class="sa-code__value">{{ code }}</code>
      <span class="sa-code__actions">
        <SaButton variant="ghost" size="sm" icon="check" @click="copy">{{ t('resume.copy') }}</SaButton>
        <SaButton variant="ghost" size="sm" icon="share" @click="shareLink">{{ t('resume.share') }}</SaButton>
      </span>
    </div>
    <SaButton
      variant="subtle"
      size="sm"
      icon="qr"
      class="sa-code__qr-toggle"
      :aria-expanded="qrOpen"
      aria-controls="sa-code-qr"
      @click="toggleQr"
    >
      {{ qrOpen ? t('resume.qr_hide') : t('resume.qr_show') }}
    </SaButton>
    <figure v-if="qrOpen" id="sa-code-qr" class="sa-code__qr">
      <img v-if="qrSrc" :src="qrSrc" :alt="t('resume.qr_alt')" width="240" height="240" />
      <figcaption>{{ t('resume.qr_hint') }}</figcaption>
    </figure>
    <p v-if="!compact" class="sa-code__hint">{{ t('resume.save_hint') }}</p>
  </section>
</template>

<style scoped>
/* Home: one quiet row (wraps to two on a phone: the code, then its buttons). */
.sa-code-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.35rem 0.75rem;
  padding: 0.6rem 0.85rem;
  border-radius: var(--radius-card);
  background: var(--color-surface-2);
}
.sa-code-line__title {
  margin: 0;
  font-size: 0.9rem;
  font-weight: 700;
  color: var(--color-ink-soft);
}
.sa-code-line__value {
  font-family: ui-monospace, 'Cascadia Code', 'Source Code Pro', monospace;
  font-size: 1.1rem;
  font-weight: 800;
  letter-spacing: 0.1em;
  color: var(--color-ink);
  user-select: all;
}
.sa-code-line__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-left: auto;
}
.sa-code {
  /* Query container: the row/stacked switch below keys on the CARD's width, not the viewport, so it
     lays out correctly inside a narrow settings panel as well as a wide content column. */
  container-type: inline-size;
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
  padding: 0.9rem 1rem;
  border-radius: var(--radius-card);
  background: color-mix(in srgb, var(--color-sun) 14%, var(--color-surface));
  border: 1px solid color-mix(in srgb, var(--color-sun) 45%, var(--color-line));
}
.sa-code--compact {
  background: var(--color-surface-2);
  border-color: var(--color-line);
  padding: 0.75rem 0.85rem;
}
.sa-code__head {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}
.sa-code__key {
  font-size: 1.2rem;
}
.sa-code__title {
  margin: 0;
  font-size: 1rem;
  font-weight: 700;
}
/* Phones: code on top, two equal-width buttons below (space-between + wrap stranded them raggedly). */
.sa-code__row {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 0.6rem;
}
.sa-code__actions {
  display: flex;
  flex-wrap: wrap; /* with big text the two buttons stack instead of running off the card */
  gap: 0.5rem;
}
.sa-code__actions > * {
  flex: 1 1 max-content;
}
/* Only go side-by-side when the CARD itself is wide enough for the code + both buttons; otherwise the
   code stays on its own line with the two buttons below (never overflowing a narrow panel). */
@container (min-width: 33rem) {
  .sa-code__row {
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
  }
  .sa-code__actions {
    flex: 0 0 auto;
  }
  .sa-code__actions > * {
    flex: 0 0 auto;
  }
}
.sa-code__value {
  font-family: ui-monospace, 'Cascadia Code', 'Source Code Pro', monospace;
  font-size: clamp(1.25rem, 6vw, 1.6rem);
  font-weight: 800;
  letter-spacing: 0.12em;
  color: var(--color-ink);
  user-select: all;
}
.sa-code__qr-toggle {
  align-self: flex-start;
}
.sa-code__qr {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.5rem;
  margin: 0;
  text-align: center;
}
/* Always dark-on-white with a quiet zone, whatever the theme — scanners need the contrast. */
.sa-code__qr img {
  width: min(240px, 100%);
  height: auto;
  border-radius: 12px;
  background: #ffffff;
  padding: 6px;
  image-rendering: pixelated;
}
.sa-code__qr figcaption {
  font-size: 0.8rem;
  line-height: 1.4;
  color: var(--color-ink-soft);
}
.sa-code__hint {
  margin: 0;
  font-size: 0.8rem;
  line-height: 1.4;
  color: var(--color-ink-soft);
}
</style>
