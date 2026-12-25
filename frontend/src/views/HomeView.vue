<template>
  <div class="home">
    <!-- ============ 首屏 ============ -->
    <section class="hero" aria-labelledby="hero-title">
      <div class="hero-noise" aria-hidden="true" />
      <div class="hero-petals" aria-hidden="true">
        <span
          v-for="(petal, index) in PETALS"
          :key="index"
          class="petal"
          :style="petal"
        />
      </div>

      <div class="wrap hero-grid">
        <div class="hero-copy">
          <p class="eyebrow hero-eyebrow hero-enter" style="--enter: 0ms">
            SAKURA GALLERY · 北化学生自建开源平台
          </p>

          <h1 id="hero-title" class="hero-title hero-enter" style="--enter: 60ms">
            <span class="hero-title-ink">视觉</span><span class="hero-title-sakura">百花</span>
          </h1>

          <p class="hero-lead hero-enter" style="--enter: 120ms">
            北化学生自己的开源图像平台。<br />校园的一年，由光的一日、四季<br />与樱色光谱索引。
          </p>

          <div class="hero-search hero-enter" style="--enter: 180ms">
            <SearchBar
              v-model="heroKeyword"
              size="lg"
              placeholder="搜标题、标签或作者"
              button-text="搜索"
              @submit="goSearch"
            />
          </div>

          <p class="hero-now hero-enter" style="--enter: 240ms">
            <span class="now-dot" aria-hidden="true" />
            此刻 <strong>{{ nowTerm.name }}</strong> · {{ nowSeason.label }} ·
            下一番花信 <strong>{{ nextBloomInfo.text }}</strong>
          </p>

          <p class="hero-stats hero-enter" style="--enter: 300ms">
            <a class="hero-stat-link" :href="`#feed`">{{ totalText }}</a>
            <span class="hero-stat-sep" aria-hidden="true">·</span>
            <span>四时</span>
            <span class="hero-stat-sep" aria-hidden="true">·</span>
            <span>一日四光</span>
            <span class="hero-stat-sep" aria-hidden="true">·</span>
            <RouterLink class="hero-stat-link" to="/landmarks">探索北化八景 →</RouterLink>
          </p>
        </div>

        <TodayLightHero
          class="hero-enter"
          style="--enter: 100ms"
          :periods="lightPeriods"
          :loading="lightLoading"
        />
      </div>
    </section>

    <!-- ============ 最新作品 ============ -->
    <section id="feed" class="section feed-section" aria-labelledby="feed-title">
      <div class="wrap">
        <SectionHeader
          title-id="feed-title"
          eyebrow="LATEST"
          title="校园的样子"
          :description="`每一张都保留原始构图与作者署名。${activeSeason ? `${activeSeason.label}正在被看见。` : '从此刻的光开始。'}`"
          :count="feedCountText"
          more-label="全部作品"
          more-to="/explore?scope=all"
        >
          <template #default>
            <div class="topic-row" role="group" aria-label="按季节筛选最新作品">
              <TopicChip label="全部" :active="!activeSeason" @select="selectSeason(null)" />
              <TopicChip
                v-for="season in SEASONS"
                :key="season.key"
                :label="season.char"
                :season="season.key"
                :active="activeSeason?.key === season.key"
                :count="seasonCounts[season.key] || undefined"
                @select="selectSeason(season)"
              />
            </div>
          </template>
        </SectionHeader>

        <div v-if="feedError" class="feed-state" role="status">
          <EmptyState
            :title="'作品暂时没加载出来'"
            :description="feedError"
            action-label="重试"
            error
            @action="loadFeed()"
          />
        </div>
        <EmptyState
          v-else-if="!feedLoading && latest.length === 0"
          title="这里还没有作品"
          description="第一批照片正在路上。你也可以成为第一个把校园放进来的人。"
          action-label="去投稿"
          @action="$router.push('/upload')"
        />
        <MasonryGrid
          v-else
          :items="latest"
          :loading="feedLoading"
          :max-columns="3"
          :skeleton-rows="3"
        />

        <div class="feed-foot">
          <RouterLink class="link-arrow" to="/explore">
            进入探索页
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path d="M3 8h9M8.5 3.8 12.7 8l-4.2 4.2" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
          </RouterLink>
        </div>
      </div>
    </section>

    <div ref="challengeAnchor" />
    <!-- ============ 进行中主题征集（非空时展示） ============ -->
    <section
      v-if="activeChallenges.length > 0"
      class="home-challenges"
      aria-label="正在进行的校园主题征集"
    >
      <div class="wrap">
        <div class="hc-strip">
          <div class="hc-head">
            <span class="hc-badge">正在征集 · CHALLENGE</span>
            <RouterLink class="hc-all" to="/challenges">全部活动 →</RouterLink>
          </div>
          <div class="hc-cards">
            <article
              v-for="ch in activeChallenges.slice(0, 2)"
              :key="ch.slug"
              class="hc-card"
            >
              <div class="hc-card-copy">
                <h3>
                  <RouterLink :to="`/challenges/${encodeURIComponent(ch.slug)}`">
                    {{ ch.title }}
                  </RouterLink>
                </h3>
                <p v-if="ch.subtitle">{{ ch.subtitle }}</p>
              </div>
              <div class="hc-card-actions">
                <RouterLink
                  class="hc-btn hc-btn--primary"
                  :to="challengePrimaryTo(ch)"
                >
                  {{ isAiChallenge(ch) ? 'AI 工坊创作投稿' : '查看征集并投稿' }}
                </RouterLink>
                <RouterLink
                  class="hc-btn"
                  :to="`/challenges/${encodeURIComponent(ch.slug)}`"
                >
                  查看榜单 ({{ ch.entry_count }})
                </RouterLink>
              </div>
            </article>
          </div>
        </div>
      </div>
    </section>

    <!-- ============ 四季 ============ -->
    <section ref="seasonAnchor" id="seasons" class="seasons" aria-labelledby="seasons-title">
      <div class="wrap seasons-head">
        <SectionHeader
          title-id="seasons-title"
          eyebrow="FOUR SEASONS"
          title="一年四时，各有各的颜色"
          description="以节气为轴，校园的四季与一天里的四段光各自成篇。"
        />
      </div>

      <SeasonBand
        v-for="(season, index) in SEASONS"
        :key="season.key"
        :season="season"
        :index="index + 1"
        :photos="seasonPhotos[season.key]"
        :count="seasonTotals[season.key]"
        :loading="seasonLoading[season.key]"
        :flip="index % 2 === 1"
      />
    </section>

    <!-- ============ 主题专题 ============ -->
    <section
      v-if="collections.length || collectionsLoading"
      ref="collectionAnchor" id="collections"
      class="section collections-section"
      aria-labelledby="collections-title"
    >
      <div class="wrap">
        <SectionHeader
          title-id="collections-title"
          eyebrow="CURATED COLLECTIONS"
          title="主题专题"
          description="年度相册、校园四季，按作者原意策展——一条被认真排过序的观看路线。"
          more-label="全部专题"
          more-to="/collections"
        />

        <div
          v-if="collectionsLoading && !collections.length"
          class="collections-rail"
          aria-hidden="true"
        >
          <div
            v-for="index in 4"
            :key="index"
            class="collections-rail-cell"
          >
            <div class="collections-skeleton" />
          </div>
        </div>

        <div v-if="railOverflow" class="rail-controls">
          <button type="button" aria-label="上一页专题" :disabled="atStart" @click="pageRail(-1)">←</button>
          <button type="button" aria-label="下一页专题" :disabled="atEnd" @click="pageRail(1)">→</button>
        </div>
        <ul v-if="collections.length" ref="rail" @scroll.passive="measureRail" class="collections-rail" aria-label="主题专题列表" tabindex="0">
          <li
            v-for="collection in collections"
            :key="collection.slug"
            class="collections-rail-cell"
          >
            <CollectionCard :collection="collection" />
          </li>
        </ul>
      </div>
    </section>

    <!-- ============ 光的一日 ============ -->
    <section id="light" class="section light-section" aria-labelledby="light-title">
      <div class="wrap">
        <SectionHeader
          title-id="light-title"
          eyebrow="LIGHT OF DAY"
          title="光的一日"
          description="按拍摄时刻自动归位——晨 05:00–09:00、昼 09:00–15:00、暮 15:00–19:00、夜 19:00–05:00，同一条路在光里换四次衣服。"
          more-label="全部专题"
          more-to="/collections"
        />

        <ul v-if="lightLoading && !lightPeriods.length" class="light-grid" aria-hidden="true">
          <li v-for="index in 4" :key="index" class="light-skeleton" />
        </ul>

        <ul v-else class="light-grid" aria-label="今日之光四个时段">
          <li v-for="period in lightCards" :key="period.key">
            <LightCard :period="period" :current="period.key === currentPeriodKey" />
          </li>
        </ul>

      </div>
    </section>

    <!-- ============ 樱色光谱 ============ -->
    <section
      v-if="spectrum.length || spectrumLoading"
      ref="spectrumAnchor" id="spectrum"
      class="section spectrum-section"
      aria-labelledby="spectrum-title"
    >
      <div class="wrap">
        <SectionHeader
          title-id="spectrum-title"
          eyebrow="SAKURA SPECTRUM"
          title="樱色光谱"
          description="按作品主色自动归入五张色卡——不是我们挑的，是颜色自己长出来的。"
          more-label="全部光谱"
          more-to="/spectrum"
        />

        <div
          v-if="spectrumLoading && !spectrum.length"
          class="spectrum-rail"
          aria-hidden="true"
        >
          <div
            v-for="index in 5"
            :key="index"
            class="spectrum-chip spectrum-chip--skeleton"
          />
        </div>

        <ul v-else class="spectrum-rail" aria-label="樱色光谱色卡">
          <li v-for="palette in spectrum" :key="palette.key" class="spectrum-cell">
            <RouterLink
              class="spectrum-chip"
              :to="`/spectrum#band-${palette.key}`"
              :style="{ '--band': palette.hex }"
            >
              <span class="spectrum-swatch" aria-hidden="true" />
              <span class="spectrum-chip-body">
                <span class="spectrum-name">{{ palette.name }}</span>
                <span class="spectrum-count">{{ palette.photoCount }} 件作品</span>
              </span>
              <span class="spectrum-arrow" aria-hidden="true">→</span>
            </RouterLink>
          </li>
        </ul>
      </div>
    </section>

    <!-- ============ 发现创作者 ============ -->
    <div ref="creatorAnchor"><CreatorDiscoverRail v-if="showCreators" /></div>

    <!-- ============ 投稿 CTA ============ -->
    <section id="join" class="section join-section" aria-labelledby="join-title">
      <div class="wrap">
        <div class="join-card">
          <div class="join-copy">
            <p class="eyebrow">JOIN IN</p>
            <h2 id="join-title" class="join-title">把你的校园<br />也放进来</h2>
            <p class="join-lead">
              投稿即发布。原图保留原始构图，署名与授权协议由你选择；AI 生成图像会自动带上显式标识。
            </p>
            <div class="join-actions">
              <RouterLink class="btn btn--primary btn--lg" to="/upload">开始投稿</RouterLink>
              <RouterLink class="btn btn--ghost btn--lg" to="/explore">先逛逛</RouterLink>
            </div>
            <p class="join-note">支持 JPG / PNG / WebP，单张不超过 20MB。</p>
          </div>

          <figure class="join-figure">
            <img
              v-if="joinPhoto"
              class="join-img"
              :src="joinPhoto.thumbUrl"
              :alt="joinPhoto.title"
              width="900"
              height="675"
              loading="lazy"
              decoding="async"
            />
            <img
              v-else
              class="join-img"
              src="/art/spring-sm.webp"
              srcset="/art/spring-sm.webp 900w, /art/spring.webp 1472w"
              sizes="(max-width: 900px) 100vw, 560px"
              alt="春季季相插画"
              width="1472"
              height="1140"
              loading="lazy"
              decoding="async"
            />
            <figcaption class="join-credit">
              {{ joinPhoto ? `《${joinPhoto.title}》 · ${joinPhoto.author}` : '季相插画 · AI 生成' }}
            </figcaption>
          </figure>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { fetchLightOfDay, fetchSpectrum, fetchPublicPhotos, type PublicPhoto } from '../api/public'
