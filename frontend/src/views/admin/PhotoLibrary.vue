<template>
  <div class="library-page">
    <header class="library-head">
      <div>
        <p class="library-eyebrow">管理后台 · 内容</p>
        <h1 class="library-title">照片库</h1>
        <p class="library-desc">
          全站作品的统一管理视图：筛选、批量终判、批量删除、编辑与重跑 AI。
          通过 / 驳回走审核终判路径，会给上传者发通知并同步策展归档。
        </p>
      </div>
      <n-button secondary :loading="loading" @click="refresh">
        <template #icon><n-icon><ReloadOutline /></n-icon></template>
        刷新
      </n-button>
    </header>

    <div class="library-filters">
      <n-select
        v-model:value="statusFilter"
        size="small"
        class="filter-item"
        :options="statusOptions"
        :consistent-menu-width="false"
      />
      <n-select
        v-model:value="seasonFilter"
        size="small"
        class="filter-item"
        :options="seasonOptions"
        :consistent-menu-width="false"
      />
      <n-input
        v-model:value="searchInput"
        size="small"
        class="filter-item filter-search"
        placeholder="搜索标题 / 文件名 / 描述"
        clearable
        @keyup.enter="applySearch"
        @clear="applySearch"
      />
      <n-input
        v-model:value="tagInput"
        size="small"
        class="filter-item"
        placeholder="标签（模糊匹配）"
        clearable
        @keyup.enter="applySearch"
        @clear="applySearch"
      />
      <n-button size="small" type="primary" secondary @click="applySearch">查询</n-button>
    </div>

    <div class="library-bulk">
      <label class="library-select-all">
        <input
          type="checkbox"
          :checked="allPageSelected"
          :aria-label="allPageSelected ? '取消全选本页' : '全选本页'"
          @change="toggleSelectAllPage"
        />
        <span>全选本页</span>
      </label>
      <span class="library-bulk-count">
        {{ selectedIds.length ? `已选 ${selectedIds.length} 张` : `共 ${formatInteger(total)} 张 · 勾选后可批量操作` }}
      </span>
      <div class="library-bulk-actions">
        <n-button size="tiny" type="success" secondary :disabled="!selectedIds.length" @click="openBatch('approve')">
          批量通过
        </n-button>
        <n-button size="tiny" type="error" secondary :disabled="!selectedIds.length" @click="openBatch('reject')">
          批量驳回
        </n-button>
        <n-button
          v-if="authStore.isAdmin"
          size="tiny"
          type="warning"
          secondary
          :disabled="!selectedIds.length"
          @click="deleteDialog.open = true"
        >
          批量删除
        </n-button>
        <n-button v-if="selectedIds.length" size="tiny" quaternary @click="selectedIds = []">清空</n-button>
      </div>
    </div>

    <n-alert v-if="error" type="error" :bordered="false" class="library-alert">
      {{ error }}
      <template #action>
        <n-button size="tiny" quaternary @click="refresh">重试</n-button>
      </template>
    </n-alert>

    <div v-if="loading && !items.length" class="library-grid" aria-busy="true">
      <div v-for="i in 12" :key="i" class="library-card library-card--skeleton">
        <div class="library-thumb skeleton-block" />
        <div class="library-card-body">
          <div class="skeleton-line" />
          <div class="skeleton-line skeleton-line--short" />
        </div>
      </div>
    </div>

    <n-empty
      v-else-if="!items.length"
      class="library-empty"
      description="当前筛选下没有作品"
    />

    <div v-else class="library-grid">
      <article
        v-for="photo in items"
        :key="photo.id"
        class="library-card"
        :class="{ 'is-selected': selectedIds.includes(photo.id) }"
      >
        <div class="library-thumb-wrap">
          <button
            type="button"
            class="library-thumb-btn"
            :aria-label="`查看 ${photo.title || photo.filename} 详情`"
            @click="openDetail(photo)"
          >
            <img
              v-if="thumbUrls[photo.id]"
              :src="thumbUrls[photo.id]"
              :alt="photo.title || photo.filename"
              class="library-thumb"
              loading="lazy"
            />
            <div v-else class="library-thumb library-thumb--pending" :style="{ background: photo.lqip_color || '#f6e3ea' }" />
            <span v-if="photo.is_aigc" class="library-badge library-badge--aigc">AI 生成</span>
            <span v-if="photo.privacy_level === 'sensitive'" class="library-badge library-badge--sensitive">人像脱敏</span>
          </button>
          <label class="library-check" :aria-label="`选择 ${photo.title || photo.filename}`">
            <input
              type="checkbox"
              :checked="selectedIds.includes(photo.id)"
              @change="toggleSelect(photo.id)"
            />
          </label>
        </div>
        <div class="library-card-body">
          <p class="library-card-title" :title="photo.title || photo.filename">
            {{ photo.title || photo.filename }}
          </p>
          <div class="library-card-meta">
            <n-tag size="small" :type="statusTagType(photo.status)" :bordered="false" round>
              {{ statusLabel(photo.status) }}
            </n-tag>
            <span class="library-card-sub">
              {{ photo.uploader_name || photo.author || '未知作者' }}
              <template v-if="photo.season"> · {{ seasonLabel(photo.season) }}</template>
            </span>
          </div>
        </div>
      </article>
    </div>

    <footer v-if="items.length < total" class="library-foot">
      <n-button secondary :loading="loadingMore" @click="loadMore">
        加载更多（{{ items.length }} / {{ formatInteger(total) }}）
      </n-button>
    </footer>

    <!-- 详情抽屉 -->
    <n-drawer v-model:show="drawerOpen" :width="460" placement="right">
      <n-drawer-content :title="detail?.title || detail?.filename || '作品详情'" closable>
        <template v-if="detail">
          <img
            v-if="detailThumb"
            :src="detailThumb"
            :alt="detail.title || detail.filename"
            class="library-detail-img"
          />
          <div class="library-detail-tags">
            <n-tag size="small" :type="statusTagType(detail.status)" :bordered="false" round>
              {{ statusLabel(detail.status) }}
            </n-tag>
            <n-tag v-if="detail.is_aigc" size="small" type="info" :bordered="false" round>AI 生成</n-tag>
            <n-tag v-if="detail.privacy_level === 'sensitive'" size="small" type="warning" :bordered="false" round>
              人像敏感
            </n-tag>
            <n-tag
              v-if="detail.privacy_level === 'sensitive' && detail.redacted_ready === false"
              size="small"
              type="error"
              :bordered="false"
              round
            >
              脱敏未完成 · 匿名已隐藏
            </n-tag>
          </div>

          <n-descriptions label-placement="left" :column="1" size="small" class="library-detail-desc">
            <n-descriptions-item label="作者">{{ detail.uploader_name || detail.author || '—' }}</n-descriptions-item>
            <n-descriptions-item label="拍摄时间">{{ detail.captured_at ? formatDateTime(detail.captured_at) : '—' }}</n-descriptions-item>
            <n-descriptions-item label="上传时间">{{ formatDateTime(detail.created_at) }}</n-descriptions-item>
            <n-descriptions-item label="发布时间">{{ detail.published_at ? formatDateTime(detail.published_at) : '—' }}</n-descriptions-item>
            <n-descriptions-item label="尺寸">{{ detail.width && detail.height ? `${detail.width} × ${detail.height}` : '—' }}</n-descriptions-item>
            <n-descriptions-item label="季节 / 校区">{{ seasonLabel(detail.season) }}{{ detail.campus ? ` · ${detail.campus}` : '' }}</n-descriptions-item>
          </n-descriptions>

          <section class="library-detail-section">
            <h3>标题</h3>
            <div class="library-title-edit">
              <n-input v-model:value="titleDraft" size="small" :maxlength="200" placeholder="作品标题" />
              <n-button size="small" type="primary" secondary :loading="savingTitle" :disabled="titleDraft === (detail.title || '')" @click="saveTitle">
                保存
              </n-button>
            </div>
          </section>

          <section class="library-detail-section">
            <h3>标签</h3>
            <div class="library-tag-list">
              <n-tag v-for="tag in detail.tags" :key="tag" size="small" :bordered="false" round>{{ tag }}</n-tag>
              <span v-if="!detail.tags.length" class="library-muted">暂无标签</span>
            </div>
            <div class="library-title-edit">
              <n-input v-model:value="newTag" size="small" placeholder="添加标签（回车）" @keyup.enter="addTag" />
              <n-button size="small" secondary :disabled="!newTag.trim()" @click="addTag">添加</n-button>
            </div>
          </section>

          <section v-if="exifEntries.length" class="library-detail-section">
            <h3>EXIF（脱敏白名单）</h3>
            <n-descriptions label-placement="left" :column="1" size="small">
              <n-descriptions-item v-for="[key, value] in exifEntries" :key="key" :label="key">
                {{ value }}
              </n-descriptions-item>
            </n-descriptions>
          </section>

          <section class="library-detail-section">
            <h3>操作</h3>
            <n-space vertical size="small">
              <n-button size="small" secondary :loading="rerunning" @click="rerunModeration">重新 AI 审核</n-button>
              <n-button
                v-if="authStore.isAdmin"
                size="small"
                type="warning"
                secondary
                @click="openPrivacyDialog"
              >
                {{ detail.privacy_level === 'sensitive' ? '恢复普通展示' : '转为人像分层' }}
              </n-button>
              <n-button size="small" secondary tag="a" :href="`/photo/${detail.id}`" target="_blank">
                查看公开页
              </n-button>
              <n-button v-if="authStore.isAdmin" size="small" type="error" secondary @click="deleteSingle">
                删除此作品
              </n-button>
            </n-space>
          </section>
        </template>
      </n-drawer-content>
    </n-drawer>

    <!-- 人像分级 -->
    <n-modal
      v-model:show="privacyDialog.open"
      preset="card"
      :title="privacyDialog.level === 'sensitive' ? '转为人像分层' : '恢复普通展示'"
      style="width: 500px; max-width: 92vw"
      :mask-closable="!privacyDialog.running"
    >
      <n-space vertical size="medium">
        <n-alert type="warning" :bordered="false">
          {{ privacyDialog.level === 'sensitive'
            ? '作品保持已通过状态；匿名立即隐藏，普通登录用户只能看脱敏图，作者、管理员与白名单仍可看原图。'
            : '恢复后普通访客可按既有公开规则查看原图；既有脱敏文件会保留，操作可在审计日志追溯。' }}
        </n-alert>
        <n-input
          v-model:value="privacyDialog.reason"
          type="textarea"
          :rows="3"
          :maxlength="500"
          show-count
          placeholder="请填写分级或恢复理由（必填）"
        />
        <n-alert v-if="privacyDialog.error" type="error" :bordered="false">{{ privacyDialog.error }}</n-alert>
      </n-space>
      <template #footer>
        <n-space justify="end">
          <n-button secondary :disabled="privacyDialog.running" @click="privacyDialog.open = false">取消</n-button>
          <n-button type="primary" :loading="privacyDialog.running" @click="runPrivacyUpdate">
            确认{{ privacyDialog.level === 'sensitive' ? '转为分层' : '恢复展示' }}
          </n-button>
        </n-space>
      </template>
    </n-modal>

    <!-- 批量终判 -->
    <n-modal
      v-model:show="batchDialog.open"
      preset="card"
      :title="`批量${batchDialog.decision === 'approve' ? '通过' : '驳回'} · ${batchDialog.ids.length} 张`"
      style="width: 520px; max-width: 92vw"
      :mask-closable="!batchDialog.running"
    >
      <n-space vertical size="medium">
        <n-alert type="warning" :bordered="false">
          走审核终判路径：会给上传者发通知、同步策展归档；已有终判的照片自动跳过。
        </n-alert>
        <n-input
          v-model:value="batchDialog.reason"
          type="textarea"
          :rows="3"
          :maxlength="1000"
          show-count
          :placeholder="batchDialog.decision === 'reject' ? '驳回理由（必填，会发给上传者）' : '操作理由（选填，记录到审核日志）'"
        />
        <n-alert v-if="batchDialog.error" type="error" :bordered="false">{{ batchDialog.error }}</n-alert>
      </n-space>
      <template #footer>
        <n-space justify="end">
          <n-button secondary :disabled="batchDialog.running" @click="batchDialog.open = false">取消</n-button>
          <n-button type="primary" :loading="batchDialog.running" @click="runBatch">
            确认{{ batchDialog.decision === 'approve' ? '通过' : '驳回' }} {{ batchDialog.ids.length }} 张
          </n-button>
        </n-space>
      </template>
    </n-modal>

    <!-- 批量删除 -->
    <n-modal
      v-model:show="deleteDialog.open"
      preset="card"
      title="批量删除作品"
      style="width: 480px; max-width: 92vw"
      :mask-closable="!deleteDialog.running"
    >
      <n-space vertical size="medium">
        <n-alert type="error" :bordered="false">
          将永久删除 <strong>{{ selectedIds.length }}</strong> 张作品的数据库记录与全部派生文件
          （原图 / 缩略图 / 压缩图 / 变体 / 脱敏图），<strong>不可恢复</strong>。
        </n-alert>
        <n-input
          v-model:value="deleteDialog.confirm"
          size="small"
          placeholder="输入「删除」两个字确认"
        />
      </n-space>
      <template #footer>
        <n-space justify="end">
          <n-button secondary :disabled="deleteDialog.running" @click="deleteDialog.open = false">取消</n-button>
          <n-button
            type="error"
            :loading="deleteDialog.running"
            :disabled="deleteDialog.confirm !== '删除'"
            @click="runBatchDelete"
          >
            永久删除 {{ selectedIds.length }} 张
          </n-button>
        </n-space>
      </template>
    </n-modal>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { ReloadOutline } from '@vicons/ionicons5'
