<template>
  <n-modal show preset="card" title="分享工坊 · 宣传图" style="width:min(94vw,780px)" @update:show="emit('close')">
    <div class="studio">
      <div class="proof" aria-live="polite">
        <img v-if="preview" :src="preview" :alt="formats[mode][0] + '预览'" />
        <div v-else-if="failure">
          <p>{{ failure }}</p>
          <button class="btn btn--ghost" @click="retry++">重新生成</button>
        </div>
        <span v-else>正在本地合成…</span>
      </div>
      <div class="options">
        <div class="styles">
          <button v-for="item in choices" :key="item" type="button" class="choice"
            :aria-pressed="mode === item" @click="mode = item">
            <strong>{{ formats[item][0] }}</strong>
            <small>{{ formats[item][1] }} × {{ formats[item][2] }}</small>
          </button>
        </div>
        <p v-if="mode === 'grid'">按当前顺序选取前 9 件，不足 9 件时使用四宫格，最多展示 4 件。</p>
        <p v-if="mode === 'lock'">顶部四分之一预留给锁屏时间。</p>
        <div v-if="target.kind === 'photo'" class="versions">
          <button type="button" :aria-pressed="linked" @click="linked = true">带二维码版</button>
          <button type="button" :aria-pressed="!linked" @click="linked = false">无外链合规版</button>
        </div>
        <p>保留完整构图。发布前请核对每件作品的许可，未获授权请仅分享链接。</p>
        <button class="btn btn--primary" :disabled="!file" @click="send">系统分享 / 保存 PNG</button>
        <button class="btn btn--ghost" :disabled="!file" @click="save">下载 PNG</button>
        <button v-if="target.kind === 'photo'" class="btn btn--ghost" @click="copyCaption">复制小红书配文</button>
        <small>手机也可长按预览图保存</small>
      </div>
    </div>
  </n-modal>
</template>

<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { NModal, useMessage } from 'naive-ui'
import { fetchChallengeDetail } from '../../api/challenges'
import { labelCanvas, verifiedAssets } from '../../share/assets'
import { trackShare } from '../../share/attribution'
import { downloadBlob, handoff } from '../../share/links'
import { formats, caption, renderPoster, challengeTarget, type ShareTarget, type Poster } from '../../share/templates'

const props = defineProps<{ target: ShareTarget }>()
const emit = defineEmits<{ close: [] }>()
const message = useMessage()
const choices = computed<Poster[]>(() => {
  switch (props.target.kind) {
    case 'photo': return ['red', 'instant', 'lock']
    case 'collection': return ['grid']
    case 'creator': return props.target.works.length ? ['creator', 'grid'] : ['creator']
    case 'challenge': return props.target.count ? ['challenge', 'grid'] : ['challenge']
  }
})
const mode = ref<Poster>(choices.value[0])
const linked = ref(true)
const failure = ref('')
const file = shallowRef<File>()
const preview = ref('')
const retry = ref(0)

watch([mode, linked, retry, () => props.target.key], async (_, __, onCleanup) => {
  const abort = new AbortController()
  onCleanup(() => {
    abort.abort()
    if (preview.value) URL.revokeObjectURL(preview.value)
    preview.value = ''
    file.value = undefined
  })
  failure.value = ''
  let target = props.target
  try {
    if (target.kind === 'challenge' && !target.works.length && target.count) {
      target = challengeTarget(await fetchChallengeDetail(target.key))
      abort.signal.throwIfAborted()
    }
    if (mode.value === 'grid' && !target.works.length) throw new Error('暂无公开作品可供拼图')
    const count = mode.value === 'grid' && target.works.length >= 9 ? 9 : 4
    const { assets, label } = await verifiedAssets(target.works.slice(0, count), abort.signal, true)
    target = { ...target, works: assets.map(({ id, title, author, license, is_aigc }) =>
      ({ id, title, author, license, aigc: is_aigc })) }
    const blob = await labelCanvas(await renderPoster(target, mode.value, linked.value, abort.signal), label)
    abort.signal.throwIfAborted()
    file.value = new File([blob], `sakura-${mode.value}.png`, { type: 'image/png' })
    preview.value = URL.createObjectURL(blob)
    trackShare('poster_ready', target.kind)
  } catch (err) {
    if (!abort.signal.aborted) failure.value = (err as Error).message || '生成失败，请稍后重试'
  }
}, { immediate: true })

function save() {
  if (file.value) downloadBlob(file.value, file.value.name)
}
async function send() {
  const current = file.value
  if (!current) return
  const result = await handoff({ files: [current] })
  if (result === 'shared') trackShare('native_handoff', props.target.kind)
  if (result === 'fallback' && file.value === current) save()
}
async function copyCaption() {
  const text = caption(props.target, linked.value)
  try {
    await navigator.clipboard.writeText(text)
    trackShare('copy_ok', props.target.kind)
    message.success('小红书配文已复制')
  } catch { message.info(text, { duration: 10000 }) }
}
</script>

<style scoped>
.studio { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr); align-items: start; gap: 22px; max-height: 75dvh; overflow: auto; }
.proof { background: #f6eff2; display: grid; place-items: center; padding: 16px; min-height: 260px; border-radius: 16px; }
.proof img { max-width: 100%; max-height: 65dvh; object-fit: contain; box-shadow: 0 6px 24px #561c341c; }
.options, .styles { display: grid; gap: 10px; }
.choice, .versions button { padding: 10px; background: transparent; border: 1px solid #f1d5df; border-radius: 12px; cursor: pointer; }
.choice { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }
.versions { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; font-size: 12px; }
.options [aria-pressed=true] { color: #a52150; background: #fff1f6; border-color: #d75480; }
small, p { color: var(--muted, #785867); margin: 0; font-size: 12px; }
@media(max-width:640px) {
  .studio { grid-template-columns: minmax(0, 1fr); gap: 14px; }
  .styles { grid-auto-flow: column; grid-auto-columns: 1fr; gap: 4px; }
  .choice { justify-content: center; padding: 8px 2px; font-size: 12px; }
  .choice small { font-size: 10px; }
  .proof img { max-height: 36dvh; }
  .proof { min-height: 160px; }
}
</style>