import {
  SEASONS,
  currentSeason,
  currentTerm,
  nextBloom,
  type SeasonKey,
  type SeasonMeta,
} from '../constants/public'
import EmptyState from '../components/public/EmptyState.vue'
import CollectionCard from '../components/public/CollectionCard.vue'
import LightCard from '../components/public/LightCard.vue'
import TodayLightHero from '../components/home/TodayLightHero.vue'
import MasonryGrid from '../components/public/MasonryGrid.vue'
import SearchBar from '../components/public/SearchBar.vue'
import SeasonBand from '../components/public/SeasonBand.vue'
import SectionHeader from '../components/public/SectionHeader.vue'
import TopicChip from '../components/public/TopicChip.vue'
import CreatorDiscoverRail from '../components/creator/CreatorDiscoverRail.vue'
import {
  fetchCollections,
  type CollectionSummary,
  type LightPeriod,
  type SpectrumPalette,
} from '../api/collections'
import { fetchChallenges, type ChallengeSummary } from '../api/challenges'
import { LIGHT_PERIOD_META, currentLightKey } from '../components/home/period'

const router = useRouter()

/* ---------- 首屏：此刻（真实节气历法） ---------- */
const nowTerm = currentTerm()
const nowSeason = currentSeason()
const upcomingBloom = nextBloom()
const nextBloomInfo = {
  text: `${upcomingBloom.month}月${upcomingBloom.ten}的${upcomingBloom.name}`,
}

