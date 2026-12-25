<template>
  <div class="review-page">
    <header class="review-page-head">
      <div class="review-page-title-wrap">
        <p class="review-eyebrow">管理后台 · AI 审核</p>
        <h1 class="review-page-title">AI 审核队列</h1>
        <p class="review-page-desc">
          Agent 用规则前置、VLM 快筛与复核推理解释风险、过滤低风险样本；<strong>发布与否由人终判</strong>。
        </p>
      </div>
      <div class="review-page-actions">
        <label class="auto-refresh">
          <n-switch v-model:value="autoRefresh" size="small" />
          <span>自动刷新 20s</span>
        </label>
        <n-button
          v-if="statusFilter === 'failed'"
          type="warning"
          secondary
          :loading="rerunCollecting"
          :disabled="!total || rerunDialog.running"
          @click="openFailedFilterRerun"
        >
          重跑当前失败（{{ formatInteger(total) }}）
        </n-button>
        <n-button secondary :loading="queueLoading || statsLoading" @click="refreshAll">
          <template #icon>
            <n-icon><ReloadOutline /></n-icon>
          </template>
          刷新
        </n-button>
      </div>
    </header>

    <div v-if="stats && !statsError" class="backlog" aria-label="当前待审积压">
      <strong>待审作品 {{ stats.pendingTotal ?? '—' }}</strong>
      <span>待人工复核 {{ stats.pendingActionable }}</span>
      <span>最新审核失败可重跑 {{ stats.pendingLatestFailed ?? '—' }}</span>
      <span>排队或运行中 {{ stats.pendingLatestRunning ?? '—' }}</span>
      <span>无审核记录 {{ stats.pendingNoReview ?? '—' }}</span>
      <span>安全 L0 {{ stats.l0SafeCount ?? '—' }}</span>
      <small>{{ stats.pendingTotal == null ? '旧版统计仅提供待人工数' : '每张作品只计最新一次审核' }}</small>
    </div>
    <StatsBar
      :stats="stats"
      :loading="statsLoading"
      :error="statsError"
      :days="statsDays"
      @refresh="loadStats()"
      @update:days="onStatsDaysChange"
    />

    <div class="review-workspace">
      <section class="queue-panel" aria-label="待审队列">
        <header class="queue-panel-head">
          <div>
            <h2 class="queue-panel-title">待审队列</h2>
            <p class="queue-panel-sub">
              共 {{ formatInteger(total) }} 条 · 滚动加载（每批 {{ PAGE_SIZE }} 条）· 每张照片只显示最新一次 Agent 结论
              <span v-if="lastRefreshedAt"> · 更新于 {{ lastRefreshedAt }}</span>
            </p>
          </div>
          <n-tag v-if="pendingHumanCount" size="small" type="warning" :bordered="false" round>
            待人工 {{ pendingHumanCount }}
          </n-tag>
        </header>

        <div class="queue-filters">
          <n-select
            v-model:value="statusFilter"
            size="small"
            :options="statusOptions"
            class="filter-select"
            :consistent-menu-width="false"
          />
          <n-select
            v-model:value="tierFilter"
            size="small"
            :options="tierOptions"
            class="filter-select"
            :consistent-menu-width="false"
          />
          <n-select
            v-model:value="privacyFilter"
            size="small"
            :options="privacyOptions"
            class="filter-select"
            :consistent-menu-width="false"
          />
          <label class="pending-toggle">
            <n-switch v-model:value="pendingOnly" size="small" />
            <span>只看待人工</span>
          </label>
        </div>

        <n-alert v-if="queueError" type="error" :bordered="false" class="queue-alert">
          {{ queueError }}
          <template #action>
            <n-button size="tiny" quaternary @click="refreshQueue()">重试</n-button>
          </template>
        </n-alert>

        <n-alert v-if="safeReport" class="queue-alert" :type="safeReport.error ? 'warning' : 'info'"
          closable @close="safeReport = null">
          已放行 {{ safeReport.approved }} 张，跳过 {{ safeReport.skipped }} 张。{{ safeReport.error }}
          <details v-if="safeReport.details.length">
            <summary>查看处理明细</summary>
            <ul class="batch-failures__list">
              <li v-for="(line, i) in safeReport.details" :key="i">{{ line }}</li>
            </ul>
          </details>
        </n-alert>

        <div class="queue-bulk" aria-label="批量操作">
          <label class="queue-select-all">
            <input
              type="checkbox"
              class="queue-check"
              :checked="allPageSelected"
              :aria-label="allPageSelected ? '取消全选当前列表' : '全选当前列表'"
              @change="toggleSelectAllPage"
            />
            <span class="queue-check-box" aria-hidden="true" />
            <span>全选本页</span>
          </label>
          <span class="queue-bulk-count">
            {{ selectedCount ? `已选 ${selectedCount} 张` : '勾选后可批量操作' }}
          </span>
          <div class="queue-bulk-actions">
            <n-button
              size="tiny"
              type="warning"
              secondary
              :disabled="!selectedFailedCount || rerunDialog.running"
              @click="openSelectedRerun"
            >
              重跑已选失败{{ selectedFailedCount ? `（${selectedFailedCount}）` : '' }}
            </n-button>
            <n-button size="tiny" type="success" :disabled="!safeCount || queueLoading"
              :loading="safeRunning" @click="confirmSafeApproval">
              安全批量放行 L0（{{ safeCount }}）
            </n-button>
            <n-button size="tiny" type="success" secondary :disabled="!selectedCount" @click="openBatch('approve', selectedIds)">
              批量通过
            </n-button>
            <n-button size="tiny" type="warning" secondary :disabled="!selectedCount" @click="openBatch('hold', selectedIds)">
              批量挂起
            </n-button>
            <n-button size="tiny" type="error" secondary :disabled="!selectedCount" @click="openBatch('reject', selectedIds)">
              批量驳回
            </n-button>
            <n-button v-if="selectedCount" size="tiny" quaternary @click="clearSelection">清空</n-button>
          </div>
        </div>

        <p class="queue-shortcuts">
          <span class="queue-shortcuts__keys">
            <kbd>J</kbd><kbd>K</kbd> 切换 · <kbd>A</kbd> 通过 · <kbd>R</kbd> 驳回 · <kbd>H</kbd> 挂起
          </span>
          <span class="queue-shortcuts__hint">输入框聚焦时不触发</span>
        </p>

        <ReviewQueueList
          :items="queue"
          :loading="queueLoading"
          :loading-more="loadingMore"
          :selectable="true"
          :selected-ids="selectedIds"
          :selected-photo-id="selectedPhotoId"
          :empty-title="emptyTitle"
          :empty-hint="emptyHint"
          @select="selectReview"
          @refresh="refreshQueue()"
          @toggle-select="toggleSelect"
        />

        <footer v-if="hasMoreQueue" ref="queueSentinel" class="queue-foot queue-sentinel">
          <span v-if="loadingMore" class="queue-sentinel__loading" aria-busy="true">正在加载更多…</span>
          <n-button v-else size="small" secondary @click="loadMoreQueue">加载更多</n-button>
        </footer>
      </section>

      <Teleport to="body" :disabled="!isNarrow">
        <div
          v-show="!isNarrow || drawerOpen"
          class="review-detail-col"
          :class="{ 'is-drawer': isNarrow && drawerOpen }"
        >
          <ReviewDetailPanel
            :review="detail"
            :loading="detailLoading"
            :error="detailError"
            :running="runPending"
            :deciding="deciding"
            :dismissible="isNarrow"
            @run="runReview"
            @retry="retryDetail"
            @close="closeDrawer"
            @preview="lightboxOpen = true"
            @submit-decision="handleDecision"
          />
        </div>
      </Teleport>

      <div
        v-if="isNarrow && drawerOpen"
        class="review-drawer-backdrop"
        aria-hidden="true"
        @click="closeDrawer"
      />
    </div>

    <AdminLightbox
      :show="lightboxOpen"
      :src="lightboxSrc"
      :title="lightboxTitle"
      :note="detail?.photo?.isRedacted ? '已脱敏图片 · 原图仅作者与管理员可见' : '原图只读，保持原始构图未裁切'"
      @close="lightboxOpen = false"
    />

    <n-modal
      v-model:show="batchDialog.open"
      preset="card"
      class="batch-modal"
      :title="`批量${BATCH_LABELS[batchDialog.decision]} · ${batchDialog.ids.length} 张照片`"
      style="width: 540px; max-width: 92vw"
      :mask-closable="!batchDialog.running"
      :close-on-esc="!batchDialog.running"
    >
      <n-space vertical size="medium">
        <n-alert type="warning" :bordered="false">
          将对已选 <strong>{{ batchDialog.ids.length }}</strong> 张照片批量<strong>{{ BATCH_LABELS[batchDialog.decision] }}</strong>。
          通过/驳回会给上传者发送通知，已有终判的照片会被自动跳过。
        </n-alert>

        <n-radio-group v-model:value="batchDialog.decision" name="batch-decision">
          <n-space>
            <n-radio value="approve">通过发布</n-radio>
            <n-radio value="reject">驳回</n-radio>
            <n-radio value="hold">挂起待补</n-radio>
          </n-space>
        </n-radio-group>

        <n-input
          v-model:value="batchDialog.reason"
          type="textarea"
          :rows="3"
          :maxlength="1000"
          show-count
          :placeholder="batchDialog.decision === 'reject' ? '请填写驳回理由（必填，会发给上传者）' : '批量操作理由（选填，会记录到审核日志）'"
          :status="batchDialog.error ? 'error' : undefined"
        />

        <n-alert v-if="batchDialog.error" type="error" :bordered="false">
          {{ batchDialog.error }}
        </n-alert>

        <n-alert v-if="batchFailures.length" type="warning" :bordered="false" class="batch-failures">
          <template #header>部分照片未处理成功（{{ batchFailures.length }} 张）</template>
          <ul class="batch-failures__list">
            <li v-for="failure in batchFailures" :key="failure.photoId">
              <span class="mono">{{ failure.photoId.slice(0, 8) }}</span>
              <span>{{ failure.error || '未知错误' }}</span>
            </li>
          </ul>
          <p class="batch-failures__hint">可修正后只重试失败的照片，其余已成功。</p>
        </n-alert>
      </n-space>

      <template #footer>
        <div class="batch-modal__foot">
          <n-button secondary :disabled="batchDialog.running" @click="closeBatch">取消</n-button>
          <n-button type="primary" :loading="batchDialog.running" @click="runBatch">
            确认{{ BATCH_LABELS[batchDialog.decision] }} {{ batchDialog.ids.length }} 张
          </n-button>
        </div>
      </template>
    </n-modal>

    <n-modal
      v-model:show="rerunDialog.open"
      preset="card"
      class="batch-modal"
      :title="`批量重跑失败审核 · ${rerunDialog.ids.length} 张`"
      style="width: 540px; max-width: 92vw"
      :mask-closable="!rerunDialog.running"
      :close-on-esc="!rerunDialog.running"
    >
      <n-space vertical size="medium">
        <n-alert type="info" :bordered="false">
          将对 <strong>{{ rerunDialog.ids.length }}</strong> 条失败记录各新建一次审核任务。
          服务端会再次核验，仅接收仍待审、未终判且最新状态为失败的作品；已排队、运行中或已完成的记录会跳过。
        </n-alert>
        <n-alert type="warning" :bordered="false">
          重跑可能产生 AI 调用费用。若再次失败，只保留失败结果，不会自动反复入队。
        </n-alert>
        <n-alert v-if="rerunSummary" :type="rerunSummary.failed ? 'warning' : 'success'" :bordered="false">
          本次处理 {{ rerunSummary.processed }} 条：成功入队 {{ rerunSummary.succeeded }} 条，失败 {{ rerunSummary.failed }} 条。
        </n-alert>
        <n-alert v-if="rerunDialog.error" type="error" :bordered="false">
          {{ rerunDialog.error }}
        </n-alert>
        <n-alert v-if="rerunFailures.length" type="warning" :bordered="false" class="batch-failures">
          <template #header>以下记录未入队（{{ rerunFailures.length }} 条）</template>
          <ul class="batch-failures__list">
            <li v-for="failure in rerunFailures" :key="failure.photoId">
              <span class="mono">{{ failure.photoId.slice(0, 8) }}</span>
              <span>{{ failure.error || '未知错误' }}</span>
            </li>
          </ul>
          <p class="batch-failures__hint">确认后可只重试这些失败项；成功入队的记录不会重复提交。</p>
        </n-alert>
      </n-space>
      <template #footer>
        <div class="batch-modal__foot">
          <n-button secondary :disabled="rerunDialog.running" @click="closeRerun">关闭</n-button>
          <n-button type="warning" :loading="rerunDialog.running" @click="runBatchRerun">
            确认重跑 {{ rerunDialog.ids.length }} 张
          </n-button>
        </div>
      </template>
    </n-modal>
  </div>
