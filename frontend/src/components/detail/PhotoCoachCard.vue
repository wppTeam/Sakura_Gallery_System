<template>
  <section class="coach-card" aria-labelledby="coach-heading">
    <div class="coach-head">
      <div class="coach-title-wrap">
        <span class="coach-badge">AI 摄影小助教</span>
        <h2 id="coach-heading" class="coach-title">构图 · 用光 · 后期参考</h2>
      </div>
      <div class="coach-actions">
        <button
          v-if="critique && (isAuthor || auth.isAdmin)"
          type="button"
          class="coach-btn coach-btn--ghost"
          :disabled="loading"
          @click="summon(true)"
        >
          重新分析
        </button>
        <button
          v-else-if="!critique"
          type="button"
          class="coach-btn coach-btn--primary"
          :disabled="loading"
          @click="summon(false)"
        >
          {{ loading ? '小助教正在看图分析…' : '召唤 AI 摄影小助教' }}
        </button>
      </div>
    </div>

    <p v-if="!critique && !loading && !error" class="coach-intro">
      结合画面直方图、EXIF 拍摄参数与视觉大模型，为你生成真诚的优点肯定、构图用光建议与后期调色参考；生成后全站缓存复用，不重复消耗额度。
    </p>

    <p v-if="error" class="coach-error" role="alert">{{ error }}</p>

    <div v-if="critique" class="coach-body">
      <div class="coach-summary-row">
        <span v-if="critique.critique.overall_tone" class="coach-tone">
          {{ critique.critique.overall_tone }}
        </span>
        <p class="coach-summary">{{ critique.critique.summary }}</p>
      </div>

      <div v-if="critique.metrics" class="coach-metrics" aria-label="客观影调直方图指标">
        <span class="coach-metric">
          平均亮度 <b>{{ critique.metrics.mean_luminance ?? '—' }}</b>/255
        </span>
        <span class="coach-metric">
          对比度 <b>{{ critique.metrics.contrast_std ?? '—' }}</b>
        </span>
        <span class="coach-metric">
          高光溢出 <b>{{ critique.metrics.highlight_clip_pct ?? 0 }}%</b>
        </span>
        <span class="coach-metric">
          暗部欠曝 <b>{{ critique.metrics.shadow_crush_pct ?? 0 }}%</b>
        </span>
        <span class="coach-metric">
          饱和度 <b>{{ critique.metrics.saturation_pct ?? '—' }}%</b>
        </span>
      </div>

      <div class="coach-grid">
        <div v-if="critique.critique.strengths?.length" class="coach-block">
          <h3>画面亮点</h3>
          <ul>
            <li v-for="(s, idx) in critique.critique.strengths" :key="idx">{{ s }}</li>
          </ul>
        </div>

        <div v-if="critique.critique.composition_tips?.length" class="coach-block">
          <h3>构图建议</h3>
          <ul>
            <li v-for="(s, idx) in critique.critique.composition_tips" :key="idx">{{ s }}</li>
          </ul>
        </div>

        <div v-if="critique.critique.lighting_tips?.length" class="coach-block">
          <h3>用光与曝光</h3>
          <ul>
            <li v-for="(s, idx) in critique.critique.lighting_tips" :key="idx">{{ s }}</li>
          </ul>
        </div>
      </div>

      <div v-if="editing" class="coach-editing">
        <h3>后期调色参数参考</h3>
        <div class="coach-sliders">
          <span><em>曝光</em>{{ editing.exposure }}</span>
          <span><em>对比度</em>{{ editing.contrast }}</span>
          <span><em>高光</em>{{ editing.highlights }}</span>
          <span><em>阴影</em>{{ editing.shadows }}</span>
          <span><em>色温</em>{{ editing.temperature }}</span>
          <span><em>饱和度</em>{{ editing.saturation }}</span>
        </div>
        <p v-if="editing.note" class="coach-editing-note">{{ editing.note }}</p>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useMessage } from 'naive-ui'
import request from '../../api/index'
import { useAuthStore } from '../../stores/auth'

interface CritiquePayload {
  photo_id: string
  cached: boolean
  metrics: {
    mean_luminance?: number
    contrast_std?: number
    highlight_clip_pct?: number
    shadow_crush_pct?: number
    saturation_pct?: number
  }
  critique: {
    summary?: string
    overall_tone?: string
    strengths?: string[]
    composition_tips?: string[]
    lighting_tips?: string[]
    editing_suggestions?: {
      exposure?: string
      contrast?: string
      highlights?: string
      shadows?: string
      temperature?: string
      saturation?: string
      note?: string
    }
  }
  model_id?: string | null
}

