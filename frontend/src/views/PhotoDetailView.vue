<template>
  <div class="work-detail-page">
    <div class="work-detail-shell">
      <nav class="detail-topbar" aria-label="面包屑">
        <button type="button" class="detail-back" @click="goBack">
          <n-icon :component="ArrowBackOutline" :size="16" />
          <span>返回</span>
        </button>
        <div class="detail-crumb">
          <router-link class="crumb-link" to="/">首页</router-link>
          <span class="crumb-sep">/</span>
          <router-link class="crumb-link" to="/gallery">作品广场</router-link>
          <span class="crumb-sep">/</span>
          <span class="crumb-current">{{ detail?.title || '作品详情' }}</span>
        </div>
      </nav>

      <div v-if="detail && detail.status === 'pending'" class="work-status-banner" role="status">
        <n-icon :component="HourglassOutline" :size="18" />
        <div class="work-status-copy">
          <b>待审核</b>
          <span>作品已提交，审核通过后会公开展示；审核期间只有你自己能看到这张作品。</span>
        </div>
      </div>

      <div
        v-if="detail && detail.status === 'pending' && appeal && appeal.status === 'accepted'"
        class="work-status-banner work-status-banner--appeal"
        role="status"
      >
        <n-icon :component="CheckmarkCircleOutline" :size="18" />
        <div class="work-status-copy">
          <b>申诉已受理</b>
          <span>复核通过，作品已重新进入审核流程{{ appeal.handledAt ? `（${formatAppealTime(appeal.handledAt)} 受理）` : '' }}。</span>
        </div>
      </div>

      <div
        v-if="detail && detail.status === 'rejected'"
        class="work-status-banner work-status-banner--rejected"
        role="status"
      >
        <n-icon :component="AlertCircleOutline" :size="18" />
        <div class="work-status-copy">
          <b>未通过审核</b>
          <template v-if="appealLoading">
            <span>正在读取复核申请状态…</span>
          </template>
          <template v-else-if="!appeal">
            <span>这张作品暂不公开展示。如果你认为审核有误，可以补充说明申请一次人工复核，复核结果会通知你。</span>
          </template>
          <template v-else-if="appeal.status === 'pending'">
            <span>复核申请已提交，等待受理（提交于 {{ formatAppealTime(appeal.createdAt) }}）。结果会通过站内通知告知你。</span>
          </template>
          <template v-else-if="appeal.status === 'rejected'">
            <span>复核结论：{{ appeal.note || '维持原审核结果' }}（{{ formatAppealTime(appeal.handledAt) }}）。</span>
          </template>
        </div>
        <div class="work-status-actions">
          <n-button
            v-if="!appealLoading && (!appeal || appeal.status === 'pending')"
            size="small"
            type="primary"
            :disabled="appeal?.status === 'pending'"
            @click="openAppeal"
          >
            <template #icon><n-icon :component="CreateOutline" /></template>
            {{ appeal?.status === 'pending' ? '已提交，等待受理' : '申请复核' }}
          </n-button>
        </div>
      </div>

      <DetailSkeleton v-if="loading" />

      <DetailErrorState
        v-else-if="error"
        :title="error.title"
        :message="error.message"
        :tone="error.tone"
        :retrying="retrying"
        @retry="retryLoad"
      />

      <template v-else-if="detail">
        <div class="detail-grid">
          <div class="detail-media">
            <DetailImageStage
              :detail="detail"
              :kind-label="kindLabel"
              @expand="lightboxOpen = true"
              @dblclick="lightboxOpen = true"
            />
            <div class="detail-media-foot">
              <span class="media-note">
                <template v-if="detail.isRedacted">
                  人像作品已脱敏：原图仅作者与管理员可查看，当前为强模糊 + 像素化的脱敏图。
                </template>
                <template v-else>
                  原图仅做尺寸压缩、不裁切构图。</template>
                单击图片查看大图，双击可直接放大；大图内 Esc 关闭、← → 切换作品、+/− 缩放。
              </span>
              <span class="media-note media-note--touch">双击图片查看大图 · 大图内左右滑切换作品</span>
              <span v-if="detail.season" class="media-season">{{ detail.season }}作品</span>
            </div>

            <nav v-if="neighbors" class="viewing-nav" aria-label="观展导航">
              <button
                type="button"
                class="viewing-btn"
                :disabled="!neighbors.prev"
                aria-label="上一张作品"
                @click="navigateWork(neighbors.prev)"
              >
                <n-icon :component="ChevronBackOutline" :size="18" />
                <span class="viewing-btn-text">上一张</span>
              </button>
              <div class="viewing-meta">
                <span class="viewing-count">{{ viewingCounter }}</span>
                <span class="viewing-context" :title="viewingContextLabel">{{ viewingContextLabel }}</span>
              </div>
              <button
                type="button"
                class="viewing-btn"
                :disabled="!neighbors.next"
                aria-label="下一张作品"
                @click="navigateWork(neighbors.next)"
              >
                <span class="viewing-btn-text">下一张</span>
                <n-icon :component="ChevronForwardOutline" :size="18" />
              </button>
            </nav>
          </div>

          <DetailInfoPanel
            class="detail-side"
            :detail="detail"
            :favorited="favorited"
            :favorite-count="favoriteCount"
            :favorite-pending="favoritePending"
            :liked="liked"
            :likes-count="likesCount ?? undefined"
            :like-pending="likePending"
            :is-author="isAuthor"
            @toggle-favorite="toggleFavorite"
            @toggle-like="toggleLike"
            @open-frame-studio="frameStudioOpen = true"
            @open-add-to-collection="openCollectModal"
          />
        </div>

        <PhotoCoachCard
          v-if="!detail.isRedacted && (detail.status === 'approved' || isAuthor)"
          :work-id="detail.id"
          :is-author="isAuthor"
        />

        <WorkLineageCard
          v-if="!detail.isRedacted && detail.status === 'approved'"
          :work-id="detail.id"
          @open-remix="remixOpen = true"
        />

        <WorkComments v-if="detail.status === 'approved'" :work-id="detail.id" />

        <div class="detail-related">
          <RelatedWorks
            :works="related"
            :loading="relatedLoading"
            :season="detail.season"
            :category="detail.category"
          />
        </div>

        <FrameStudioModal v-model:show="frameStudioOpen" :detail="detail" />
        <RemixModal v-model:show="remixOpen" :detail="detail" />

        <n-modal
          v-model:show="collectOpen"
          preset="card"
          title="加入我的作品集"
          :bordered="false"
          style="width: min(92vw, 440px)"
        >
          <div v-if="collectLoading" style="padding: 16px 0; text-align: center; color: var(--muted)">
            正在读取你的作品集…
          </div>
          <div v-else-if="!myCollections.length" style="padding: 12px 0; color: var(--muted); font-size: 13px">
            <p style="margin: 0 0 12px">你还没有自建作品集，先去创建一个吧（仅支持收录你自己的已发布作品）。</p>
            <RouterLink to="/my-collections">
              <n-button type="primary" size="small">前往我的策展</n-button>
            </RouterLink>
          </div>
          <div v-else class="collect-list">
            <button
              v-for="col in myCollections"
              :key="col.id"
              type="button"
              class="collect-item"
              :disabled="collectBusyId === col.id"
              @click="addToCollection(col.id, col.title)"
            >
              <span class="collect-item-title">{{ col.title }}</span>
              <span class="collect-item-meta">{{ col.photoCount }} 件 · {{ collectBusyId === col.id ? '添加中…' : '加入' }}</span>
            </button>
          </div>
        </n-modal>

        <DetailLightbox
          :show="lightboxOpen"
          :detail="detail"
          :neighbors="neighbors"
          :current-id="detail.id"
          @close="lightboxOpen = false"
          @navigate="navigateWork($event, { fromLightbox: true })"
        />
      </template>

      <n-modal
        v-model:show="appealOpen"
        preset="card"
        class="appeal-modal"
        :bordered="false"
        :mask-closable="!appealSubmitting"
        :closable="!appealSubmitting"
        style="width: min(92vw, 520px)"
      >
        <template #header>
          <div class="appeal-modal-head">
            <span class="appeal-modal-seal" aria-hidden="true">!</span>
            <div>
              <b>申请复核</b>
              <span>对被驳回的作品补充说明，平台会人工复核一次</span>
            </div>
          </div>
        </template>
        <div class="appeal-form">
          <p class="appeal-hint">
            复核只针对「是否存在误判或可补充的合规信息」，请尽量说明拍摄/创作背景、授权情况或你认为审核有误的原因。
          </p>
          <label class="appeal-label" for="appeal-reason">复核理由（10–2000 字）</label>
          <n-input
            id="appeal-reason"
            v-model:value="appealReason"
            type="textarea"
            :autosize="{ minRows: 5, maxRows: 10 }"
            maxlength="2000"
            show-count
            placeholder="例如：这是我本人拍摄的校园活动，已取得被摄同学同意；或画面中的人物为公共场所远景，不可识别……"
            :disabled="appealSubmitting"
          />
          <p v-if="appealReason.length && appealReasonLength < 10" class="appeal-inline-error">
            还需要 {{ 10 - appealReasonLength }} 个字才能提交。
          </p>
          <n-alert v-if="appealError" type="error" class="appeal-alert" role="alert">
            {{ appealError }}
          </n-alert>
          <p class="appeal-legal">
            提交即表示你确认所述内容真实；恶意或虚假申诉可能影响账号信用。详见
            <router-link to="/terms">服务条款</router-link>。
          </p>
          <div class="appeal-actions">
            <n-button secondary :disabled="appealSubmitting" @click="appealOpen = false">取消</n-button>
            <n-button type="primary" :loading="appealSubmitting" :disabled="!appealCanSubmit" @click="submitAppeal">
              提交复核申请
            </n-button>
          </div>
        </div>
      </n-modal>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NIcon, useMessage } from 'naive-ui'