const PETALS = Array.from({ length: window.innerWidth <= 720 ? 6 : 10 }, (_, index) => {
  const left = [6, 22, 37, 51, 64, 78, 90, 14, 46, 70][index % 10]
  const drift = [46, -38, 30, -52, 24, 38, -30, 58, -44, 20][index % 10]
  const spin = [320, -280, 360, -330, 260, -300, 340, -260, 300, -350][index % 10]
  return {
    left: `${left}%`,
    top: `${-6 - (index % 4) * 4}%`,
    '--drift': `${drift}px`,
    '--spin': `${spin}deg`,
    '--petal-opacity': index % 3 === 0 ? '0.5' : '0.32',
    '--travel': `${560 + (index % 5) * 46}px`,
    width: `${9 + (index % 4) * 2}px`,
    height: `${8 + (index % 4) * 2}px`,
    animationDuration: `${15 + (index % 5) * 1.6}s`,
    animationDelay: `${-index * 1.7}s`,
  } as Record<string, string>
})

const heroKeyword = ref('')
const total = ref(0)

const totalText = computed(() => (total.value ? `北化精选 ${total.value} 件` : '正在收录校园的四季'))

function goSearch(keyword: string) {
  router.push(keyword ? { path: '/search', query: { q: keyword } } : { path: '/search' })
}

