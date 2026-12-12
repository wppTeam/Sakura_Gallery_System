<template>
  <n-modal
    :show="show"
    preset="card"
    title="AI 校园二创 Remix"
    :bordered="false"
    style="width: min(94vw, 560px)"
    @update:show="(v: boolean) => emit('update:show', v)"
  >
    <p class="rm-lead">
      基于 <strong>{{ detail.title }}</strong>（{{ detail.license?.name || 'CC 许可' }}）进行 AI 风格衍生创作。发布时将自动保留原作者署名、血缘联动与法定 AI 生成标识。
    </p>

    <div class="rm-presets" role="radiogroup" aria-label="选择二创风格">
      <button
        v-for="p in presets"
        :key="p.key"
        type="button"
        class="rm-preset"
        :class="{ 'is-active': selectedPreset === p.key }"
        :disabled="busy"
        @click="selectedPreset = p.key"
      >
        <strong>{{ p.label }}</strong>
        <small>{{ p.desc }}</small>
      </button>
    </div>

    <div class="rm-field">
      <label class="rm-label" for="rm-custom">附加灵感描述（可选，自定义风格时必填）</label>
      <n-input
        id="rm-custom"
        v-model:value="customPrompt"
        type="textarea"
        :rows="2"
        maxlength="200"
        show-count
        :disabled="busy"
        placeholder="例如：加入微风吹落的樱花花瓣与暖金色夕阳逆光…"
      />
    </div>

    <div v-if="previewUrl" class="rm-preview">
      <img :src="previewUrl" alt="AI 二创预览" />
      <div class="rm-publish-box">
        <n-input v-model:value="publishTitle" maxlength="100" placeholder="给你的二创起个标题" />
        <n-checkbox v-model:checked="consentChecked">
          我确认保留原作者署名，并同意按法定要求展示「AI 生成」标识与写入 XMP 隐式标识
        </n-checkbox>
        <div class="rm-actions">
          <n-button secondary :disabled="publishing" @click="resetDraft">重新生成</n-button>
          <n-button
            type="primary"
            :loading="publishing"
            :disabled="!consentChecked"
            @click="handleDirectPublish"
          >
            一键发布二创作品
          </n-button>
        </div>
      </div>
    </div>

    <div v-else class="rm-footer">
      <p v-if="statusText" class="rm-status">{{ statusText }}</p>
      <p v-if="errorMsg" class="rm-error" role="alert">{{ errorMsg }}</p>
      <div class="rm-actions">
        <n-button secondary :disabled="busy" @click="emit('update:show', false)">取消</n-button>
        <n-button
          type="primary"
          :loading="busy"
          :disabled="busy || (selectedPreset === 'custom' && customPrompt.trim().length < 2)"
          @click="startRemix"
        >
          {{ busy ? 'AI 正在创作中（约 50 秒）…' : '开始 AI 二创（消耗 1 次生图额度）' }}
        </n-button>
      </div>
    </div>
  </n-modal>
</template>

<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import type { WorkDetail } from './workDetail'
import {
  createRemixGeneration,
  fetchAigcImageBlob,
  fetchRemixPresets,
  getAigcGeneration,
  publishGenerationDirect,
  type AigcGeneration,
  type RemixPreset,
} from '../../api/aigc'

const props = defineProps<{
  show: boolean
  detail: WorkDetail
}>()

const emit = defineEmits<{
  'update:show': [value: boolean]
  published: [photoId: string]
}>()

const router = useRouter()
const message = useMessage()

const DEFAULT_PRESETS: RemixPreset[] = [
  { key: 'anime', label: '二次元樱花动画风', desc: '新海诚晴空、丁达尔光线与动漫细腻赛璐璐质感' },
  { key: 'sakura_bloom', label: '樱花满开春日限定', desc: '校园覆满盛放樱花与微风飘落花瓣' },
  { key: 'first_snow', label: '北化初雪冬日静谧', desc: '银装素裹校园、冷蓝雪影与暖黄路灯' },
  { key: 'watercolor', label: '日系水彩手绘插画', desc: '纸纹晕染、明信片质感水彩画风' },
  { key: 'cyber_night', label: '霓虹夜色校园', desc: '雨后倒影、温柔樱粉与靛青霓虹光感' },
  { key: 'custom', label: '自定义风格', desc: '自由输入你的二次创作氛围描述' },
]

const presets = ref<RemixPreset[]>(DEFAULT_PRESETS)
const selectedPreset = ref('anime')
const customPrompt = ref('')
const busy = ref(false)
const publishing = ref(false)
const statusText = ref('')
const errorMsg = ref('')
const activeGen = ref<AigcGeneration | null>(null)
const previewUrl = ref('')
const publishTitle = ref('')
const consentChecked = ref(true)
let pollTimer: ReturnType<typeof setTimeout> | null = null