import {
  AlertCircleOutline,
  ArrowBackOutline,
  CheckmarkCircleOutline,
  ChevronBackOutline,
  ChevronForwardOutline,
  CreateOutline,
  HourglassOutline,
} from '@vicons/ionicons5'
import { useAuthStore } from '../stores/auth'
import { incrementView } from '../api/stats'
import DetailImageStage from '../components/detail/DetailImageStage.vue'
import DetailInfoPanel from '../components/detail/DetailInfoPanel.vue'
import DetailLightbox from '../components/detail/DetailLightbox.vue'
import DetailSkeleton from '../components/detail/DetailSkeleton.vue'
import DetailErrorState from '../components/detail/DetailErrorState.vue'
import RelatedWorks from '../components/detail/RelatedWorks.vue'
import WorkComments from '../components/detail/WorkComments.vue'
import PhotoCoachCard from '../components/detail/PhotoCoachCard.vue'
import WorkLineageCard from '../components/detail/WorkLineageCard.vue'
import RemixModal from '../components/detail/RemixModal.vue'
import FrameStudioModal from '../components/detail/FrameStudioModal.vue'
import { getPhotoLikeState, likePhoto, unlikePhoto, addPhotoToCollection } from '../api/community'
import { fetchMyCollections, type MyCollection } from '../api/collections'
import {
  fetchRelatedWorks,
  fetchWorkDetail,
  getFavoriteState,
  toggleFavoriteState,
  type RelatedWork,
  type WorkDetail,
} from '../components/detail/workDetail'
import { fetchPhotoNeighbors, type PhotoNeighbors } from '../api/public'
import {
  fetchPhotoAppeal,
  submitPhotoAppeal,
  type PhotoAppeal,
} from '../api/appeals'
import '../styles/detail.css'

