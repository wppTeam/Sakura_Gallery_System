<template>
  <div class="challenge-detail-page">
    <div class="wrap cd-shell">
      <nav class="cd-crumb" aria-label="面包屑">
        <RouterLink to="/challenges">← 全部主题征集</RouterLink>
      </nav>

      <div v-if="loading" class="cd-state">正在加载主题征集…</div>
      <div v-else-if="error" class="cd-state">{{ error }}</div>

      <template v-else-if="detail">
        <header class="cd-hero">
          <div class="cd-hero-copy">
            <span class="cd-phase" :class="`is-${detail.phase}`">{{ phaseLabel(detail.phase) }}</span>
            <h1 class="cd-title">{{ detail.title }}</h1>
            <p v-if="detail.subtitle" class="cd-sub">{{ detail.subtitle }}</p>
            <p v-if="detail.description" class="cd-desc">{{ detail.description }}</p>
            <div v-if="detail.rules" class="cd-rules">
              <strong>征集规则：</strong>{{ detail.rules }}
            </div>
          </div>
          <div class="cd-hero-actions">
            <n-button
              v-if="detail.phase === 'active'"
              type="primary"
              size="large"
              @click="openSubmitModal"
            >
              投稿参与本期征集
            </n-button>
            <RouterLink v-if="detail.phase === 'active'" :to="`/upload?challenge=${encodeURIComponent(slug)}`">
              <n-button secondary size="large">上传新作参与</n-button>
            </RouterLink>
          </div>
        </header>
        <ShareActions :target="challengeTarget(detail)" />

        <div class="cd-toolbar">
          <span class="cd-count">共 {{ detail.entry_count }} 件公开参赛作品</span>
          <div class="cd-sorts" role="group" aria-label="排序方式">
            <button
              type="button"
              class="cd-sort"
              :class="{ 'is-active': sort === 'popular' }"
              @click="changeSort('popular')"
            >
              🔥 社区赞数榜
            </button>
            <button
              type="button"
              class="cd-sort"
              :class="{ 'is-active': sort === 'newest' }"
              @click="changeSort('newest')"
            >
              🕒 最新投稿
            </button>
          </div>
        </div>

        <div v-if="!detail.entries.length" class="cd-state">
          还没有参赛作品，点击上方「投稿参与本期征集」成为第一位参赛创作者吧！
        </div>

        <div v-else class="cd-grid">
          <article v-for="(entry, idx) in detail.entries" :key="entry.id" class="cd-card">
            <RouterLink :to="`/photo/${entry.id}`" class="cd-thumb">
              <img :src="resolveThumb(entry.thumb_url)" :alt="entry.title" loading="lazy" />
              <span v-if="sort === 'popular' && idx < 3" class="cd-rank">TOP {{ idx + 1 }}</span>
              <span v-if="entry.is_aigc" class="cd-aigc">{{ entry.aigc_label || 'AI 生成' }}</span>
            </RouterLink>
            <div class="cd-meta">
              <RouterLink :to="`/photo/${entry.id}`" class="cd-entry-title">{{ entry.title }}</RouterLink>
              <div class="cd-entry-row">
                <span class="cd-author">
                  {{ entry.author }}
                  <span v-if="entry.author_buct_verified" class="cd-verified">✓</span>
                </span>
                <span class="cd-stats">♥ {{ entry.likes_count }} · 👁 {{ entry.views }}</span>
              </div>
              <button
                v-if="auth.isAdmin"
                type="button"
                class="cd-promote-btn"
                :disabled="promotingId === entry.id"
                @click="handlePromote(entry.id)"
              >
                {{ promotingId === entry.id ? '晋升中…' : '★ 一键收入 L1 社区精选' }}
              </button>
            </div>
          </article>
        </div>
        <div v-if="nextOffset < detail.entry_count" class="cd-state">
          <n-button :loading="loadingMore" @click="load(true)">加载更多参赛作品</n-button>
        </div>
      </template>
    </div>

    <!-- 从我的已发布作品中选择投稿 -->
    <n-modal
      v-model:show="submitOpen"
      preset="card"
      title="选择作品参与本期征集"
      :bordered="false"
      style="width: min(92vw, 520px)"
    >
      <div v-if="myLoading" style="padding: 16px 0; text-align: center; color: var(--muted)">
        正在加载你的作品…
      </div>
      <div v-else-if="!myWorks.length" style="padding: 12px 0; font-size: 13px; color: var(--muted)">
        <p style="margin: 0 0 12px">你还没有可投稿的作品，先去上传一张校园摄影或 AI 二创吧！</p>
        <RouterLink :to="`/upload?challenge=${encodeURIComponent(slug)}`"><n-button type="primary" size="small">前往投稿</n-button></RouterLink>
      </div>
      <div v-else class="cd-pick-list">
        <button
          v-for="work in myWorks"
          :key="work.id"
          type="button"
          class="cd-pick-item"
          :disabled="submittingId === work.id"
          @click="submitWork(work.id)"
        >
          <img :src="getPhotoUrl(work.id, 'thumbnail')" :alt="work.title || '作品'" />
          <span class="cd-pick-title">{{ work.title || work.filename }}</span>
          <span class="cd-pick-go">{{ submittingId === work.id ? '提交中…' : '选这张' }}</span>
        </button>
      </div>
    </n-modal>
  </div>