</template>

<script setup lang="ts">
import '../../styles/admin-review.css'
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useDialog, useMessage } from 'naive-ui'
import { ReloadOutline } from '@vicons/ionicons5'
import {
  getModerationDetail,
  getModerationQueue,
  getModerationStats,
  isFinalized,
  runModeration,
  submitBatchApproveSafe,
  submitBatchDecision,
  submitBatchRerun,
  submitModerationDecision,
  type BatchDecisionItem,
  type BatchRerunItem,
  type DecisionPayload,
  type ModerationDecision,
  type ModerationReview,
  type ModerationStats,
} from '../../api/moderation'
import { safeApprovalBlocker } from '../../utils/safeApproval'
import { getPhotoUrl } from '../../utils/format'
import StatsBar from '../../components/admin/StatsBar.vue'
import ReviewQueueList from '../../components/admin/ReviewQueueList.vue'
import ReviewDetailPanel from '../../components/admin/ReviewDetailPanel.vue'
import AdminLightbox from '../../components/admin/AdminLightbox.vue'
import { formatInteger, formatDateTime } from '../../components/admin/reviewDisplay'

const PAGE_SIZE = 20
const DEFAULT_TITLE = '视觉百花 Sakura Gallery'

const message = useMessage()
const dialog = useDialog()