interface LoadError {
  title: string
  message: string
  tone: 'not-found' | 'network' | 'error'
}

const route = useRoute()
const router = useRouter()
const message = useMessage()
const auth = useAuthStore()

const workId = computed(() => String(route.params.id || ''))

const detail = ref<WorkDetail | null>(null)
const loading = ref(true)
const retrying = ref(false)
const error = ref<LoadError | null>(null)

const related = ref<RelatedWork[]>([])
const relatedLoading = ref(false)

const favorited = ref(false)
const favoriteCount = ref<number | null>(null)
const favoritePending = ref(false)

const liked = ref(false)
const likesCount = ref<number | null>(null)
const likePending = ref(false)
const frameStudioOpen = ref(false)
const remixOpen = ref(false)

const collectOpen = ref(false)
const collectLoading = ref(false)
const collectBusyId = ref<string | null>(null)
const myCollections = ref<MyCollection[]>([])

const lightboxOpen = ref(false)

/** 审核复核（申诉）：仅作者或被驳回作品的作者可见，失败静默降级 */
const appeal = ref<PhotoAppeal | null>(null)
const appealLoading = ref(false)
const appealOpen = ref(false)
const appealReason = ref('')
const appealSubmitting = ref(false)
const appealError = ref('')

const appealReasonLength = computed(() => appealReason.value.trim().length)
const appealCanSubmit = computed(
  () => appealReasonLength.value >= 10 && appealReasonLength.value <= 2000 && !appealSubmitting.value,
)