/* ---------- 最新作品（真实 API） ---------- */
const latest = ref<PublicPhoto[]>([])
const feedLoading = ref(true)
const feedError = ref('')
const activeSeason = ref<SeasonMeta | null>(null)
const seasonCounts = ref<Partial<Record<SeasonKey, number>>>({})

const feedCountText = computed(() => {
  const count = activeSeason.value ? seasonCounts.value[activeSeason.value.key] || 0 : total.value
  return count ? `共 ${count} 张` : '—'
})

let feedSeq = 0
async function loadFeed() {
  const seq = ++feedSeq
  feedLoading.value = true
  feedError.value = ''
  try {
    const page = await fetchPublicPhotos({
      scope: activeSeason.value ? 'campus' : 'picks',
      limit: 12,
      season: activeSeason.value?.label,
      sort_by: 'published_at',
      sort_order: 'desc',
    })
    if (seq !== feedSeq) return
    latest.value = page.items
    if (!activeSeason.value) total.value = page.total
    else seasonCounts.value = { ...seasonCounts.value, [activeSeason.value.key]: page.total }
  } catch (error) {
    if (seq !== feedSeq) return
    latest.value = []
    feedError.value = '网络或服务暂时不可用，请稍后重试。'
    console.warn('[home] 最新作品加载失败', error)
  } finally {
    if (seq === feedSeq) feedLoading.value = false
  }
}

function selectSeason(season: SeasonMeta | null) {
  if (activeSeason.value?.key === season?.key) return
  activeSeason.value = season
  loadFeed()
}

/* ---------- 四季（每季取 4 张真实作品） ---------- */
const seasonPhotos = ref<Record<SeasonKey, PublicPhoto[]>>({
  spring: [],
  summer: [],
  autumn: [],
  winter: [],
})
const seasonTotals = ref<Partial<Record<SeasonKey, number>>>({})
const seasonLoading = ref<Record<SeasonKey, boolean>>({
  spring: true,
  summer: true,
  autumn: true,
  winter: true,
})

async function loadSeason(season: SeasonMeta) {
  try {
    const page = await fetchPublicPhotos({
      scope: 'campus',
      season: season.label,
      limit: 4,
      sort_by: 'published_at',
      sort_order: 'desc',
    })
    seasonPhotos.value[season.key] = page.items
    seasonTotals.value[season.key] = page.total
  } catch (error) {
    console.warn(`[home] ${season.label}作品加载失败`, error)
  } finally {
    seasonLoading.value[season.key] = false
  }
}

const joinPhoto = computed(() => latest.value[0] || null)

/* ---------- 主题专题（策展集合） ---------- */
const collections = ref<CollectionSummary[]>([])
const collectionsLoading = ref(true)

async function loadCollections() {
  collectionsLoading.value = true
  try {
    const data = await fetchCollections({ limit: 12 })
    collections.value = data.items
  } catch (error) {
    collections.value = []
    console.warn('[home] 主题专题加载失败', error)
  } finally {
    collectionsLoading.value = false
  }
}

/* ---------- 光的一日（今日之光，真实接口） ---------- */
const lightPeriods = ref<LightPeriod[]>([])
const lightLoading = ref(true)
const currentPeriodKey = computed(() => currentLightKey())

const lightCards = computed<LightPeriod[]>(() => {
  if (lightPeriods.value.length) return lightPeriods.value
  // 接口失败/全空：仍渲染四张占位卡，hero 自动降级为插画
  return LIGHT_PERIOD_META.map((meta) => ({
    key: meta.key,
    slug: `light-${meta.key}`,
    label: meta.label,
    timeRange: meta.timeRange,
    title: `${meta.label} · 整理中`,
    subtitle: '',
    intro: '',
    photoCount: 0,
    photos: [],
  }))
})