const queue = ref<ModerationReview[]>([])
const total = ref(0)
const queueLoading = ref(false)
const queueError = ref('')
const statusFilter = ref('')
const tierFilter = ref('')
const pendingOnly = ref(false)
const privacyFilter = ref<'' | 'normal' | 'sensitive'>('')
const privacyOptions = [
  { label: '全部隐私级别', value: '' },
  { label: '普通', value: 'normal' },
  { label: '敏感', value: 'sensitive' },
]
const queueFilters = computed(() => ({
  status: statusFilter.value || undefined,
  tier: tierFilter.value || undefined,
  actionable: pendingOnly.value || undefined,
  privacy_level: privacyFilter.value || undefined,
}))
let queueSeq = 0

const selectedIds = ref<string[]>([])
const loadingMore = ref(false)
const queueSentinel = ref<HTMLElement | null>(null)
const lightboxOpen = ref(false)

const BATCH_LIMIT = 50
const BATCH_RERUN_LIMIT = 100
const batchDialog = reactive({
  open: false,
  decision: 'approve' as ModerationDecision,
  reason: '',
  ids: [] as string[],
  running: false,
  error: '',
})
const batchFailures = ref<BatchDecisionItem[]>([])
const rerunCollecting = ref(false)
const rerunDialog = reactive({
  open: false,
  ids: [] as string[],
  running: false,
  error: '',
})
const rerunFailures = ref<BatchRerunItem[]>([])
const rerunSummary = ref<{ processed: number; succeeded: number; failed: number } | null>(null)
let queueObserver: IntersectionObserver | undefined

