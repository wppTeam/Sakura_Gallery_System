<template>
  <div class="challenges-page">
    <div class="wrap ch-shell">
      <header class="ch-head">
        <div>
          <p class="ch-eyebrow">CHALLENGES · 校园主题征集</p>
          <h1 class="ch-title">主题征集</h1>
          <p class="ch-lead">
            每期围绕一个北化校园主题共创摄影与 AI 衍生作品。社区点赞自然形成热度榜，管理员可将优胜佳作一键收入「社区精选」。
          </p>
        </div>
        <n-button v-if="auth.isAdmin" type="primary" @click="createOpen = true">
          + 新建主题征集
        </n-button>
      </header>

      <div v-if="loading" class="ch-state">正在加载主题征集…</div>
      <div v-else-if="error" class="ch-state ch-state--err">{{ error }}</div>
      <div v-else-if="!items.length" class="ch-empty">
        <p>目前还没有正在进行的主题征集，敬请期待下一期校园共创活动！</p>
        <RouterLink to="/explore" class="btn btn--primary">先去作品广场逛逛</RouterLink>
      </div>

      <div v-else class="ch-grid">
        <article v-for="item in items" :key="item.id" class="ch-card">
          <RouterLink :to="`/challenges/${item.slug}`" class="ch-link">
            <div class="ch-cover">
              <img
                v-if="item.cover_thumb_url"
                :src="resolveThumb(item.cover_thumb_url)"
                :alt="item.title"
                loading="lazy"
              />
              <div v-else class="ch-cover-placeholder">视觉百花 · 征集进行中</div>
              <span class="ch-phase" :class="`is-${item.phase}`">{{ phaseLabel(item.phase) }}</span>
            </div>
            <div class="ch-body">
              <h2 class="ch-card-title">{{ item.title }}</h2>
              <p v-if="item.subtitle" class="ch-card-sub">{{ item.subtitle }}</p>
              <div class="ch-card-foot">
                <span>{{ item.entry_count }} 件参赛作品</span>
                <span v-if="item.ends_at">截止 {{ formatDateShort(item.ends_at) }}</span>
              </div>
            </div>
          </RouterLink>
          <ShareActions class="ch-share" :target="challengeTarget(item)" />
        </article>
      </div>
    </div>

    <!-- 管理员创建主题征集弹窗 -->
    <n-modal
      v-model:show="createOpen"
      preset="card"
      title="新建校园主题征集"
      :bordered="false"
      style="width: min(92vw, 520px)"
    >
      <n-form label-placement="top">
        <n-form-item label="征集标题（必填）">
          <n-input v-model:value="form.title" maxlength="120" placeholder="例如：北化樱花季 2026" />
        </n-form-item>
        <n-form-item label="副标题">
          <n-input v-model:value="form.subtitle" maxlength="200" placeholder="一句话氛围导语" />
        </n-form-item>
        <n-form-item label="活动介绍">
          <n-input v-model:value="form.description" type="textarea" :rows="3" maxlength="2000" />
        </n-form-item>
        <n-form-item label="征集规则">
          <n-input
            v-model:value="form.rules"
            type="textarea"
            :rows="2"
            maxlength="2000"
            placeholder="例如：原创摄影或合规 AIGC 二创，建议采用 CC-BY 4.0 许可"
          />
        </n-form-item>
        <n-form-item label="征集周期（天数，从现在起）">
          <n-input-number v-model:value="form.durationDays" :min="1" :max="180" style="width: 100%" />
        </n-form-item>
      </n-form>
      <template #footer>
        <div style="display: flex; justify-content: flex-end; gap: 10px">
          <n-button @click="createOpen = false">取消</n-button>
          <n-button type="primary" :loading="creating" :disabled="!form.title.trim()" @click="handleCreate">
            发布征集
          </n-button>
        </div>
      </template>
    </n-modal>
  </div>
</template>

<script setup lang="ts">
import ShareActions from '../components/share/ShareActions.vue'
import { challengeTarget } from '../share/templates'
import { onMounted, reactive, ref } from 'vue'
import { useMessage } from 'naive-ui'
import {
  createAdminChallenge,
  fetchChallenges,
  type ChallengePhase,
  type ChallengeSummary,
} from '../api/challenges'
import { useAuthStore } from '../stores/auth'
import { getImageUrl } from '../utils/format'