</template>

<script setup lang="ts">
import ShareActions from '../components/share/ShareActions.vue'
import { challengeTarget } from '../share/templates'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import {
  fetchChallengeDetail,
  promoteChallengeEntry,
  submitPhotoToChallenge,
  type ChallengeDetail,
  type ChallengePhase,
} from '../api/challenges'
import * as photoApi from '../api/photo'
import { useAuthStore } from '../stores/auth'
import { getImageUrl, getPhotoUrl } from '../utils/format'
import type { Photo } from '../types/photo'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const message = useMessage()

const slug = computed(() => String(route.params.slug || ''))
const sort = ref<'popular' | 'newest'>('popular')
const detail = ref<ChallengeDetail | null>(null)
const loading = ref(true)
const error = ref('')
const promotingId = ref<string | null>(null)

const submitOpen = ref(false)
const myLoading = ref(false)
const myWorks = ref<Photo[]>([])
const submittingId = ref<string | null>(null)

function phaseLabel(phase: ChallengePhase): string {
  if (phase === 'active') return '征集进行中'
  if (phase === 'upcoming') return '即将开始'
  return '已截稿'
}

function resolveThumb(url: string): string {
  if (/^(https?:)?\/\//.test(url)) return url
  return getImageUrl(url)
}

const loadingMore = ref(false)
const nextOffset = ref(0)
let requestSeq = 0

async function load(append = false) {
  if (!slug.value || (append && (loading.value || loadingMore.value))) return
  const seq = ++requestSeq
  loading.value = !append
  loadingMore.value = append
  error.value = ''
  const offset = append ? nextOffset.value : 0
  try {
    const res = await fetchChallengeDetail(slug.value, sort.value, offset)
    if (seq !== requestSeq) return
    nextOffset.value = res.entries.length ? offset + res.entries.length : res.entry_count
    if (append && detail.value) {
      const seen = new Set(detail.value.entries.map(entry => entry.id))
      res.entries = [...detail.value.entries, ...res.entries.filter(entry => !seen.has(entry.id))]
    }
    detail.value = res
    document.title = `${res.title} · 主题征集 · 视觉百花`
  } catch {
    if (seq !== requestSeq) return
    if (append) message.error('加载参赛作品失败，请重试')
    else error.value = '主题征集不存在或暂时无法加载'
  } finally {
    if (seq === requestSeq) loading.value = loadingMore.value = false
  }
}

function changeSort(next: 'popular' | 'newest') {
  if (sort.value === next) return
  sort.value = next
  void load()
}

async function openSubmitModal() {
  if (!auth.isAuthenticated) {
    message.info('登录后即可投稿参与本期征集')
    void router.push({ path: '/login', query: { redirect: route.fullPath } })
    return
  }
  submitOpen.value = true
  myLoading.value = true
  try {
    const res = await photoApi.getMySubmissions({ limit: 50 })
    myWorks.value = (res.items || []).filter((p) => p.status !== 'rejected')
  } catch {
    myWorks.value = []
  } finally {
    myLoading.value = false
  }
}

async function submitWork(photoId: string) {
  submittingId.value = photoId
  try {
    const res = await submitPhotoToChallenge(slug.value, photoId)
    message.success(res.message)
    submitOpen.value = false
    await load()
  } catch (err: unknown) {
    const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    message.error(msg || '投稿失败，请稍后重试')
  } finally {
    submittingId.value = null
  }
}

async function handlePromote(photoId: string) {
  promotingId.value = photoId
  try {
    const res = await promoteChallengeEntry(slug.value, photoId)
    message.success(res.message)
  } catch (err: unknown) {
    const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    message.error(msg || '晋升失败')
  } finally {
    promotingId.value = null
  }
}

watch(slug, () => void load(), { immediate: true })
</script>

<style scoped>
.challenge-detail-page {
  padding: 24px 0 80px;
}

.cd-crumb a {
  font-size: 13px;
  color: var(--muted, #8e6c77);
  text-decoration: none;
}

.cd-hero {
  margin: 16px 0 24px;
  padding: 24px 26px;
  border-radius: var(--r-card, 16px);
  border: 1px solid var(--line, #f3dde5);
  background: linear-gradient(150deg, var(--surface, #fff) 0%, var(--sakura-mist, #fff6f9) 100%);
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-end;
  gap: 18px;
}

.cd-phase {
  display: inline-block;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  background: var(--sakura-pale, #fde4ed);
  color: var(--sakura-deep, #c93a63);
}

.cd-phase.is-active {
  background: var(--sakura-deep, #c93a63);
  color: #fff;
}

.cd-title {
  margin: 10px 0 6px;
  font-family: var(--display);
  font-size: clamp(32px, 4.4vw, 48px);
  font-weight: 400;
  color: var(--ink, #4a2b35);
}

.cd-sub {
  margin: 0 0 8px;
  font-size: 15px;
  color: var(--ink-soft, #5e3b46);
}

.cd-desc,
.cd-rules {
  margin: 6px 0 0;
  max-width: 54em;
  font-size: 13px;
  line-height: 1.7;
  color: var(--muted, #8e6c77);
}

.cd-hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.cd-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 18px;
}

.cd-count {
  font-size: 13px;
  color: var(--muted, #8e6c77);
}

.cd-sorts {
  display: flex;
  gap: 8px;
}

.cd-sort {
  padding: 6px 14px;
  border-radius: 999px;
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
  color: var(--ink-soft, #5e3b46);
  font-size: 13px;
  cursor: pointer;
}

.cd-sort.is-active {
  border-color: var(--sakura-deep, #c93a63);
  background: var(--sakura-mist, #fff6f9);
  color: var(--sakura-deep, #c93a63);
  font-weight: 600;
}

.cd-state {
  padding: 48px 24px;
  text-align: center;
  color: var(--muted, #8e6c77);
}

.cd-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 18px;
}

.cd-card {
  border-radius: 14px;
  overflow: hidden;
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
  display: flex;
  flex-direction: column;
}

.cd-thumb {
  position: relative;
  aspect-ratio: 4 / 3;
  background: var(--sakura-mist, #fff6f9);
  overflow: hidden;
}

.cd-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.cd-rank {
  position: absolute;
  top: 10px;
  left: 10px;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background: #c93a63;
  color: #fff;
}

.cd-aigc {
  position: absolute;
  top: 10px;
  right: 10px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  background: rgba(35, 22, 28, 0.78);
  color: #fff;
}

.cd-meta {
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.cd-entry-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--ink, #4a2b35);
  text-decoration: none;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.cd-entry-row {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--muted, #8e6c77);
}

.cd-verified {
  color: var(--sakura-deep, #c93a63);
  font-weight: 700;
}

.cd-promote-btn {
  margin-top: 4px;
  padding: 5px 10px;
  border-radius: 8px;
  border: 1px solid var(--sakura-deep, #c93a63);
  background: var(--sakura-mist, #fff6f9);
  color: var(--sakura-deep, #c93a63);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.cd-pick-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 360px;
  overflow-y: auto;
}

.cd-pick-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
  color: var(--ink, #4a2b35);
  cursor: pointer;
  text-align: left;
}

.cd-pick-item img {
  width: 48px;
  height: 36px;
  object-fit: cover;
  border-radius: 6px;
}

.cd-pick-title {
  flex: 1;
  font-size: 13px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cd-pick-go {
  font-size: 12px;
  color: var(--sakura-deep, #c93a63);
}
</style>