const selectedPhotoId = ref('')
const detail = ref<ModerationReview | null>(null)
const detailLoading = ref(false)
const detailError = ref('')

const runPending = ref(false)
const deciding = ref(false)

const stats = ref<ModerationStats | null>(null)
const statsLoading = ref(false)
const statsError = ref('')
const statsDays = ref(7)

const autoRefresh = ref(false)
const isNarrow = ref(false)
const drawerOpen = ref(false)
const lastRefreshedAt = ref('')

let autoTimer: ReturnType<typeof setInterval> | undefined
let pollTimer: ReturnType<typeof setInterval> | undefined
let pollTries = 0
let mediaQuery: MediaQueryList | undefined

const statusOptions = [
  { label: '全部状态', value: '' },
  { label: '排队中', value: 'queued' },
  { label: 'AI 审核中', value: 'running' },
  { label: 'AI 已完成', value: 'completed' },
  { label: 'AI 失败', value: 'failed' },
]

const tierOptions = [
  { label: '全部等级', value: '' },
  { label: 'L0 免审即发', value: 'L0' },
  { label: 'L1 人工精选', value: 'L1' },
  { label: 'L2 强制前审', value: 'L2' },
]

const pendingHumanCount = computed(() => stats.value?.pendingActionable ?? 0)

const selectedCount = computed(() => selectedIds.value.length)
const selectedFailedCount = computed(() => {
  const failedIds = new Set(
    queue.value.filter((review) => review.status === 'failed').map((review) => review.photoId),
  )
  return selectedIds.value.filter((id) => failedIds.has(id)).length
})
const allPageSelected = computed(
  () => queue.value.length > 0 && queue.value.every((review) => selectedIds.value.includes(review.photoId)),
)
const hasMoreQueue = computed(() => queue.value.length > 0 && queue.value.length < total.value)
const lightboxSrc = computed(() => (detail.value?.photo ? getPhotoUrl(detail.value.photo.id, 'original') : ''))
const lightboxTitle = computed(() => detail.value?.photo?.title || '审核图片')

const BATCH_LABELS: Record<ModerationDecision, string> = {
  approve: '通过',
  reject: '驳回',
  hold: '挂起',
}

const emptyTitle = computed(() => {
  if (pendingOnly.value) return '当前筛选下没有待人工的记录'
  if (statusFilter.value || tierFilter.value || privacyFilter.value) return '当前筛选下没有记录'
  return '审核队列是空的'
})

const emptyHint = computed(() => {
  if (pendingOnly.value) return '可以关闭“只看待人工”查看全部记录，也可以点刷新。'
  if (statusFilter.value || tierFilter.value || privacyFilter.value) return '试试放宽状态或等级筛选，或点刷新获取最新队列。'
  return '新投稿入队后会出现在这里；也可以点刷新确认后台 worker 是否在运行。'
})

function extractError(error: unknown, fallback: string): string {
  const candidate = error as {
    response?: { data?: { detail?: unknown }; status?: number }
    message?: string
  }
  const detail = candidate?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { msg?: unknown }
    if (first && typeof first.msg === 'string') return first.msg
  }
  if (typeof candidate?.message === 'string' && candidate.message.trim()) return candidate.message
  return fallback
}

function replaceQueueItem(review: ModerationReview) {
  const index = queue.value.findIndex((item) => item.photoId === review.photoId)
  if (index >= 0) queue.value[index] = review
}

async function refreshQueue(silent = false) {
  const seq = ++queueSeq
  loadingMore.value = false
  if (!silent) queueLoading.value = true
  queueError.value = ''
  try {
    const response = await getModerationQueue({
      ...queueFilters.value,
      limit: PAGE_SIZE,
      offset: 0,
    })
    if (seq !== queueSeq) return
    queue.value = response.items
    total.value = response.total
    lastRefreshedAt.value = formatDateTime(new Date().toISOString())

    // 已不在当前列表中的选中项自动移除
    const present = new Set(response.items.map((item) => item.photoId))
    selectedIds.value = selectedIds.value.filter((id) => present.has(id))

    const nextSelected = response.items.find((item) => item.photoId === selectedPhotoId.value)
    if (nextSelected) {
      replaceQueueItem(nextSelected)
    } else if (!isNarrow.value && !selectedPhotoId.value && response.items[0]) {
      selectReview(response.items[0])
    }
  } catch (error) {
    if (seq !== queueSeq) return
    queueError.value = extractError(error, '审核队列加载失败，请稍后重试')
  } finally {
    if (seq === queueSeq) queueLoading.value = false
  }
}