function clearPreview() {
  if (previewUrl.value) {
    URL.revokeObjectURL(previewUrl.value)
    previewUrl.value = ''
  }
}

function stopPoll() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

function resetDraft() {
  stopPoll()
  clearPreview()
  activeGen.value = null
  statusText.value = ''
  errorMsg.value = ''
}

async function pollGeneration(id: string) {
  try {
    const gen = await getAigcGeneration(id)
    if (!gen) throw new Error('未找到生成记录')
    activeGen.value = gen
    if (gen.status === 'succeeded') {
      const blob = await fetchAigcImageBlob(gen.id)
      clearPreview()
      previewUrl.value = URL.createObjectURL(blob)
      publishTitle.value = `${props.detail.title} · AI 二创`
      busy.value = false
      statusText.value = ''
      return
    }
    if (gen.status === 'failed') {
      busy.value = false
      statusText.value = ''
      errorMsg.value = gen.error || 'AI 生成失败，额度已自动退还'
      return
    }
    statusText.value = gen.status === 'running' ? '百炼模型正在绘制中…' : '正在排队等待生成…'
    pollTimer = setTimeout(() => void pollGeneration(id), 3500)
  } catch (err: unknown) {
    busy.value = false
    statusText.value = ''
    errorMsg.value = (err as Error)?.message || '轮询状态失败'
  }
}

async function startRemix() {
  if (busy.value) return
  busy.value = true
  errorMsg.value = ''
  statusText.value = '正在提交 AI 二创任务…'
  try {
    const gen = await createRemixGeneration({
      sourcePhotoId: props.detail.id,
      stylePreset: selectedPreset.value,
      customPrompt: customPrompt.value,
    })
    activeGen.value = gen
    void pollGeneration(gen.id)
  } catch (err: unknown) {
    busy.value = false
    statusText.value = ''
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    errorMsg.value = detail || '发起二创失败，请稍后重试'
  }
}

async function handleDirectPublish() {
  if (!activeGen.value || publishing.value) return
  publishing.value = true
  try {
    const res = await publishGenerationDirect(activeGen.value.id, {
      title: publishTitle.value,
      promptPublic: true,
      license: props.detail.license?.code === 'CC-BY-SA-4.0' ? 'CC-BY-SA-4.0' : 'CC-BY-4.0',
      consentConfirmed: consentChecked.value,
    })
    message.success('二创作品已直发并进入审核！')
    emit('published', res.photo_id)
    emit('update:show', false)
    void router.push(`/photo/${res.photo_id}`)
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    message.error(detail || '发布失败，请稍后重试')
  } finally {
    publishing.value = false
  }
}

watch(
  () => props.show,
  async (open) => {
    if (open) {
      try {
        const list = await fetchRemixPresets()
        if (list.length) presets.value = list
      } catch {
        // 使用本地默认预设
      }
    } else {
      stopPoll()
    }
  },
)

onBeforeUnmount(() => {
  stopPoll()
  clearPreview()
})
</script>

<style scoped>
.rm-lead {
  margin: 0 0 14px;
  font-size: 13px;
  line-height: 1.7;
  color: var(--muted, #8e6c77);
}

.rm-presets {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 14px;
}

.rm-preset {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
  color: var(--ink, #4a2b35);
  text-align: left;
  cursor: pointer;
}

.rm-preset strong {
  font-size: 13px;
}

.rm-preset small {
  font-size: 11px;
  color: var(--muted, #8e6c77);
  line-height: 1.4;
}

.rm-preset.is-active {
  border-color: var(--sakura-deep, #c93a63);
  background: var(--sakura-mist, #fff6f9);
}

.rm-field {
  margin-bottom: 14px;
}

.rm-label {
  display: block;
  margin-bottom: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink, #4a2b35);
}

.rm-preview img {
  width: 100%;
  max-height: 360px;
  object-fit: contain;
  border-radius: 12px;
  background: var(--sakura-mist, #fff6f9);
  margin-bottom: 12px;
}

.rm-publish-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.rm-status {
  margin: 0 0 10px;
  font-size: 13px;
  color: var(--sakura-deep, #c93a63);
}

.rm-error {
  margin: 0 0 10px;
  font-size: 13px;
  color: #c93a63;
}

.rm-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

@media (max-width: 520px) {
  .rm-presets {
    grid-template-columns: 1fr;
  }
}
</style>