/** 序列上下文（上一张/下一张、灯箱胶片条）；失败时为 null，静默降级 */
const neighbors = ref<PhotoNeighbors | null>(null)
let neighborsSeq = 0

const LIGHTBOX_REOPEN_KEY = 'sakura:lightbox-reopen'

const viewingCounter = computed(() => {
  const c = neighbors.value?.context
  if (!c) return ''
  return `${c.position} / ${c.total}`
})

const viewingContextLabel = computed(() => {
  const c = neighbors.value?.context
  if (!c) return ''
  return c.kind === 'collection' ? c.title : '最新发布'
})

/** 来自专题时（?from=collection:<slug>），翻页沿用同一序列 */
const fromContext = computed(() => {
  const raw = route.query.from
  if (typeof raw !== 'string') return null
  return /^collection:[A-Za-z0-9_-]{1,80}$/.test(raw) ? raw : null
})

/** 当前用户是否作者：人像作品的原图/隐私视角提示用（服务端仍做最终鉴权） */
const isAuthor = computed(() => {
  if (!detail.value?.uploaderId || !auth.user) return false
  return auth.user.id === detail.value.uploaderId
})

const kindLabel = computed(() => {
  const kind = detail.value?.kind.toLowerCase() || 'photo'
  if (kind === 'aigc') return 'AI 生成作品'
  if (kind === 'template') return '模板素材'
  return '摄影作品'
})

function describeError(err: unknown): LoadError {
  const status = (err as { response?: { status?: number } })?.response?.status
  if (status === 404 || status === 403) {
    return {
      title: '作品不存在或尚未公开',
      message: '它可能已被作者删除，或仍处于审核流程中。可以回到作品广场看看其他作品。',
      tone: 'not-found',
    }
  }
  if (!status) {
    return {
      title: '网络连接失败',
      message: '暂时无法连接到作品服务，请检查网络后重新加载。',
      tone: 'network',
    }
  }
  return {
    title: '作品加载失败',
    message: `服务暂时没有正常响应（${status}），请稍后重试。`,
    tone: 'error',
  }
}

async function loadRelated(data: WorkDetail) {
  relatedLoading.value = true
  try {
    related.value = await fetchRelatedWorks(data, 8)
  } catch {
    related.value = []
  } finally {
    relatedLoading.value = false
  }
}

async function loadFavorite() {
  if (!auth.isAuthenticated) {
    favorited.value = false
    favoriteCount.value = null
    return
  }
  try {
    const state = await getFavoriteState(workId.value)
    favorited.value = state.favorited
    if (state.favoriteCount !== null) favoriteCount.value = state.favoriteCount
  } catch {
    // 收藏状态属于增强信息，读取失败不打断正文阅读
  }
}

async function loadLike(id: string) {
  try {
    const res = await getPhotoLikeState(id)
    if (workId.value !== id) return
    liked.value = res.liked
    likesCount.value = res.likes_count
  } catch {
    // 静默降级
  }
}