async function loadMoreQueue() {
  if (queueLoading.value || loadingMore.value || !hasMoreQueue.value) return
  const seq = queueSeq
  loadingMore.value = true
  try {
    const response = await getModerationQueue({
      ...queueFilters.value,
      limit: PAGE_SIZE,
      offset: queue.value.length,
    })
    if (seq !== queueSeq) return
    const seen = new Set(queue.value.map((item) => item.photoId))
    queue.value = [...queue.value, ...response.items.filter((item) => !seen.has(item.photoId))]
    total.value = response.total
  } catch (error) {
    if (seq === queueSeq) message.error(extractError(error, '加载更多失败，请稍后重试'))
  } finally {
    if (seq === queueSeq) loadingMore.value = false
  }
}

async function loadStats(silent = false) {
  if (!silent) statsLoading.value = true
  statsError.value = ''
  try {
    stats.value = await getModerationStats(statsDays.value)
  } catch (error) {
    statsError.value = extractError(error, '审核统计加载失败')
  } finally {
    statsLoading.value = false
  }
}

function stopPolling() {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = undefined
  pollTries = 0
}

function startPolling(photoId: string) {
  stopPolling()
  pollTimer = setInterval(() => {
    pollTries += 1
    if (pollTries > 20) {
      stopPolling()
      message.info('AI 仍在后台审核，稍后可手动刷新查看')
      return
    }
    void getModerationDetail(photoId)
      .then((review) => {
        if (selectedPhotoId.value === photoId) detail.value = review
        replaceQueueItem(review)
        if (review.status !== 'queued' && review.status !== 'running') {
          stopPolling()
          void refreshQueue(true)
          void loadStats(true)
        }
      })
      .catch(() => {
        // 轮询失败不打断，下一轮继续
      })
  }, 3000)
}

async function loadDetail(photoId: string) {
  detailLoading.value = true
  detailError.value = ''
  stopPolling()
  try {
    const review = await getModerationDetail(photoId)
    if (selectedPhotoId.value !== photoId) return
    detail.value = review
    replaceQueueItem(review)
    if (review.status === 'queued' || review.status === 'running') startPolling(photoId)
  } catch (error) {
    if (selectedPhotoId.value !== photoId) return
    detailError.value = extractError(error, '获取审核详情失败')
  } finally {
    if (selectedPhotoId.value === photoId) detailLoading.value = false
  }
}

function selectReview(review: ModerationReview) {
  selectedPhotoId.value = review.photoId
  detail.value = review
  detailError.value = ''
  if (isNarrow.value) drawerOpen.value = true
  void loadDetail(review.photoId)
}

function retryDetail() {
  if (selectedPhotoId.value) void loadDetail(selectedPhotoId.value)
}

function closeDrawer() {
  drawerOpen.value = false
}

async function runReview() {
  const photoId = selectedPhotoId.value
  if (!photoId || runPending.value) return
  runPending.value = true
  try {
    const response = await runModeration(photoId)
    message.success(response.message || '审核任务已入队')
    startPolling(photoId)
    void refreshQueue(true)
  } catch (error) {
    const text = extractError(error, '重新审核失败')
    if (/409|未启用|MODERATION_ENABLED/i.test(text)) {
      message.warning(text)
    } else {
      message.error(text)
    }
  } finally {
    runPending.value = false
  }
}

async function handleDecision(payload: DecisionPayload) {
  const photoId = selectedPhotoId.value
  if (!photoId || deciding.value) return
  deciding.value = true
  try {
    const review = await submitModerationDecision(photoId, payload)
    detail.value = review
    replaceQueueItem(review)
    const label = payload.decision === 'approve' ? '通过' : payload.decision === 'reject' ? '驳回' : '挂起'
    message.success(`人工终判已提交：${label}`)
    void refreshQueue(true)
    void loadStats(true)
  } catch (error) {
    const text = extractError(error, '提交人工终判失败')
    if (/已有终判|409/.test(text)) {
      message.warning('该照片已有终判，不能重复决策，已为你刷新最新记录')
      void loadDetail(photoId)
      void refreshQueue(true)
    } else {
      message.error(text)
    }
  } finally {
    deciding.value = false
  }
}

// ────────────────────────────────────────────────────────────
// 选择 / 批量终判
// ────────────────────────────────────────────────────────────

function toggleSelect(photoId: string) {
  selectedIds.value = selectedIds.value.includes(photoId)
    ? selectedIds.value.filter((id) => id !== photoId)
    : [...selectedIds.value, photoId]
}

function toggleSelectAllPage() {
  if (allPageSelected.value) {
    const pageIds = new Set(queue.value.map((review) => review.photoId))
    selectedIds.value = selectedIds.value.filter((id) => !pageIds.has(id))
  } else {
    const merged = new Set([...selectedIds.value, ...queue.value.map((review) => review.photoId)])
    selectedIds.value = [...merged]
  }
}

function clearSelection() {
  selectedIds.value = []
}