import {
  getPhotos,
  updatePhoto,
  updatePhotoPrivacy,
  updatePhotoTags,
  batchDeletePhotos,
} from '../../api/photo'
import { fetchAdminPhotoThumbUrl } from '../../utils/adminMedia'
import { submitBatchDecision, runModeration } from '../../api/moderation'
import { useAuthStore } from '../../stores/auth'
import { formatInteger, formatDateTime } from '../../components/admin/reviewDisplay'
import type { Photo } from '../../types/photo'
import '../../styles/admin-library.css'

const PAGE_SIZE = 48
const message = useMessage()
const authStore = useAuthStore()

const items = ref<Photo[]>([])
const total = ref(0)
const loading = ref(false)
const loadingMore = ref(false)
const error = ref('')
const thumbUrls = reactive<Record<string, string>>({})

const statusFilter = ref('')
const seasonFilter = ref('')
const searchInput = ref('')
const tagInput = ref('')
const searchText = ref('')
const tagText = ref('')

const selectedIds = ref<string[]>([])
const drawerOpen = ref(false)
const detail = ref<Photo | null>(null)
const detailThumb = ref('')
const titleDraft = ref('')
const savingTitle = ref(false)
const newTag = ref('')
const rerunning = ref(false)

const privacyDialog = reactive({
  open: false,
  level: 'sensitive' as 'normal' | 'sensitive',
  reason: '',
  running: false,
  error: '',
})