const props = defineProps<{
  workId: string
  isAuthor?: boolean
}>()

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const message = useMessage()

const critique = ref<CritiquePayload | null>(null)
const loading = ref(false)
const error = ref('')

const editing = computed(() => critique.value?.critique?.editing_suggestions ?? null)

async function loadCached(id: string) {
  if (!id) return
  critique.value = null
  error.value = ''
  try {
    const res = await request.get<CritiquePayload | null>(
      `/api/v1/photos/${encodeURIComponent(id)}/critique`,
    )
    if (props.workId === id && res && res.critique) {
      critique.value = res
    }
  } catch {
    // 静默忽略未缓存或无权限
  }
}

async function summon(force: boolean) {
  if (!auth.isAuthenticated) {
    message.info('登录后即可召唤 AI 摄影小助教')
    void router.push({ path: '/login', query: { redirect: route.fullPath } })
    return
  }
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const res = await request.post<CritiquePayload>(
      `/api/v1/photos/${encodeURIComponent(props.workId)}/critique`,
      null,
      { params: force ? { force: true } : undefined, timeout: 60000 },
    )
    critique.value = res
    message.success(res.cached ? '已加载缓存的摄影点评' : 'AI 摄影小助教分析完成')
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    error.value = detail || 'AI 摄影小助教暂时忙碌，请稍后再试'
  } finally {
    loading.value = false
  }
}

watch(
  () => props.workId,
  (id) => {
    void loadCached(id)
  },
  { immediate: true },
)
</script>

<style scoped>
.coach-card {
  margin: 24px 0 12px;
  padding: 20px 22px;
  border-radius: var(--r-card, 16px);
  border: 1px solid var(--line, #f3dde5);
  background: linear-gradient(155deg, var(--surface, #fff) 0%, var(--sakura-mist, #fff6f9) 100%);
}

.coach-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.coach-title-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
}

.coach-badge {
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  color: var(--sakura-deep, #c93a63);
  background: var(--sakura-pale, #fde4ed);
}

.coach-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--ink, #4a2b35);
}

.coach-btn {
  padding: 7px 14px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  border: 1px solid transparent;
  transition: opacity 0.16s ease;
}

.coach-btn--primary {
  background: var(--sakura-deep, #c93a63);
  color: #fff;
}

.coach-btn--ghost {
  background: var(--surface, #fff);
  color: var(--ink-soft, #6a4551);
  border-color: var(--line, #f3dde5);
}

.coach-btn:disabled {
  opacity: 0.6;
  cursor: wait;
}

.coach-intro {
  margin: 12px 0 0;
  font-size: 13px;
  color: var(--muted, #8e6c77);
  line-height: 1.7;
}

.coach-error {
  margin: 12px 0 0;
  font-size: 13px;
  color: #c93a63;
}

.coach-body {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.coach-summary-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px 12px;
}

.coach-tone {
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink, #4a2b35);
  background: rgba(242, 121, 155, 0.16);
}

.coach-summary {
  margin: 0;
  font-size: 14px;
  line-height: 1.7;
  color: var(--ink, #4a2b35);
}

.coach-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 10px 14px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.72);
  border: 1px solid var(--line, #f3dde5);
  font-size: 12px;
  color: var(--muted, #8e6c77);
}

.coach-metrics b {
  color: var(--ink, #4a2b35);
  font-variant-numeric: tabular-nums;
}

.coach-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
}

.coach-block {
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--surface, #fff);
  border: 1px solid var(--line, #f3dde5);
}

.coach-block h3,
.coach-editing h3 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--sakura-deep, #c93a63);
}

.coach-block ul {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink-soft, #5f3d47);
}

.coach-editing {
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--surface, #fff);
  border: 1px solid var(--line, #f3dde5);
}

.coach-sliders {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  font-size: 12px;
  color: var(--ink, #4a2b35);
}

.coach-sliders em {
  font-style: normal;
  color: var(--muted, #8e6c77);
  margin-right: 6px;
}

.coach-editing-note {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--muted, #8e6c77);
}
</style>