const safeRunning = ref(false)
const safeDialogOpen = ref(false)
const safeReport = ref<{ approved: number; skipped: number; details: string[]; error: string } | null>(null)
const safeSelection = computed(() => {
  const selected = new Set(selectedIds.value)
  return queue.value.filter(row => selected.has(row.photoId)).map(row => ({
    id: row.photoId, title: row.photo?.title || row.photoId, blocker: safeApprovalBlocker(row),
  }))
})
const safeCount = computed(() => safeSelection.value.filter(row => !row.blocker).length)

function confirmSafeApproval() {
  if (!safeCount.value || safeRunning.value || safeDialogOpen.value) return
  const rows = safeSelection.value
  const ids = rows.filter(row => !row.blocker).map(row => row.id)
  const excluded = rows.filter(row => row.blocker)
  const titles = new Map(rows.map(row => [row.id, row.title]))
  safeDialogOpen.value = true
  const confirmation = dialog.warning({
    title: '安全批量放行 L0',
    content: `将提交 ${ids.length} 张无规则告警、非敏感且非 AI 生成的 L0 作品，跳过其余 ${excluded.length} 张。服务器会再次校验，符合条件的作品将立即公开。`,
    positiveText: '确认放行',
    negativeText: '取消',
    maskClosable: false,
    closable: false,
    closeOnEsc: false,
    onAfterLeave: () => { safeDialogOpen.value = false },
    onNegativeClick: () => !safeRunning.value,
    onPositiveClick: async () => {
      if (safeRunning.value) return false
      safeRunning.value = true
      confirmation.loading = true
      confirmation.negativeButtonProps = { disabled: true }
      const report = {
        approved: 0, skipped: excluded.length, error: '',
        details: excluded.map(row => `${row.title} · 跳过（${row.blocker}）`),
      }
      try {
        for (let start = 0; start < ids.length; start += BATCH_LIMIT) {
          const result = await submitBatchApproveSafe(ids.slice(start, start + BATCH_LIMIT))
          report.approved += result.approved
          report.skipped += result.skipped
          for (const item of result.items) {
            const outcome = item.approved ? '已放行' : `跳过（${item.reason || '未通过复查'}）`
            report.details.push(`${titles.get(item.photoId) || item.photoId} · ${outcome}`)
          }
        }
      } catch (error) {
        report.error = extractError(error, '部分结果未确认，请核对刷新后的队列。')
      } finally {
        safeRunning.value = false
        safeReport.value = report
        clearSelection()
        refreshAll()
      }
    },
  })
}

function openBatch(decision: ModerationDecision, ids: string[]) {
  if (!ids.length) {
    message.info('请先勾选要处理的照片')
    return
  }
  const actionable = new Set(queue.value.filter((item) => !isFinalized(item)).map((item) => item.photoId))
  const valid = ids.filter((id) => actionable.has(id))
  if (!valid.length) {
    message.info('所选照片都已有终判，不能重复决策')
    return
  }
  if (valid.length < ids.length) {
    message.info(`已跳过 ${ids.length - valid.length} 张已有终判的照片`)
  }
  batchDialog.decision = decision
  batchDialog.ids = valid
  batchDialog.reason = ''
  batchDialog.error = ''
  batchFailures.value = []
  batchDialog.open = true
}

function closeBatch() {
  if (batchDialog.running) return
  batchDialog.open = false
}

async function runBatch() {
  if (batchDialog.running || !batchDialog.ids.length) return
  if (batchDialog.decision === 'reject' && !batchDialog.reason.trim()) {
    batchDialog.error = '驳回需要填写理由，便于上传者理解。'
    return
  }
  batchDialog.running = true
  batchDialog.error = ''
  batchFailures.value = []
  try {
    const chunks: string[][] = []
    for (let index = 0; index < batchDialog.ids.length; index += BATCH_LIMIT) {
      chunks.push(batchDialog.ids.slice(index, index + BATCH_LIMIT))
    }
    const outcomes: BatchDecisionItem[] = []
    let succeeded = 0
    for (const chunk of chunks) {
      const response = await submitBatchDecision({
        photoIds: chunk,
        decision: batchDialog.decision,
        reason: batchDialog.reason.trim() || undefined,
      })
      succeeded += response.succeeded
      outcomes.push(...response.items)
    }
    const failures = outcomes.filter((item) => !item.ok)
    batchFailures.value = failures
    // 部分失败时，把待处理范围收窄到失败项，避免「重试」重复提交已成功的照片
    if (failures.length > 0) batchDialog.ids = failures.map((item) => item.photoId)
    const failed = outcomes.length - succeeded
    const label = BATCH_LABELS[batchDialog.decision]
    if (failed === 0) {
      message.success(`已批量${label} ${succeeded} 张照片`)
      batchDialog.open = false
      batchDialog.ids = []
      clearSelection()
    } else {
      message.warning(`批量${label}完成：成功 ${succeeded} 张，失败 ${failed} 张`)
    }
    await Promise.all([refreshQueue(true), loadStats(true)])
    if (selectedPhotoId.value && batchDialog.ids.includes(selectedPhotoId.value)) {
      void loadDetail(selectedPhotoId.value)
    }
  } catch (error) {
    batchDialog.error = extractError(error, '批量终判失败，请稍后重试')
  } finally {
    batchDialog.running = false
  }
}

// ────────────────────────────────────────────────────────────
// 批量重跑失败审核
// ────────────────────────────────────────────────────────────