async function loadLightPeriods() {
  lightLoading.value = true
  try {
    const data = await fetchLightOfDay({ per_period: 4, scope: 'campus' })
    lightPeriods.value = data.periods
  } catch (error) {
    lightPeriods.value = []
    console.warn('[home] 今日之光加载失败', error)
  } finally {
    lightLoading.value = false
  }
}

/* ---------- 樱色光谱 ---------- */
const spectrum = ref<SpectrumPalette[]>([])
const spectrumLoading = ref(true)

async function loadSpectrum() {
  spectrumLoading.value = true
  try {
    const data = await fetchSpectrum()
    spectrum.value = data.palettes.filter((item) => Boolean(item.slug))
  } catch (error) {
    spectrum.value = []
    console.warn('[home] 樱色光谱加载失败', error)
  } finally {
    spectrumLoading.value = false
  }
}

/* ---------- 进行中主题征集 ---------- */
const activeChallenges = ref<ChallengeSummary[]>([])

/** 按标题/副标题/slug 判断是否为 AI / Remix 类征集，避免通用描述词误判纯摄影征集 */
function isAiChallenge(ch: ChallengeSummary): boolean {
  const text = [ch.title, ch.subtitle, ch.slug]
    .filter(Boolean)
    .join(' ')
  return /\b(?:ai|aigc|remix)\b|二创|重绘|AI\s*工坊|生图/i.test(text)
}

function challengePrimaryTo(ch: ChallengeSummary): string {
  const slug = encodeURIComponent(ch.slug)
  return isAiChallenge(ch) ? `/create?challenge=${slug}` : `/challenges/${slug}`
}

async function loadActiveChallenges() {
  try {
    const res = await fetchChallenges()
    activeChallenges.value = res.items.filter((c) => c.phase === 'active')
  } catch {
    activeChallenges.value = []
  }
}

const rail = ref<HTMLElement>()
const railOverflow = ref(false)
const atStart = ref(true)
const atEnd = ref(false)
let resize: ResizeObserver | undefined
function measureRail() {
  const el = rail.value
  if (!el) return
  const max = el.scrollWidth - el.clientWidth
  railOverflow.value = max > 1
  atStart.value = el.scrollLeft <= 1
  atEnd.value = el.scrollLeft >= max - 1
}
function pageRail(direction: number) {
  const el = rail.value
  if (el) el.scrollBy({ left: direction * el.clientWidth, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
}
watch(rail, el => {
  resize?.disconnect()
  if (!el) return
  measureRail()
  if (typeof ResizeObserver !== 'undefined') {
    resize = new ResizeObserver(measureRail)
    resize.observe(el)
  }
}, { flush: 'post' })

const challengeAnchor = ref<HTMLElement>()
const seasonAnchor = ref<HTMLElement>()
const collectionAnchor = ref<HTMLElement>()
const spectrumAnchor = ref<HTMLElement>()
const creatorAnchor = ref<HTMLElement>()
const showCreators = ref(false)
let lazyObserver: IntersectionObserver | undefined
type Job = () => Promise<void>
const pending: Job[] = []
let running = 0
let disposed = false
let creatorsRequested = false
function drain() {
  if (disposed) return
  while (running < 2 && pending.length) {
    const run = pending.shift()!
    running++
    void run().finally(() => {
      running--
      drain()
    })
  }
  // 创作者组件自行发请求，先等同批进入视野的任务完成。
  if (creatorsRequested && running === 0) showCreators.value = true
}

onMounted(() => {
  void loadFeed()
  void loadLightPeriods()
  const jobs = new Map<Element, Job[]>([
    [challengeAnchor.value!, [loadActiveChallenges]],
    [seasonAnchor.value!, SEASONS.map(season => () => loadSeason(season))],
    [collectionAnchor.value!, [loadCollections]],
    [spectrumAnchor.value!, [loadSpectrum]],
    [creatorAnchor.value!, []],
  ])
  if (typeof IntersectionObserver === 'undefined') {
    pending.push(...Array.from(jobs.values()).flat())
    creatorsRequested = true
    drain()
    return
  }
  lazyObserver = new IntersectionObserver(entries => {
    for (const { target, isIntersecting } of entries) {
      if (!isIntersecting) continue
      lazyObserver?.unobserve(target)
      pending.push(...(jobs.get(target) || []))
      jobs.delete(target)
      if (target === creatorAnchor.value) creatorsRequested = true
    }
    drain()
  }, { rootMargin: '600px' })
  jobs.forEach((_, el) => lazyObserver?.observe(el))
})

onBeforeUnmount(() => {
  disposed = true
  lazyObserver?.disconnect()
  resize?.disconnect()
  pending.length = 0
})
</script>

<style scoped>
.rail-controls { display: none; }
@media (min-width: 901px) {
  .rail-controls { display: flex; justify-content: flex-end; gap: 8px; margin-block: 6px; }
  .rail-controls button {
    width: 44px;
    height: 44px;
    border: 1px solid var(--line-strong);
    border-radius: 50%;
    background: var(--surface);
    font-size: 22px;
    cursor: pointer;
  }
  .rail-controls button:hover:enabled { color: var(--sakura-deep); border-color: currentColor; }
  .rail-controls button:disabled { opacity: .4; cursor: default; }
}
/* ============================================================
   首屏
   ============================================================ */
.hero {
  position: relative;
  overflow: hidden;
  padding-block: clamp(36px, 5.4vw, 74px) clamp(44px, 6vw, 84px);
}

.home-challenges {
  margin-top: -12px;
  padding-bottom: clamp(18px, 2.4vw, 28px);
}

.hc-strip {
  padding: clamp(14px, 1.8vw, 20px) clamp(16px, 2vw, 24px);
  border-radius: 22px;
  background: linear-gradient(125deg, rgba(255, 215, 228, 0.45), rgba(255, 255, 255, 0.95) 60%, rgba(214, 232, 247, 0.38));
  border: 1px solid rgba(201, 58, 99, 0.16);
}

.hc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.hc-badge {
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--sakura-deep);
  color: #fff;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.05em;
}

.hc-all {
  font-size: 13px;
  font-weight: 600;
  color: var(--sakura-deep);
}

.hc-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 12px;
}