const batchDialog = reactive({
  open: false,
  decision: 'approve' as 'approve' | 'reject',
  reason: '',
  ids: [] as string[],
  running: false,
  error: '',
})
const deleteDialog = reactive({ open: false, running: false, confirm: '' })

const statusOptions = [
  { label: '全部状态', value: '' },
  { label: '待审核', value: 'pending' },
  { label: '已通过', value: 'approved' },
  { label: '已驳回', value: 'rejected' },
]
const seasonOptions = [
  { label: '全部季节', value: '' },
  { label: '春', value: 'Spring' },
  { label: '夏', value: 'Summer' },
  { label: '秋', value: 'Autumn' },
  { label: '冬', value: 'Winter' },
]

const SEASON_LABELS: Record<string, string> = {
  Spring: '春', Summer: '夏', Autumn: '秋', Winter: '冬',
  春季: '春', 夏季: '夏', 秋季: '秋', 冬季: '冬',
}

const allPageSelected = computed(
  () => items.value.length > 0 && items.value.every((p) => selectedIds.value.includes(p.id)),
)

const exifEntries = computed<[string, string][]>(() => {
  const exif = detail.value?.exif_data
  if (!exif) return []
  return Object.entries(exif)
    .filter(([key, value]) => !key.startsWith('_') && value != null && value !== '')
    .slice(0, 14)
    .map(([key, value]) => [key, String(value)])
})