const auth = useAuthStore()
const message = useMessage()

const items = ref<ChallengeSummary[]>([])
const loading = ref(true)
const error = ref('')

const createOpen = ref(false)
const creating = ref(false)
const form = reactive({
  title: '',
  subtitle: '',
  description: '',
  rules: '',
  durationDays: 14,
})

function phaseLabel(phase: ChallengePhase): string {
  if (phase === 'active') return '征集进行中'
  if (phase === 'upcoming') return '即将开始'
  return '已截稿'
}

function formatDateShort(raw: string): string {
  const d = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : `${raw}Z`)
  if (Number.isNaN(d.getTime())) return raw.slice(0, 10)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function resolveThumb(url: string): string {
  if (/^(https?:)?\/\//.test(url)) return url
  return getImageUrl(url)
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetchChallenges()
    items.value = res.items
  } catch {
    error.value = '加载主题征集失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

async function handleCreate() {
  if (!form.title.trim() || creating.value) return
  creating.value = true
  try {
    const now = new Date()
    const end = new Date(now.getTime() + Math.max(1, form.durationDays) * 86400 * 1000)
    await createAdminChallenge({
      title: form.title.trim(),
      subtitle: form.subtitle.trim() || undefined,
      description: form.description.trim() || undefined,
      rules: form.rules.trim() || undefined,
      starts_at: now.toISOString(),
      ends_at: end.toISOString(),
    })
    message.success('主题征集已发布！')
    createOpen.value = false
    form.title = ''
    form.subtitle = ''
    form.description = ''
    form.rules = ''
    await load()
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    message.error(detail || '创建失败，请稍后重试')
  } finally {
    creating.value = false
  }
}

onMounted(() => {
  document.title = '主题征集 · 视觉百花 Sakura Gallery'
  void load()
})
</script>

<style scoped>
.challenges-page {
  padding: 28px 0 80px;
}

.ch-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 28px;
}

.ch-eyebrow {
  margin: 0;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.16em;
  color: var(--sakura-deep, #c93a63);
}

.ch-title {
  margin: 8px 0 6px;
  font-family: var(--display);
  font-size: clamp(36px, 5vw, 52px);
  font-weight: 400;
  color: var(--ink, #4a2b35);
}

.ch-lead {
  margin: 0;
  max-width: 48em;
  font-size: 14px;
  line-height: 1.8;
  color: var(--muted, #8e6c77);
}

.ch-state,
.ch-empty {
  padding: 48px 24px;
  text-align: center;
  border-radius: var(--r-card, 16px);
  border: 1px dashed var(--line, #f3dde5);
  color: var(--muted, #8e6c77);
}

.ch-empty p {
  margin: 0 0 16px;
}

.ch-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 20px;
}

.ch-card {
  display: flex;
  flex-direction: column;
  border-radius: var(--r-card, 16px);
  overflow: hidden;
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
  text-decoration: none;
  color: inherit;
  transition: transform 0.18s ease, box-shadow 0.18s ease;
}

.ch-link { color: inherit; text-decoration: none; flex: 1; }
.ch-share { padding: 0 16px 8px; }

.ch-card:hover {
  transform: translateY(-2px);
  box-shadow: var(--shadow-soft, 0 8px 24px rgba(201, 58, 99, 0.1));
}

.ch-cover {
  position: relative;
  aspect-ratio: 16 / 10;
  background: linear-gradient(135deg, var(--sakura-mist, #fff6f9), var(--sakura-pale, #fde4ed));
  overflow: hidden;
}

.ch-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.ch-cover-placeholder {
  width: 100%;
  height: 100%;
  display: grid;
  place-items: center;
  font-size: 14px;
  color: var(--sakura-deep, #c93a63);
}

.ch-phase {
  position: absolute;
  top: 12px;
  left: 12px;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background: rgba(255, 255, 255, 0.92);
  color: var(--ink, #4a2b35);
}

.ch-phase.is-active {
  background: var(--sakura-deep, #c93a63);
  color: #fff;
}

.ch-body {
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ch-card-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: var(--ink, #4a2b35);
}

.ch-card-sub {
  margin: 0;
  font-size: 13px;
  color: var(--muted, #8e6c77);
  line-height: 1.6;
}

.ch-card-foot {
  margin-top: 6px;
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--faint, #9e7f89);
}
</style>