.hc-card {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 16px;
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid var(--line);
}

.hc-card-copy h3 {
  margin: 0;
  font-size: 16px;
  color: var(--ink);
}

.hc-card-copy h3 a:hover {
  color: var(--sakura-deep);
}

.hc-card-copy p {
  margin: 5px 0 0;
  font-size: 13px;
  color: var(--muted);
  line-height: 1.55;
}

.hc-card-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.hc-btn {
  padding: 6px 13px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  font-size: 12.5px;
  font-weight: 600;
  transition: all 0.2s;
}

.hc-btn:hover {
  border-color: var(--sakura-deep);
  color: var(--sakura-deep);
}

.hc-btn--primary {
  background: var(--sakura-deep);
  border-color: var(--sakura-deep);
  color: #fff;
}

.hc-btn--primary:hover {
  opacity: 0.92;
  color: #fff;
}

.hero-noise {
  position: absolute;
  inset: 0;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='2' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='160' height='160' filter='url(%23n)'/%3E%3C/svg%3E");
  opacity: 0.022;
  mix-blend-mode: multiply;
  pointer-events: none;
}

.hero-grid {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 44fr) minmax(0, 56fr);
  gap: clamp(32px, 5vw, 76px);
  align-items: center;
}

.hero-copy {
  position: relative;
  z-index: 1;
  max-width: 34em;
}

.hero-eyebrow {
  color: var(--sakura-deep);
}

.hero-title {
  margin-top: 18px;
  font-family: var(--display);
  font-size: var(--fs-display);
  letter-spacing: 0.02em;
  line-height: 1.02;
}

.hero-title-ink {
  color: var(--ink);
}

.hero-title-sakura {
  color: var(--sakura);
}

.hero-lead {
  max-width: var(--measure-lead);
  margin-top: 22px;
  color: var(--muted);
  font-size: var(--fs-lead);
  line-height: var(--lh-lead);
}

.hero-search {
  margin-top: 28px;
  max-width: 560px;
}

.hero-now {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 18px;
  color: var(--muted);
  font-size: var(--fs-sm);
}

.hero-now strong {
  color: var(--ink);
  font-weight: 500;
}

.now-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--sakura);
  box-shadow: 0 0 0 4px rgba(232, 98, 140, 0.14);
}

.hero-stats {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 14px;
  color: var(--faint);
  font-size: var(--fs-xs);
}

.hero-stat-link {
  color: var(--muted);
  text-underline-offset: 4px;
}

.hero-stat-link:hover {
  color: var(--sakura-deep);
  text-decoration: underline;
}

.hero-stat-sep {
  opacity: 0.6;
}

/* 首屏主视觉：唯一允许 620ms 慢入场的地方 */
.hero-figure {
  position: relative;
  margin: 0;
  overflow: hidden;
  border-radius: var(--r-card);
  background: var(--sakura-mist);
  box-shadow: var(--shadow-soft);
}

.hero-img {
  width: 100%;
  aspect-ratio: 1440 / 810;
  object-fit: cover;
}

.hero-credit {
  position: absolute;
  right: 14px;
  bottom: 14px;
  padding: 6px 12px;
  border-radius: var(--r-pill);
  background: rgba(255, 255, 255, 0.9);
  color: var(--ink);
  font-size: 11px;
  letter-spacing: 0.03em;
  backdrop-filter: blur(4px);
}