function openRerunDialog(ids: string[]) {
  const uniqueIds = [...new Set(ids)]
  if (!uniqueIds.length) {
    message.info('当前没有可重跑的失败记录')
    return
  }
  rerunDialog.ids = uniqueIds
  rerunDialog.error = ''
  rerunDialog.open = true
  rerunFailures.value = []
  rerunSummary.value = null
}

function openSelectedRerun() {
  const selected = new Set(selectedIds.value)
  const ids = queue.value
    .filter((review) => review.status === 'failed' && selected.has(review.photoId))
    .map((review) => review.photoId)
  if (ids.length < selected.size) {
    message.info(`已跳过 ${selected.size - ids.length} 张非失败状态的记录`)
  }
  openRerunDialog(ids)
}

async function openFailedFilterRerun() {
  if (rerunCollecting.value || rerunDialog.running || !total.value) return
  rerunCollecting.value = true
  try {
    const filters = queueFilters.value
    const seq = queueSeq
    const expected = total.value
    const ids = new Set<string>()
    for (let offset = 0; offset < expected; offset += BATCH_RERUN_LIMIT) {
      const response = await getModerationQueue({
        ...filters,
        status: 'failed',
        limit: BATCH_RERUN_LIMIT,
        offset,
      })
      if (seq !== queueSeq) return
      response.items.forEach((review) => ids.add(review.photoId))
      if (!response.items.length) break
    }
    openRerunDialog([...ids])
  } catch (error) {
    message.error(extractError(error, '获取失败记录失败，请稍后重试'))
  } finally {
    rerunCollecting.value = false
  }
}

function closeRerun() {
  if (!rerunDialog.running) rerunDialog.open = false
}

async function runBatchRerun() {
  if (rerunDialog.running || !rerunDialog.ids.length) return
  rerunDialog.running = true
  rerunDialog.error = ''
  rerunFailures.value = []
  rerunSummary.value = null
  const ids = [...rerunDialog.ids]
  const outcomes: BatchRerunItem[] = []
  let nextIndex = 0
  try {
    for (; nextIndex < ids.length; nextIndex += BATCH_RERUN_LIMIT) {
      const response = await submitBatchRerun({
        photoIds: ids.slice(nextIndex, nextIndex + BATCH_RERUN_LIMIT),
      })
      outcomes.push(...response.items)
    }
    const failures = outcomes.filter((item) => !item.ok)
    const succeededIds = new Set(outcomes.filter((item) => item.ok).map((item) => item.photoId))
    const succeeded = succeededIds.size
    rerunSummary.value = {
      processed: outcomes.length,
      succeeded,
      failed: outcomes.length - succeeded,
    }
    rerunFailures.value = failures
    selectedIds.value = selectedIds.value.filter((id) => !succeededIds.has(id))
    if (failures.length) {
      rerunDialog.ids = failures.map((item) => item.photoId)
      message.warning(`批量重跑入队完成：成功 ${succeeded} 张，失败 ${failures.length} 张`)
    } else {
      message.success(`已批量入队 ${succeeded} 张失败作品，每张仅重跑一次`)
      rerunDialog.open = false
      rerunDialog.ids = []
    }
    await Promise.all([refreshQueue(true), loadStats(true)])
    if (selectedPhotoId.value && succeededIds.has(selectedPhotoId.value)) {
      void loadDetail(selectedPhotoId.value)
    }
  } catch (error) {
    const knownFailures = outcomes.filter((item) => !item.ok)
    const unconfirmedIds = ids.slice(nextIndex)
    rerunFailures.value = knownFailures
    rerunDialog.ids = [...new Set([
      ...knownFailures.map((item) => item.photoId),
      ...unconfirmedIds,
    ])]
    if (outcomes.length) {
      const succeeded = outcomes.filter((item) => item.ok).length
      rerunSummary.value = {
        processed: outcomes.length,
        succeeded,
        failed: outcomes.length - succeeded,
      }
    }
    rerunDialog.error = `${extractError(error, '批量重跑失败')}；未确认的 ${unconfirmedIds.length} 条已保留，可手动重试，系统不会自动重发。`
    await Promise.all([refreshQueue(true), loadStats(true)])
  } finally {
    rerunDialog.running = false
  }
}

// ────────────────────────────────────────────────────────────
// 键盘快捷键：J/K 切换 · A 通过 · R 驳回 · H 挂起
// ────────────────────────────────────────────────────────────

function isTypingTarget(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null
  if (!element) return false
  return (
    element.tagName === 'INPUT' ||
    element.tagName === 'TEXTAREA' ||
    element.tagName === 'SELECT' ||
    element.isContentEditable ||
    Boolean(element.closest('[contenteditable="true"]'))
  )
}

function quickDecide(decision: ModerationDecision) {
  const review = queue.value.find((item) => item.photoId === selectedPhotoId.value)
  if (!review) {
    message.info('请先用 J / K 选中一条记录')
    return
  }
  if (isFinalized(review)) {
    message.info('这张照片已有终判，不能重复决策')
    return
  }
  if (decision === 'reject') {
    openBatch('reject', [review.photoId])
    return
  }
  void submitQuickDecision(decision)
}