async function toggleLike() {
  if (!auth.isAuthenticated) {
    message.info('登录后即可点赞作品')
    void router.push({ path: '/login', query: { redirect: route.fullPath } })
    return
  }
  if (likePending.value) return
  likePending.value = true
  try {
    const res = liked.value ? await unlikePhoto(workId.value) : await likePhoto(workId.value)
    liked.value = res.liked
    likesCount.value = res.likes_count
  } catch {
    message.error('点赞失败，请稍后重试')
  } finally {
    likePending.value = false
  }
}

async function openCollectModal() {
  if (!auth.isAuthenticated) {
    message.info('登录后可将作品加入你的作品集')
    void router.push({ path: '/login', query: { redirect: route.fullPath } })
    return
  }
  collectOpen.value = true
  collectLoading.value = true
  try {
    const res = await fetchMyCollections()
    myCollections.value = res.items
  } catch {
    myCollections.value = []
  } finally {
    collectLoading.value = false
  }
}

async function addToCollection(collectionId: string, title: string) {
  if (!detail.value) return
  collectBusyId.value = collectionId
  try {
    const res = await addPhotoToCollection(collectionId, detail.value.id)
    message.success(res.added ? `已收录进「${title}」` : `该作品已在「${title}」中`)
    collectOpen.value = false
  } catch (err: unknown) {
    const detailMsg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    message.error(detailMsg || '加入作品集失败（仅支持收录本人已发布作品）')
  } finally {
    collectBusyId.value = null
  }
}

async function load(preserveViewer = false) {
  const id = workId.value
  if (!id) {
    loading.value = false
    error.value = { title: '作品不存在', message: '缺少作品编号，无法加载内容。', tone: 'not-found' }
    return
  }
  // 观展翻页（上一张 / 下一张）：保留当前帧与邻居序列，等新详情到达后原地替换，
  // 不经历「详情清空 → 骨架 → 重新出现」的闪烁；灯箱打开时也就不会「关→开」。
  const keepViewer = preserveViewer && detail.value !== null
  if (!keepViewer) {
    loading.value = true
    detail.value = null
    related.value = []
    lightboxOpen.value = false
    neighbors.value = null
  }
  error.value = null
  const reopenLightbox = readReopenFlag() === id
  clearReopenFlag()
  try {
    // 只需 id 的增强请求（收藏/邻居）与详情并行，省一个串行 RTT；
    // 申诉状态依赖 detail.status，相关推荐依赖季节/分类，等详情到达后再发。
    void loadFavorite()
    void loadLike(id)
    void loadNeighbors(id)
    const data = await fetchWorkDetail(id)
    if (workId.value !== id) return
    detail.value = data
    void loadAppeal(id)
    document.title = `${data.title} · 视觉百花 Sakura Gallery`
    void incrementView(id).catch(() => {
      // 浏览量统计失败不影响阅读
    })
    void loadRelated(data)
    // 灯箱内 ←/→ 翻作品：路由重挂载后自动重开灯箱，保持连续观展
    if (reopenLightbox) lightboxOpen.value = true
  } catch (err) {
    if (workId.value !== id) return
    error.value = describeError(err)
    // 灯箱内翻页失败：收起灯箱，把错误状态让给页面，避免旧图被误认为新作品
    if (keepViewer) {
      lightboxOpen.value = false
      detail.value = null
      neighbors.value = null
    }
  } finally {
    if (workId.value === id) loading.value = false
  }
}

async function retryLoad() {
  retrying.value = true
  await load()
  retrying.value = false
}

async function toggleFavorite() {
  if (!auth.isAuthenticated) {
    message.info('登录后即可收藏作品')
    void router.push({ path: '/login', query: { redirect: route.fullPath } })
    return
  }
  if (favoritePending.value) return
  favoritePending.value = true
  try {
    const state = await toggleFavoriteState(workId.value)
    favorited.value = state.favorited
    if (state.favoriteCount !== null) favoriteCount.value = state.favoriteCount
    message.success(state.favorited ? '已收藏，可在个人主页查看' : '已取消收藏')
  } catch {
    message.error('收藏失败，请稍后重试')
  } finally {
    favoritePending.value = false
  }
}