/* 入场：只作用于首屏，且只做透明度 + 轻微位移 */
.hero-enter {
  animation: hero-rise 620ms var(--ease-out) both;
  animation-delay: var(--enter, 0ms);
}

@keyframes hero-rise {
  from {
    opacity: 0;
    transform: translate3d(0, 16px, 0) scale(0.995);
  }
  to {
    opacity: 1;
    transform: translate3d(0, 0, 0) scale(1);
  }
}

/* 花瓣：≤12，只飘在首屏内 */
.hero-petals {
  position: absolute;
  inset: 0;
  z-index: 0;
  overflow: hidden;
  pointer-events: none;
}

.petal {
  position: absolute;
  top: 0;
  border-radius: 60% 0 60% 0;
  background: linear-gradient(135deg, var(--sakura-pale), var(--sakura));
  opacity: 0;
  animation-name: hero-petal;
  animation-timing-function: linear;
  animation-iteration-count: infinite;
}

@keyframes hero-petal {
  0% {
    opacity: 0;
    transform: translate3d(0, -30px, 0) rotate(0deg);
  }
  8% {
    opacity: var(--petal-opacity, 0.4);
  }
  90% {
    opacity: var(--petal-opacity, 0.4);
  }
  100% {
    opacity: 0;
    transform: translate3d(var(--drift, 30px), var(--travel, 560px), 0) rotate(var(--spin, 320deg));
  }
}

/* ============================================================
   最新作品
   ============================================================ */
.feed-section {
  padding-top: clamp(40px, 5vw, 64px);
}

.topic-row {
  display: flex;
  align-items: center;
  gap: 8px;
  overflow-x: auto;
  max-width: 100%;
  padding: 2px 2px 6px;
  scrollbar-width: none;
}

.topic-row::-webkit-scrollbar {
  display: none;
}

.feed-state {
  padding-block: 8px;
}

.feed-foot {
  display: flex;
  justify-content: center;
  margin-top: clamp(28px, 3.4vw, 44px);
}

/* ============================================================
   四季
   ============================================================ */
.seasons-head {
  padding-block: clamp(24px, 3vw, 40px) clamp(8px, 1.6vw, 18px);
}

/* ============================================================
   光的一日
   ============================================================ */
.light-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--gap-sm);
  margin: clamp(24px, 3vw, 36px) 0 0;
  padding: 0;
  list-style: none;
}

.light-grid > li {
  display: flex;
  min-width: 0;
}

.light-grid > li > * {
  flex: 1;
}

.light-skeleton {
  min-height: 300px;
  border: 1px solid var(--line);
  border-radius: var(--r-card);
  background: linear-gradient(100deg, var(--sakura-wash) 20%, var(--sakura-mist) 42%, var(--sakura-wash) 62%);
  background-size: 220% 100%;
  animation: collections-shimmer 1.4s linear infinite;
}

/* ============================================================
   投稿 CTA
   ============================================================ */
.join-card {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 0.86fr);
  gap: clamp(24px, 4vw, 56px);
  align-items: center;
  padding: clamp(28px, 4.4vw, 56px);
  border-radius: var(--r-lg);
  background: var(--surface);
  box-shadow: var(--shadow-soft);
}

.join-title {
  margin-top: 14px;
  font-size: var(--fs-h2);
  letter-spacing: 0.03em;
  line-height: 1.16;
}

.join-lead {
  max-width: 26em;
  margin-top: 16px;
  color: var(--muted);
  font-size: var(--fs-sm);
  line-height: 1.85;
}

.join-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 24px;
}

.join-note {
  margin-top: 14px;
  color: var(--faint);
  font-size: var(--fs-xs);
}

.join-figure {
  position: relative;
  margin: 0;
  overflow: hidden;
  border-radius: var(--r-photo);
  background: var(--sakura-mist);
}

.join-img {
  width: 100%;
  aspect-ratio: 4 / 3;
  object-fit: cover;
}

.join-credit {
  position: absolute;
  left: 12px;
  bottom: 12px;
  max-width: calc(100% - 24px);
  overflow: hidden;
  padding: 6px 12px;
  border-radius: var(--r-pill);
  background: rgba(255, 255, 255, 0.92);
  color: var(--ink);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
  backdrop-filter: blur(4px);
}

/* ============================================================
   响应式
   ============================================================ */
@media (max-width: 1100px) {
  .hero-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 36px;
  }

  .hero-copy {
    max-width: none;
  }

  .hero-figure {
    order: 2;
  }

  .light-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .join-card {
    grid-template-columns: minmax(0, 1fr);
  }

  .join-figure {
    order: -1;
  }
}