async function submitQuickDecision(decision: ModerationDecision) {
  if (deciding.value) return
  deciding.value = true
  try {
    const review = await submitModerationDecision(selectedPhotoId.value, {
      decision,
      reason: decision === 'approve' ? '快捷键操作：通过' : '快捷键操作：挂起待补',
    })
    detail.value = review
    replaceQueueItem(review)
    message.success(`人工终判已提交：${BATCH_LABELS[decision]}`)
    void refreshQueue(true)
    void loadStats(true)
  } catch (error) {
    const text = extractError(error, '提交人工终判失败')
    if (/已有终判|409/.test(text)) {
      message.warning('该照片已有终判，不能重复决策，已为你刷新最新记录')
      void loadDetail(selectedPhotoId.value)
      void refreshQueue(true)
    } else {
      message.error(text)
    }
  } finally {
    deciding.value = false
  }
}

function moveCurrent(delta: 1 | -1) {
  const list = queue.value
  if (!list.length) return
  const currentIndex = list.findIndex((review) => review.photoId === selectedPhotoId.value)
  const nextIndex = currentIndex < 0 ? 0 : Math.min(Math.max(currentIndex + delta, 0), list.length - 1)
  const target = list[nextIndex]
  if (!target) return
  selectReview(target)
  queue.value.length // keep reactivity order
}

function onStatsDaysChange(days: number) {
  statsDays.value = days
  void loadStats()
}

function refreshAll() {
  void refreshQueue()
  void loadStats()
  if (selectedPhotoId.value && !isNarrow.value) void loadDetail(selectedPhotoId.value)
}

function applyAutoRefresh(enabled: boolean) {
  if (autoTimer) clearInterval(autoTimer)
  autoTimer = undefined
  if (enabled) {
    autoTimer = setInterval(() => {
      void refreshQueue(true)
      void loadStats(true)
    }, 20000)
  }
}

function syncNarrow() {
  isNarrow.value = mediaQuery?.matches ?? false
  if (!isNarrow.value) drawerOpen.value = false
}

function onGlobalKeydown(event: KeyboardEvent) {
  if (safeDialogOpen.value || safeRunning.value) return
  if (event.key === 'Escape') {
    if (lightboxOpen.value) {
      lightboxOpen.value = false
      return
    }
    if (batchDialog.open) {
      closeBatch()
      return
    }
    if (rerunDialog.open) {
      closeRerun()
      return
    }
    if (isNarrow.value && drawerOpen.value) closeDrawer()
    return
  }
  if (batchDialog.open || rerunDialog.open || lightboxOpen.value || isTypingTarget(event.target)) return
  if (event.metaKey || event.ctrlKey || event.altKey) return
  const key = event.key.toLowerCase()
  if (key === 'j') {
    event.preventDefault()
    moveCurrent(1)
  } else if (key === 'k') {
    event.preventDefault()
    moveCurrent(-1)
  } else if (key === 'a') {
    event.preventDefault()
    quickDecide('approve')
  } else if (key === 'r') {
    event.preventDefault()
    quickDecide('reject')
  } else if (key === 'h') {
    event.preventDefault()
    quickDecide('hold')
  }
}

watch(queueSentinel, (el, previous) => {
  if (previous) queueObserver?.unobserve(previous)
  if (el) queueObserver?.observe(el)
})

watch(queueFilters, () => {
  stopPolling()
  selectedPhotoId.value = ''
  detail.value = null
  detailLoading.value = false
  detailError.value = ''
  drawerOpen.value = false
  queue.value = []
  total.value = 0
  clearSelection()
  void refreshQueue()
})

watch(autoRefresh, (enabled) => applyAutoRefresh(enabled))

watch(
  () => isNarrow.value && drawerOpen.value,
  (open) => {
    document.body.style.overflow = open ? 'hidden' : ''
  },
)

onMounted(() => {
  document.title = 'AI 审核队列 · 视觉百花管理后台'
  mediaQuery = window.matchMedia('(max-width: 900px)')
  syncNarrow()
  mediaQuery.addEventListener('change', syncNarrow)
  window.addEventListener('keydown', onGlobalKeydown)
  queueObserver = new IntersectionObserver(
    (entries) => {
      if (entries.some((entry) => entry.isIntersecting)) void loadMoreQueue()
    },
    { rootMargin: '240px 0px 240px 0px' },
  )
  if (queueSentinel.value) queueObserver.observe(queueSentinel.value)
  void refreshQueue()
  void loadStats()
})

onBeforeUnmount(() => {
  stopPolling()
  if (autoTimer) clearInterval(autoTimer)
  mediaQuery?.removeEventListener('change', syncNarrow)
  queueObserver?.disconnect()
  window.removeEventListener('keydown', onGlobalKeydown)
  document.body.style.overflow = ''
  document.title = DEFAULT_TITLE
})
</script>

<style scoped>
.backlog {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 20px;
  padding: 12px 16px;
  background: var(--sakura-mist);
  border-radius: 12px;
  font-variant-numeric: tabular-nums;
}
.backlog small { margin-left: auto; color: var(--muted); }
</style>
