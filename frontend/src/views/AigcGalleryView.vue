<template>
  <div class="aigc-gallery">
    <section class="aigc-hero wrap" aria-labelledby="aigc-gallery-title">
      <p class="eyebrow">AI GALLERY · 生成作品</p>
      <div class="aigc-hero-row">
        <div class="aigc-hero-copy">
          <h1 id="aigc-gallery-title" class="aigc-title">灵感，有迹可循</h1>
          <p class="aigc-lead">
            看见 AI 生成作品，也看见它背后的模型与创作线索。作者选择公开的提示词，可以直接复制、再次出发。
          </p>
        </div>
        <div class="aigc-cta-group">
          <RouterLink class="btn btn--primary aigc-create-cta" to="/create">
            进入樱花创作工坊 <span aria-hidden="true">→</span>
          </RouterLink>
          <RouterLink class="btn btn--ghost aigc-remix-cta" to="/challenges">
            浏览主题征集
          </RouterLink>
        </div>
      </div>
      <div class="aigc-hero-meta">
        <span class="aigc-compliance">AI 生成 · 显式标识</span>
        <span class="aigc-count" aria-live="polite">
          <template v-if="initialLoading">正在整理作品…</template>
          <template v-else>{{ total }} 件公开作品</template>
        </span>
      </div>
      <p class="aigc-policy">
        本页仅展示审核通过且非人像敏感的 AIGC 作品；提示词仅在作者公开后展示，下载副本包含隐式标识。
      </p>
      <div v-if="featuredChallenge" class="aigc-challenge-bar">
        <span class="aigc-ch-pill">进行中征集</span>
        <span class="aigc-ch-title">{{ featuredChallenge.title }}</span>
        <RouterLink class="aigc-ch-go" :to="`/create?challenge=${encodeURIComponent(featuredChallenge.slug)}`">
          直接去创作投稿 →
        </RouterLink>
        <RouterLink class="aigc-ch-detail" :to="`/challenges/${encodeURIComponent(featuredChallenge.slug)}`">
          查看榜单
        </RouterLink>
      </div>
    </section>

    <section class="aigc-results wrap" aria-label="AI 生成作品列表">
      <EmptyState
        v-if="error && items.length === 0"
        title="AI 作品暂时没加载出来"
        :description="error"
        action-label="重新加载"
        error
        @action="loadPage(true)"
      />
      <EmptyState
        v-else-if="!initialLoading && items.length === 0"
        title="第一批 AI 作品正在路上"
        description="现在还没有可公开浏览的 AIGC 作品。你可以先写一句提示词，创作自己的第一张。"
        action-label="去 AI 创作台"
        @action="router.push('/create')"
      />
      <MasonryGrid
        v-else
        :items="items"
        :loading="initialLoading"
        :max-columns="4"
        :skeleton-rows="3"
        show-aigc-meta
        eager
      />

      <div v-if="error && items.length > 0" class="aigc-more-error" role="status">
        <span>更多作品加载失败，请稍后重试。</span>
        <button type="button" class="btn btn--ghost" @click="loadPage(false)">重试</button>
      </div>
      <div v-else-if="items.length > 0 && !done" class="aigc-load-more">
        <button type="button" class="btn btn--ghost" :disabled="loading" @click="loadPage(false)">
          {{ loading ? '正在加载…' : '加载更多作品' }}
        </button>
      </div>
      <div v-else-if="done && items.length > 0" class="aigc-results-end">
        <p>已看完 · 共 {{ total }} 件 AI 生成作品</p>
        <RouterLink to="/create">带着灵感去创作 →</RouterLink>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { fetchPublicPhotos, type PublicPhoto } from '../api/public'
import { fetchChallenges, type ChallengeSummary } from '../api/challenges'
import EmptyState from '../components/public/EmptyState.vue'
import MasonryGrid from '../components/public/MasonryGrid.vue'

const PAGE_SIZE = 24
const router = useRouter()
const items = ref<PublicPhoto[]>([])
const total = ref(0)
const loading = ref(false)
const initialLoading = ref(true)
const error = ref('')
const featuredChallenge = ref<ChallengeSummary | null>(null)
const done = computed(() => !initialLoading.value && items.value.length >= total.value)