@media (max-width: 720px) {
  .hero {
    padding-top: 22px;
  }

  .hero-title {
    font-size: clamp(52px, 16vw, 76px);
  }

  .hero-lead {
    margin-top: 16px;
    font-size: var(--fs-body);
    line-height: 1.8;
  }

  .hero-search {
    margin-top: 20px;
  }

  .hero-petals {
    opacity: 0.7;
  }

  .hero-credit {
    right: 10px;
    bottom: 10px;
    font-size: 10px;
  }

  .light-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }




  .join-card {
    padding: 22px 18px;
    border-radius: var(--r-card);
  }
}

/* 减弱动效：隐藏花瓣，取消首屏位移 */
@media (prefers-reduced-motion: reduce) {
  .hero-petals {
    display: none;
  }

  .hero-enter {
    animation: none;
  }
}

/* ============================================================
   主题专题
   ============================================================ */
.collections-section {
  overflow: hidden;
}

.collections-rail {
  display: flex;
  gap: var(--gap);
  margin: 0;
  padding: 4px 4px 12px;
  overflow-x: auto;
  list-style: none;
  scroll-snap-type: x proximity;
  scroll-padding-inline: 4px;
  scrollbar-width: none;
}

.collections-rail::-webkit-scrollbar {
  display: none;
}

.collections-rail::-webkit-scrollbar-thumb {
  border-radius: var(--r-pill);
  background: var(--sakura-pale);
}

.collections-rail-cell {
  flex: 0 0 clamp(280px, 27vw, 356px);
  min-width: 0;
  scroll-snap-align: start;
}

.collections-skeleton {
  height: 306px;
  border-radius: var(--r-card);
  background: linear-gradient(100deg, var(--sakura-wash) 20%, var(--sakura-mist) 42%, var(--sakura-wash) 62%);
  background-size: 220% 100%;
  animation: collections-shimmer 1.4s linear infinite;
}

@keyframes collections-shimmer {
  from {
    background-position: 120% 0;
  }
  to {
    background-position: -120% 0;
  }
}

@media (max-width: 720px) {
  .collections-rail-cell {
    flex-basis: 78vw;
  }

  .collections-skeleton {
    height: 264px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .collections-skeleton {
    animation: none;
  }
}
/* ============================================================
   樱色光谱
   ============================================================ */
.spectrum-section {
  overflow: hidden;
}

.spectrum-rail {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 14px;
  margin: 0;
  padding: 4px;
  list-style: none;
}

.spectrum-cell {
  min-width: 0;
}

.spectrum-chip {
  position: relative;
  display: flex;
  align-items: center;
  gap: 14px;
  height: 100%;
  min-height: 108px;
  padding: 16px 18px;
  border-radius: var(--r-card);
  background: color-mix(in srgb, var(--band) 13%, var(--surface));
  box-shadow: var(--shadow-soft);
  text-decoration: none;
  overflow: hidden;
  transition: box-shadow var(--dur-fast) var(--ease-out);
}

.spectrum-chip::before {
  content: '';
  position: absolute;
  inset: 0 auto 0 0;
  width: 5px;
  background: var(--band);
}

.spectrum-chip:hover {
  box-shadow: var(--shadow-lift);
}

.spectrum-chip:focus-visible {
  outline: 3px solid var(--sakura-deep);
  outline-offset: 3px;
}

.spectrum-swatch {
  flex: 0 0 auto;
  width: 46px;
  height: 46px;
  border-radius: 50%;
  background: var(--band);
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.32);
}

.spectrum-chip-body {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.spectrum-name {
  color: var(--ink);
  font-family: var(--display);
  font-size: 24px;
  font-weight: 400;
  line-height: 1.15;
  letter-spacing: 0.03em;
}

.spectrum-count {
  color: var(--muted);
  font-size: var(--fs-xs);
  letter-spacing: 0.02em;
}

.spectrum-arrow {
  margin-left: auto;
  color: var(--ink-soft);
  font-size: 15px;
  transition: transform var(--dur-fast) var(--ease-out);
}

.spectrum-chip:hover .spectrum-arrow {
  transform: translateX(3px);
}

.spectrum-chip--skeleton {
  background: linear-gradient(100deg, var(--sakura-wash) 20%, var(--sakura-mist) 42%, var(--sakura-wash) 62%);
  background-size: 220% 100%;
  animation: collections-shimmer 1.4s linear infinite;
}

.spectrum-chip--skeleton::before {
  display: none;
}

@media (max-width: 1080px) {
  .spectrum-rail {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .spectrum-rail {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }

  .spectrum-chip {
    min-height: 92px;
    padding: 12px;
    gap: 10px;
  }

  .spectrum-swatch {
    width: 36px;
    height: 36px;
  }

  .spectrum-name {
    font-size: 20px;
  }

  .spectrum-arrow {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .spectrum-chip--skeleton {
    animation: none;
  }

  .spectrum-chip,
  .spectrum-arrow {
    transition: none;
  }
}

</style>
