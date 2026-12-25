<template>
  <div class="share-actions" role="group" aria-label="分享工具">
    <button type="button" @click="share">{{ names[target.kind] }}</button>
    <button v-if="target.kind === 'photo'" type="button" @click="copy">复制链接</button>
    <button class="feature" type="button" @click="open('poster')">{{ posterTitle }}</button>
    <button v-if="target.kind === 'photo' || target.kind === 'collection'" type="button" @click="open('pack')">
      小编引用包
    </button>
    <ShareStudioModal v-if="active === 'poster'" :target="target" @close="active = null" />
    <CitationPackModal v-if="active === 'pack'" :target="target" @close="active = null" />
  </div>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { buildShareEntryUrl, handoff } from '../../share/links'
import { trackShare, trackShareArrival } from '../../share/attribution'
import type { ShareTarget } from '../../share/templates'

const ShareStudioModal = defineAsyncComponent(() => import('./ShareStudioModal.vue'))
const CitationPackModal = defineAsyncComponent(() => import('./CitationPackModal.vue'))
const props = defineProps<{ target: ShareTarget }>()
const active = ref<'poster' | 'pack' | null>(null)
const names = { photo: '分享作品', collection: '分享专题', challenge: '分享活动', creator: '分享主页' }
const posterTitle = computed(() => ({
  photo: '生成宣传图', collection: '生成九宫格海报', creator: '生成创作者名片卡',
  challenge: props.target.challenge?.phase === 'ended' ? '生成参赛纪念卡' : '生成招募卡',
})[props.target.kind])
const message = useMessage()
onMounted(() => trackShareArrival(props.target.kind, props.target.key))
watch(() => props.target.key, () => { active.value = null })

function open(action: 'poster' | 'pack') {
  trackShare('share_intent', props.target.kind)
  active.value = action
}

async function copy() {
  const { kind, key } = props.target
  const url = buildShareEntryUrl(kind, key)
  try {
    await navigator.clipboard.writeText(url)
    trackShare('copy_ok', kind)
    message.success('已复制分享链接')
  } catch { message.info(url, { duration: 10000 }) }
}

async function share() {
  const { kind, key, title } = props.target
  trackShare('share_intent', kind)
  const result = await handoff({ title, url: buildShareEntryUrl(kind, key) })
  if (result === 'shared') trackShare('native_handoff', kind)
  if (result === 'fallback') await copy()
}
</script>

<style scoped>
.share-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-block: 8px; }
button {
  padding: 7px 14px; min-height: 38px; border-radius: 22px; border: 1px solid var(--line-strong, #f2ccd8);
  color: var(--sakura-deep, #ae2e55); background: var(--surface, white); cursor: pointer; font: 600 13px/1.5 system-ui;
}
.feature { background: var(--sakura-mist, #fff1f6); }
button:hover, button:focus-visible { border-color: currentColor; }
@media (pointer: coarse) { button { min-height: 44px; } }
</style>