async function loadPage(reset = false) {
  if (loading.value || (!reset && done.value)) return
  loading.value = true
  if (reset) {
    items.value = []
    total.value = 0
    initialLoading.value = true
  }
  error.value = ''
  try {
    const page = await fetchPublicPhotos({
      kind: 'aigc',
      skip: reset ? 0 : items.value.length,
      limit: PAGE_SIZE,
      sort_by: 'published_at',
      sort_order: 'desc',
    })
    items.value = reset ? page.items : [...items.value, ...page.items]
    total.value = page.total
  } catch (cause) {
    error.value = '网络或服务暂时不可用，请稍后再试。'
    console.warn('[aigc-gallery] 作品加载失败', cause)
  } finally {
    loading.value = false
    initialLoading.value = false
  }
}

onMounted(() => {
  void loadPage()
  fetchChallenges()
    .then((res) => {
      featuredChallenge.value = res.items.find((c) => c.phase === 'active') || null
    })
    .catch(() => {})
})
</script>

<style scoped>
.aigc-gallery {
  background:
    radial-gradient(900px 420px at 88% 0%, rgba(232, 98, 140, 0.1), transparent 66%),
    var(--ground);
}

.aigc-hero {
  padding-block: clamp(38px, 5.4vw, 76px) clamp(26px, 3vw, 38px);
}

.aigc-hero-row {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 28px;
  margin-top: 12px;
}

.aigc-hero-copy {
  max-width: 46em;
}

.aigc-title {
  color: var(--ink);
  font-family: var(--display);
  font-size: clamp(48px, 6.4vw, 82px);
  font-weight: 400;
  letter-spacing: 0.02em;
  line-height: 1.1;
}

.aigc-lead {
  max-width: 36em;
  margin-top: 18px;
  color: var(--muted);
  font-size: clamp(15px, 1.3vw, 18px);
  line-height: 1.9;
}

.aigc-cta-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  flex: none;
}

.aigc-create-cta,
.aigc-remix-cta {
  flex: none;
  min-height: 46px;
  padding-inline: 22px;
}

.aigc-challenge-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 14px;
  margin-top: 18px;
  padding: 10px 16px;
  border-radius: 16px;
  background: linear-gradient(90deg, rgba(255, 215, 228, 0.5), rgba(255, 255, 255, 0.92));
  border: 1px solid rgba(201, 58, 99, 0.18);
  font-size: var(--fs-sm);
}

.aigc-ch-pill {
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--sakura-deep);
  color: #fff;
  font-size: 11px;
  font-weight: 600;
}

.aigc-ch-title {
  color: var(--ink);
  font-weight: 600;
}

.aigc-ch-go {
  color: var(--sakura-deep);
  font-weight: 600;
}

.aigc-ch-detail {
  color: var(--muted);
  font-size: var(--fs-xs);
}

.aigc-hero-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 18px;
  margin-top: 24px;
}

.aigc-compliance {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-pill);
  background: var(--surface);
  color: var(--ink);
  font-size: var(--fs-xs);
  font-weight: 600;
}

.aigc-count {
  color: var(--faint);
  font-size: var(--fs-sm);
  font-variant-numeric: tabular-nums;
}

.aigc-policy {
  max-width: 54em;
  margin-top: 14px;
  color: var(--faint);
  font-size: var(--fs-xs);
  line-height: 1.8;
}

.aigc-results {
  min-height: 320px;
  padding-block: clamp(12px, 2vw, 24px) var(--section-gap);
  border-top: 1px solid var(--line);
}

.aigc-load-more,
.aigc-results-end,
.aigc-more-error {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  gap: 14px;
  padding-top: clamp(30px, 4vw, 48px);
  text-align: center;
}

.aigc-results-end {
  color: var(--faint);
  font-size: var(--fs-sm);
}

.aigc-results-end a {
  color: var(--sakura-deep);
  font-weight: 600;
}

.aigc-results-end a:hover {
  text-decoration: underline;
  text-underline-offset: 3px;
}

.aigc-more-error {
  color: var(--muted);
  font-size: var(--fs-sm);
}

.aigc-load-more .btn,
.aigc-more-error .btn {
  min-width: 160px;
}

@media (max-width: 720px) {
  .aigc-hero-row {
    align-items: flex-start;
    flex-direction: column;
    gap: 22px;
  }

  .aigc-title {
    font-size: clamp(44px, 12vw, 58px);
  }

  .aigc-create-cta {
    min-height: 44px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .aigc-create-cta {
    transition: none;
  }
}
</style>