function goBack() {
  if (window.history.length > 1) router.back()
  else void router.push('/gallery')
}

function readReopenFlag(): string {
  try {
    return sessionStorage.getItem(LIGHTBOX_REOPEN_KEY) || ''
  } catch {
    return ''
  }
}

function clearReopenFlag() {
  try {
    sessionStorage.removeItem(LIGHTBOX_REOPEN_KEY)
  } catch {
    // 隐私模式等场景忽略
  }
}

async function loadNeighbors(id: string) {
  const seq = ++neighborsSeq
  const data = await fetchPhotoNeighbors(id, {
    context: fromContext.value,
    before: 5,
    after: 5,
  })
  if (seq !== neighborsSeq || workId.value !== id) return
  neighbors.value = data
}

function navigateWork(target: string | null | undefined, opts: { fromLightbox?: boolean } = {}) {
  if (!target) return
  if (opts.fromLightbox) {
    try {
      sessionStorage.setItem(LIGHTBOX_REOPEN_KEY, target)
    } catch {
      // 忽略存储失败：退化为普通翻页
    }
  }
  const query: Record<string, string> = {}
  if (fromContext.value) query.from = fromContext.value
  void router.push({ path: `/photo/${target}`, query })
}

function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null
  if (!el) return false
  const tag = el.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  return el.isContentEditable === true
}

/** 灯箱关闭时的全局键盘翻页（← / →）；输入框或弹窗聚焦时不触发 */
function onGlobalKeydown(event: KeyboardEvent) {
  if (lightboxOpen.value || event.defaultPrevented) return
  if (event.metaKey || event.ctrlKey || event.altKey) return
  const el = event.target as HTMLElement | null
  if (isTypingTarget(el) || el?.closest('.n-modal, .n-drawer, [role="dialog"]')) return
  if (event.key === 'ArrowLeft') {
    const prev = neighbors.value?.prev
    if (!prev) return
    event.preventDefault()
    navigateWork(prev)
  } else if (event.key === 'ArrowRight') {
    const next = neighbors.value?.next
    if (!next) return
    event.preventDefault()
    navigateWork(next)
  }
}

