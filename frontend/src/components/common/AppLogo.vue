<script setup lang="ts">
/**
 * EduMaton brand mark — a friendly robot ("automaton") in a graduation cap ("edu"); the same
 * artwork as public/favicon.svg.
 * Crisp vector at any size, themeable via the brand tokens. Decorative by default (aria-hidden):
 * the parent (e.g. the header home link) provides the accessible name.
 */
withDefaults(defineProps<{ size?: number | string; title?: string }>(), { size: 36, title: '' })
</script>

<template>
  <svg
    :width="size"
    :height="size"
    viewBox="0 0 64 64"
    class="sa-app-logo"
    :role="title ? 'img' : undefined"
    :aria-label="title || undefined"
    :aria-hidden="title ? undefined : 'true'"
    focusable="false"
  >
    <title v-if="title">{{ title }}</title>
    <defs>
      <linearGradient id="saLogoBg" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="#5b54ea" />
        <stop offset="1" stop-color="#4338ca" />
      </linearGradient>
    </defs>
    <rect width="64" height="64" rx="15" fill="url(#saLogoBg)" />
    <rect x="5.5" y="36" width="6.5" height="12" rx="3.25" fill="#18c29c" />
    <rect x="52" y="36" width="6.5" height="12" rx="3.25" fill="#18c29c" />
    <rect x="9.5" y="26.5" width="45" height="30" rx="12" fill="#ffffff" />
    <rect x="15" y="32" width="34" height="19" rx="9.5" fill="#1e1b4b" />
    <path d="M20.5 43.5 Q24.5 37.5 28.5 43.5" fill="none" stroke="#3ee8bd" stroke-width="3.2" stroke-linecap="round" />
    <path d="M35.5 43.5 Q39.5 37.5 43.5 43.5" fill="none" stroke="#3ee8bd" stroke-width="3.2" stroke-linecap="round" />
    <g transform="rotate(-7 32 18)">
      <path d="M19.5 21 H44.5 V28.5 Q32 32 19.5 28.5 Z" fill="#1e1b4b" />
      <path
        d="M32 8 L59 17.5 L32 27 L5 17.5 Z"
        fill="#1e1b4b"
        stroke="#a5b4fc"
        stroke-width="1.2"
        stroke-linejoin="round"
      />
      <circle cx="32" cy="17.5" r="2.3" fill="#ffb020" />
      <path d="M32 17.5 Q49 15 55 18.5 V29" fill="none" stroke="#ffb020" stroke-width="2.2" stroke-linecap="round" />
      <rect x="52.6" y="28" width="4.8" height="6.5" rx="2.2" fill="#ffb020" />
    </g>
  </svg>
</template>

<style scoped>
.sa-app-logo {
  display: block;
  flex: none;
  border-radius: 0.7rem;
}
</style>