function statusLabel(status: string): string {
  return { pending: '待审核', approved: '已通过', rejected: '已驳回' }[status] || status
}

function statusTagType(status: string): 'success' | 'warning' | 'error' | 'default' {
  if (status === 'approved') return 'success'
  if (status === 'pending') return 'warning'
  if (status === 'rejected') return 'error'
  return 'default'
}

function seasonLabel(season: string | null): string {
  if (!season) return '—'
  return SEASON_LABELS[season] || season
}

function extractError(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  return fallback
}

async function loadThumbs(photos: Photo[]) {
  await Promise.all(
    photos.map(async (photo) => {
      if (thumbUrls[photo.id]) return
      const url = await fetchAdminPhotoThumbUrl(photo.id)
      if (url) thumbUrls[photo.id] = url
    }),
  )
}

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    const response = await getPhotos({
      skip: 0,
      limit: PAGE_SIZE,
      status: statusFilter.value || undefined,
      season: seasonFilter.value || undefined,
      search: searchText.value || undefined,
      tag: tagText.value || undefined,
    })
    items.value = response.items
    total.value = response.total
    const present = new Set(response.items.map((p) => p.id))
    selectedIds.value = selectedIds.value.filter((id) => present.has(id))
    void loadThumbs(response.items)
  } catch (err) {
    error.value = extractError(err, '照片列表加载失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

async function loadMore() {
  if (loadingMore.value || items.value.length >= total.value) return
  loadingMore.value = true
  try {
    const response = await getPhotos({
      skip: items.value.length,
      limit: PAGE_SIZE,
      status: statusFilter.value || undefined,
      season: seasonFilter.value || undefined,
      search: searchText.value || undefined,
      tag: tagText.value || undefined,
    })
    const seen = new Set(items.value.map((p) => p.id))
    const fresh = response.items.filter((p) => !seen.has(p.id))
    items.value = [...items.value, ...fresh]
    total.value = Math.max(total.value, response.total)
    void loadThumbs(fresh)
  } catch (err) {
    message.error(extractError(err, '加载更多失败'))
  } finally {
    loadingMore.value = false
  }
}

function applySearch() {
  searchText.value = searchInput.value.trim()
  tagText.value = tagInput.value.trim()
  selectedIds.value = []
  void refresh()
}

function toggleSelect(id: string) {
  selectedIds.value = selectedIds.value.includes(id)
    ? selectedIds.value.filter((x) => x !== id)
    : [...selectedIds.value, id]
}

function toggleSelectAllPage() {
  if (allPageSelected.value) {
    const pageIds = new Set(items.value.map((p) => p.id))
    selectedIds.value = selectedIds.value.filter((id) => !pageIds.has(id))
  } else {
    selectedIds.value = [...new Set([...selectedIds.value, ...items.value.map((p) => p.id)])]
  }
}

async function openDetail(photo: Photo) {
  detail.value = photo
  titleDraft.value = photo.title || ''
  newTag.value = ''
  drawerOpen.value = true
  detailThumb.value = thumbUrls[photo.id] || ''
  if (!detailThumb.value) {
    const url = await fetchAdminPhotoThumbUrl(photo.id)
    if (url && detail.value?.id === photo.id) detailThumb.value = url
  }
}

async function saveTitle() {
  if (!detail.value || savingTitle.value) return
  savingTitle.value = true
  try {
    const updated = await updatePhoto(detail.value.id, { title: titleDraft.value.trim() || null })
    replaceItem(updated)
    detail.value = updated
    message.success('标题已保存')
  } catch (err) {
    message.error(extractError(err, '保存标题失败'))
  } finally {
    savingTitle.value = false
  }
}

async function addTag() {
  if (!detail.value || !newTag.value.trim()) return
  const tag = newTag.value.trim()
  try {
    const updated = await updatePhotoTags(detail.value.id, [tag])
    replaceItem(updated)
    detail.value = updated
    newTag.value = ''
  } catch (err) {
    message.error(extractError(err, '添加标签失败'))
  }
}

async function rerunModeration() {
  if (!detail.value || rerunning.value) return
  rerunning.value = true
  try {
    await runModeration(detail.value.id)
    message.success('已重新入队 AI 审核，结论稍后写回')
  } catch (err) {
    message.error(extractError(err, '重新审核失败'))
  } finally {
    rerunning.value = false
  }
}

function openPrivacyDialog() {
  if (!detail.value) return
  privacyDialog.level = detail.value.privacy_level === 'sensitive' ? 'normal' : 'sensitive'
  privacyDialog.reason = ''
  privacyDialog.error = ''
  privacyDialog.open = true
}

async function runPrivacyUpdate() {
  if (!detail.value || privacyDialog.running) return
  if (privacyDialog.reason.trim().length < 2) {
    privacyDialog.error = '请填写分级或恢复理由。'
    return
  }
  privacyDialog.running = true
  privacyDialog.error = ''
  try {
    const updated = await updatePhotoPrivacy(detail.value.id, {
      level: privacyDialog.level,
      reason: privacyDialog.reason.trim(),
    })
    replaceItem(updated)
    detail.value = updated
    privacyDialog.open = false
    message.success(
      updated.redacted_ready === false
        ? '已转为人像分层并隐藏匿名访问；脱敏图生成失败，请稍后重试'
        : privacyDialog.level === 'sensitive' ? '已转为人像分层' : '已恢复普通展示',
    )
  } catch (err) {
    privacyDialog.error = extractError(err, '隐私分级更新失败，请稍后重试')
  } finally {
    privacyDialog.running = false
  }
}

function replaceItem(updated: Photo) {
  const index = items.value.findIndex((p) => p.id === updated.id)
  if (index >= 0) items.value[index] = updated
}

function openBatch(decision: 'approve' | 'reject') {
  batchDialog.decision = decision
  batchDialog.ids = [...selectedIds.value]
  batchDialog.reason = ''
  batchDialog.error = ''
  batchDialog.open = true
}

async function runBatch() {
  if (batchDialog.running) return
  if (batchDialog.decision === 'reject' && !batchDialog.reason.trim()) {
    batchDialog.error = '驳回需要填写理由，便于上传者理解。'
    return
  }
  batchDialog.running = true
  batchDialog.error = ''
  try {
    let succeeded = 0
    let failed = 0
    for (let i = 0; i < batchDialog.ids.length; i += 50) {
      const response = await submitBatchDecision({
        photoIds: batchDialog.ids.slice(i, i + 50),
        decision: batchDialog.decision,
        reason: batchDialog.reason.trim() || undefined,
      })
      succeeded += response.succeeded
      failed += response.failed
    }
    const label = batchDialog.decision === 'approve' ? '通过' : '驳回'
    if (failed === 0) {
      message.success(`已批量${label} ${succeeded} 张`)
      batchDialog.open = false
      selectedIds.value = []
    } else {
      message.warning(`批量${label}：成功 ${succeeded} 张，失败 ${failed} 张（已有终判的会被跳过）`)
    }
    await refresh()
  } catch (err) {
    batchDialog.error = extractError(err, '批量终判失败，请稍后重试')
  } finally {
    batchDialog.running = false
  }
}

async function runBatchDelete() {
  if (deleteDialog.running || deleteDialog.confirm !== '删除') return
  deleteDialog.running = true
  try {
    const response = await batchDeletePhotos(selectedIds.value)
    message.success(`已删除 ${response.deleted_count} 张作品`)
    deleteDialog.open = false
    deleteDialog.confirm = ''
    selectedIds.value = []
    if (detail.value && !items.value.some((p) => p.id === detail.value!.id)) drawerOpen.value = false
    await refresh()
  } catch (err) {
    message.error(extractError(err, '批量删除失败'))
  } finally {
    deleteDialog.running = false
  }
}

async function deleteSingle() {
  if (!detail.value) return
  deleteDialog.confirm = ''
  selectedIds.value = [detail.value.id]
  drawerOpen.value = false
  deleteDialog.open = true
}

watch([statusFilter, seasonFilter], () => {
  selectedIds.value = []
  void refresh()
})

onMounted(() => {
  void refresh()
})
</script>