function formatAppealTime(value: string | null): string {
  if (!value) return '刚刚'
  const normalized = /[zZ]|[+-]\d{2}:?\d{2}$/.test(value) ? value : `${value}Z`
  const date = new Date(normalized)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

let appealSeq = 0
async function loadAppeal(id: string) {
  const status = detail.value?.status
  if (!auth.isAuthenticated || (status !== 'rejected' && status !== 'pending')) {
    appeal.value = null
    return
  }
  const seq = ++appealSeq
  appealLoading.value = true
  try {
    const data = await fetchPhotoAppeal(id)
    if (seq !== appealSeq || workId.value !== id) return
    appeal.value = data
  } finally {
    if (seq === appealSeq) appealLoading.value = false
  }
}

function openAppeal() {
  if (appeal.value?.status === 'pending') return
  if (appeal.value?.status === 'rejected') return
  appealError.value = ''
  appealReason.value = ''
  appealOpen.value = true
}

function extractAppealDetail(err: unknown): string {
  const response = (err as { response?: { status?: number; data?: unknown } })?.response
  const data = response?.data
  if (typeof data === 'string') return data
  if (data && typeof data === 'object') {
    const record = data as Record<string, unknown>
    if (typeof record.detail === 'string') return record.detail
    if (Array.isArray(record.detail)) {
      const first = record.detail[0] as { msg?: unknown } | undefined
      if (first && typeof first.msg === 'string') return first.msg
    }
    if (typeof record.message === 'string') return record.message
  }
  return ''
}

function describeAppealError(err: unknown): string {
  const detailText = extractAppealDetail(err)
  if (detailText) return detailText
  const status = (err as { response?: { status?: number } })?.response?.status
  if (status === 401) return '登录已过期，请重新登录后再试'
  if (status === 403) return '只有作品作者本人可以申请复核'
  if (status === 404) return '作品不存在或已被删除'
  if (status === 409) return '这张作品已有正在处理的复核申请，请等待受理'
  if (status === 429) return '提交过于频繁，请稍后再试'
  if (status === 400) return '复核理由需要 10–2000 字，请调整后再提交'
  if (status && status >= 500) return '服务暂时不可用，请稍后重试'
  return '网络连接失败，请检查网络后重试'
}

async function submitAppeal() {
  if (!appealCanSubmit.value) return
  const id = workId.value
  appealSubmitting.value = true
  appealError.value = ''
  try {
    await submitPhotoAppeal(id, appealReason.value)
    message.success('复核申请已提交，受理结果会通知你')
    appealOpen.value = false
    const data = await fetchPhotoAppeal(id)
    if (workId.value === id) appeal.value = data
  } catch (err) {
    appealError.value = describeAppealError(err)
    const status = (err as { response?: { status?: number } })?.response?.status
    if (status === 409) {
      void loadAppeal(id)
    }
  } finally {
    appealSubmitting.value = false
  }
}

watch(workId, () => {
  // 保留灯箱（若打开）：实现观展模式的原地翻页，避免重挂载闪烁
  void load(true)
})

onMounted(() => {
  void load()
  document.addEventListener('keydown', onGlobalKeydown)
})

onBeforeUnmount(() => {
  document.title = '视觉百花 Sakura Gallery'
  document.removeEventListener('keydown', onGlobalKeydown)
})
</script>

<style scoped>
/* 作者查看自己的待审稿件时的状态提示（AI 创作台发布后跳转到此页） */
.work-status-banner {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  margin: 4px 0 16px;
  padding: 14px 18px;
  border-radius: var(--r-card, 16px);
  border: 1px solid color-mix(in srgb, var(--sakura-deep, #c93a63) 22%, var(--line, #f3dde5));
  background: var(--sakura-wash, #fff0f5);
  color: var(--ink, #4a2b35);
}

.work-status-banner :deep(.n-icon) {
  margin-top: 1px;
  color: var(--sakura-deep, #c93a63);
  flex-shrink: 0;
}

.work-status-copy {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 10px;
  font-size: 13px;
  line-height: 1.7;
}

.work-status-copy b {
  font-size: 14px;
  color: var(--sakura-deep, #c93a63);
}

.work-status-copy span {
  color: var(--muted, #63474f);
}

@media (max-width: 640px) {
  .work-status-banner {
    margin-top: 0;
    padding: 12px 14px;
  }
}

/* ---------------- 观展导航（上一张 / 下一张） ---------------- */
.viewing-nav {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 14px 0 0;
  padding: 8px 10px;
  border: 1px solid var(--line, #f3dde5);
  border-radius: 999px;
  background: var(--surface, #fff);
  box-shadow: var(--shadow-soft, 0 6px 24px rgba(201, 58, 99, 0.1));
}

.viewing-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 40px;
  padding: 0 14px;
  border: 1px solid transparent;
  border-radius: 999px;
  background: var(--sakura-wash, #fff0f5);
  color: var(--sakura-deep, #c93a63);
  font-family: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: background 160ms ease, border-color 160ms ease, opacity 160ms ease;
}

.viewing-btn:hover:not(:disabled) {
  background: var(--sakura-pale, #ffe9f0);
  border-color: color-mix(in srgb, var(--sakura-deep, #c93a63) 28%, transparent);
}

.viewing-btn:disabled {
  cursor: default;
  opacity: 0.38;
}

.viewing-btn:focus-visible {
  outline: 3px solid var(--focus-ring, color-mix(in srgb, var(--sakura, #e8628c) 60%, transparent));
  outline-offset: 2px;
}

.viewing-meta {
  min-width: 0;
  display: flex;
  align-items: baseline;
  justify-content: center;
  gap: 8px;
  flex: 1;
}

.viewing-count {
  font-family: var(--font, 'Noto Sans SC', sans-serif);
  font-size: 13px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.02em;
  color: var(--ink, #4a2b35);
}

.viewing-context {
  min-width: 0;
  max-width: 16em;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: var(--muted, #63474f);
}

@media (max-width: 640px) {
  .viewing-nav {
    gap: 8px;
    margin-top: 10px;
    padding: 6px 8px;
  }

  .viewing-btn {
    min-width: 44px;
    min-height: 44px;
    padding: 0;
    justify-content: center;
  }

  .viewing-btn-text {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
    white-space: nowrap;
  }

  .viewing-context {
    max-width: 9em;
  }
}

/* 详情页翻页转场收敛到 ≤180ms；reduced-motion 下直接关闭 */
:global(.page-enter-active),
:global(.page-leave-active) {
  transition-duration: 180ms;
}

@media (prefers-reduced-motion: reduce) {
  :global(.page-enter-active),
  :global(.page-leave-active) {
    transition-duration: 0.01ms;
  }
}

/* ---------------- 审核复核（申诉） ---------------- */
.work-status-banner--rejected {
  border-color: color-mix(in srgb, var(--autumn, #b5703c) 34%, var(--line, #f3dde5));
  background: var(--autumn-pale, #ffdfd6);
  flex-wrap: wrap;
}

.work-status-banner--rejected .work-status-copy b {
  color: var(--autumn, #b5703c);
}

.work-status-banner--rejected :deep(.n-icon) {
  color: var(--autumn, #b5703c);
}

.work-status-banner--appeal {
  border-color: color-mix(in srgb, var(--summer, #3b9c80) 30%, var(--line, #f3dde5));
  background: var(--summer-pale, #d4f0e4);
}

.work-status-banner--appeal .work-status-copy b {
  color: var(--summer, #3b9c80);
}

.work-status-banner--appeal :deep(.n-icon) {
  color: var(--summer, #3b9c80);
}

.work-status-copy {
  flex: 1;
  min-width: 0;
}

.work-status-actions {
  margin-left: auto;
  display: flex;
  align-items: center;
}

.appeal-modal-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.appeal-modal-seal {
  flex-shrink: 0;
  width: 30px;
  height: 30px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--sakura-pale, #ffe9f0);
  color: var(--sakura-deep, #c93a63);
  font-weight: 700;
}

.appeal-modal-head b {
  display: block;
  font-size: 16px;
  color: var(--ink, #4a2b35);
}

.appeal-modal-head span {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: var(--muted, #63474f);
}

.appeal-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.appeal-hint {
  margin: 0 0 2px;
  padding: 10px 12px;
  border-radius: var(--r-sm, 10px);
  background: var(--sakura-wash, #fff0f5);
  font-size: 12px;
  line-height: 1.7;
  color: var(--muted, #63474f);
}

.appeal-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink, #4a2b35);
}

.appeal-inline-error {
  margin: 0;
  font-size: 12px;
  color: var(--autumn, #b5703c);
}

.appeal-alert {
  margin: 0;
}

.appeal-legal {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--faint, #a88a94);
}

.appeal-legal a {
  color: var(--sakura-deep, #c93a63);
}

.appeal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 4px;
}

@media (max-width: 560px) {
  .work-status-actions {
    margin-left: 0;
    width: 100%;
  }

  .work-status-actions :deep(.n-button) {
    width: 100%;
    min-height: 44px;
  }

  .appeal-actions {
    flex-direction: column-reverse;
  }

  .appeal-actions :deep(.n-button) {
    width: 100%;
  }
}

.collect-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.collect-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border-radius: 12px;
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
  color: var(--ink, #4a2b35);
  cursor: pointer;
  text-align: left;
  transition: border-color 0.16s ease, background 0.16s ease;
}

.collect-item:hover:not(:disabled) {
  border-color: var(--sakura, #f2799b);
  background: var(--sakura-mist, #fff6f9);
}

.collect-item-title {
  font-weight: 600;
  font-size: 14px;
}

.collect-item-meta {
  font-size: 12px;
  color: var(--muted, #8e6c77);
}

</style>
