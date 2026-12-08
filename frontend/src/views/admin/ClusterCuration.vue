<template>
  <div class="clusters-page">
    <header class="clusters-head">
      <div>
        <p class="clusters-eyebrow">管理后台 · AI 策展</p>
        <h1 class="clusters-title">聚类策展</h1>
        <p class="clusters-desc">
          视觉向量把画面相似的作品聚成簇；AI 从簇里挑图、起标题、写引言，
          <strong>只出提案，管理员确认后才创建专题</strong>（默认草稿）。
          聚类结果由 <code>scripts/cluster_photos.py</code> 离线更新。
        </p>
      </div>
      <n-button secondary :loading="loading" @click="load">
        <template #icon><n-icon><ReloadOutline /></n-icon></template>
        刷新
      </n-button>
    </header>

    <n-alert v-if="error" type="error" :bordered="false">
      {{ error }}
      <template #action>
        <n-button size="tiny" quaternary @click="load">重试</n-button>
      </template>
    </n-alert>

    <n-empty
      v-if="!loading && !clusters.length"
      description="还没有聚类结果"
      class="clusters-empty"
    >
      <template #extra>
        <p class="clusters-muted">
          先回填向量（scripts/backfill_embeddings.py），再跑 scripts/cluster_photos.py。
        </p>
      </template>
    </n-empty>

    <div v-else class="clusters-grid">
      <article v-for="cluster in clusters" :key="cluster.cluster_id" class="cluster-card">
        <button type="button" class="cluster-covers" :aria-label="`浏览簇 ${cluster.cluster_id}`" @click="openCluster(cluster)">
          <template v-for="photo in cluster.covers.slice(0, 4)" :key="photo.id">
            <img
              v-if="thumbUrls[photo.id]"
              :src="thumbUrls[photo.id]"
              :alt="photo.title || ''"
              class="cluster-cover"
              loading="lazy"
            />
            <div v-else class="cluster-cover cluster-cover--pending" />
          </template>
        </button>
        <div class="cluster-card-body">
          <div class="cluster-card-meta">
            <strong>簇 {{ cluster.cluster_id }}</strong>
            <span>{{ cluster.size }} 张</span>
          </div>
          <div class="cluster-tags">
            <n-tag v-for="tag in cluster.top_tags" :key="tag" size="small" :bordered="false" round>
              {{ tag }}
            </n-tag>
          </div>
          <n-button size="small" secondary type="primary" @click="openCluster(cluster)">
            浏览 / AI 策展
          </n-button>
        </div>
      </article>
    </div>

    <!-- 簇内浏览抽屉 -->
    <n-drawer v-model:show="drawerOpen" :width="560" placement="right">
      <n-drawer-content :title="`簇 ${activeCluster?.cluster_id} · ${activeTotal} 张作品`" closable>
        <template #header-extra>
          <n-button
            size="small"
            type="primary"
            :loading="proposing"
            :disabled="!activeTotal"
            @click="generateProposal"
          >
            AI 生成专题提案
          </n-button>
        </template>
        <div v-if="memberLoading" class="clusters-muted">加载中…</div>
        <div v-else class="cluster-members">
          <figure v-for="photo in members" :key="photo.id" class="cluster-member">
            <img
              v-if="thumbUrls[photo.id]"
              :src="thumbUrls[photo.id]"
              :alt="photo.title || photo.filename"
              loading="lazy"
            />
            <div v-else class="cluster-member--pending" />
            <figcaption :title="photo.title || photo.filename">
              {{ photo.title || photo.filename }}
            </figcaption>
          </figure>
        </div>
        <n-button
          v-if="members.length < activeTotal"
          size="small"
          secondary
          :loading="memberLoadingMore"
          class="cluster-more"
          @click="loadMoreMembers"
        >
          加载更多（{{ members.length }} / {{ activeTotal }}）
        </n-button>
      </n-drawer-content>
    </n-drawer>

    <!-- 提案确认弹窗 -->
    <n-modal
      v-model:show="proposalOpen"
      preset="card"
      title="AI 专题提案 · 确认后创建"
      style="width: 640px; max-width: 94vw"
      :mask-closable="!creating"
    >
      <n-space vertical size="medium">
        <n-alert v-if="proposal?.note" type="warning" :bordered="false">{{ proposal.note }}</n-alert>
        <n-input v-model:value="draft.title" size="small" placeholder="专题标题">
          <template #prefix><span class="clusters-field-label">标题</span></template>
        </n-input>
        <n-input v-model:value="draft.subtitle" size="small" placeholder="副标题（一句氛围）">
          <template #prefix><span class="clusters-field-label">副标题</span></template>
        </n-input>
        <n-input v-model:value="draft.description" type="textarea" :rows="3" placeholder="简介（2–3 句）" />
        <div class="proposal-picks">
          <div v-for="(pick, index) in proposal?.picks || []" :key="pick.photo_id" class="proposal-pick">
            <span class="proposal-pick-index">{{ index + 1 }}</span>
            <img
              v-if="thumbUrls[pick.photo_id]"
              :src="thumbUrls[pick.photo_id]"
              :alt="pick.title || ''"
              class="proposal-pick-thumb"
            />
            <div class="proposal-pick-text">
              <strong>{{ pick.title || pick.photo_id.slice(0, 8) }}</strong>
              <span>{{ pick.reason }}</span>
            </div>
          </div>
        </div>
        <p class="clusters-muted">
          共 {{ proposal?.picks.length || 0 }} 张 · 候选 {{ proposal?.candidates || 0 }} 张 ·
          成本 ${{ (proposal?.cost_usd || 0).toFixed(4) }} · 耗时 {{ ((proposal?.latency_ms || 0) / 1000).toFixed(1) }}s
        </p>
        <n-alert v-if="createError" type="error" :bordered="false">{{ createError }}</n-alert>
      </n-space>
      <template #footer>
        <n-space justify="end">
          <n-button secondary :disabled="creating" @click="proposalOpen = false">取消</n-button>
          <n-button secondary type="primary" :loading="creating" @click="createCollection(false)">
            存为草稿
          </n-button>
          <n-button type="primary" :loading="creating" @click="createCollection(true)">
            创建并发布
          </n-button>
        </n-space>
      </template>
    </n-modal>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { ReloadOutline } from '@vicons/ionicons5'
import {
  fetchClusters,
  fetchClusterPhotos,
  requestClusterProposal,
  createClusterCollection,
  type ClusterSummary,
  type ClusterProposal,
} from '../../api/admin_clusters'
import { fetchAdminThumbUrl } from '../../api/admin_appeals'
import type { Photo } from '../../types/photo'
import '../../styles/admin-clusters.css'

const message = useMessage()

const clusters = ref<ClusterSummary[]>([])
const loading = ref(false)
const error = ref('')
const thumbUrls = reactive<Record<string, string>>({})

const drawerOpen = ref(false)
const activeCluster = ref<ClusterSummary | null>(null)
const members = ref<Photo[]>([])
const activeTotal = ref(0)
const memberLoading = ref(false)
const memberLoadingMore = ref(false)

const proposing = ref(false)
const proposalOpen = ref(false)
const proposal = ref<ClusterProposal | null>(null)
const draft = reactive({ title: '', subtitle: '', description: '' })
const creating = ref(false)
const createError = ref('')

function extractError(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  return fallback
}

async function loadThumbs(photos: { id: string; thumb_path?: string | null }[]) {
  await Promise.all(
    photos.map(async (photo) => {
      if (thumbUrls[photo.id]) return
      const url = await fetchAdminThumbUrl(photo.thumb_path ?? null)
      if (url) thumbUrls[photo.id] = url
    }),
  )
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const response = await fetchClusters()
    clusters.value = response.clusters
    void loadThumbs(response.clusters.flatMap((c) => c.covers))
  } catch (err) {
    error.value = extractError(err, '聚类列表加载失败')
  } finally {
    loading.value = false
  }
}

async function openCluster(cluster: ClusterSummary) {
  activeCluster.value = cluster
  drawerOpen.value = true
  members.value = []
  activeTotal.value = 0
  memberLoading.value = true
  try {
    const response = await fetchClusterPhotos(cluster.cluster_id, { limit: 48, offset: 0 })
    members.value = response.items
    activeTotal.value = response.total
    void loadThumbs(response.items)
  } catch (err) {
    message.error(extractError(err, '簇内作品加载失败'))
  } finally {
    memberLoading.value = false
  }
}

async function loadMoreMembers() {
  if (!activeCluster.value || memberLoadingMore.value) return
  memberLoadingMore.value = true
  try {
    const response = await fetchClusterPhotos(activeCluster.value.cluster_id, {
      limit: 48,
      offset: members.value.length,
    })
    members.value = [...members.value, ...response.items]
    void loadThumbs(response.items)
  } catch (err) {
    message.error(extractError(err, '加载更多失败'))
  } finally {
    memberLoadingMore.value = false
  }
}

async function generateProposal() {
  if (!activeCluster.value || proposing.value) return
  proposing.value = true
  try {
    const result = await requestClusterProposal(activeCluster.value.cluster_id)
    proposal.value = result
    draft.title = result.title
    draft.subtitle = result.subtitle || ''
    draft.description = result.description || ''
    void loadThumbs(result.picks.map((p) => ({ id: p.photo_id, thumb_path: p.thumb_url })))
    proposalOpen.value = true
  } catch (err) {
    message.error(extractError(err, 'AI 提案生成失败，请稍后重试'))
  } finally {
    proposing.value = false
  }
}

async function createCollection(publish: boolean) {
  if (!activeCluster.value || !proposal.value || creating.value) return
  if (!draft.title.trim()) {
    createError.value = '请填写专题标题'
    return
  }
  creating.value = true
  createError.value = ''
  try {
    const result = await createClusterCollection(activeCluster.value.cluster_id, {
      title: draft.title.trim(),
      subtitle: draft.subtitle.trim() || undefined,
      description: draft.description.trim() || undefined,
      photo_ids: proposal.value.picks.map((p) => p.photo_id),
      publish,
    })
    message.success(
      publish
        ? `专题「${result.title}」已发布（${result.photo_count} 张）`
        : `专题「${result.title}」已存为草稿（${result.photo_count} 张）`,
    )
    proposalOpen.value = false
    drawerOpen.value = false
  } catch (err) {
    createError.value = extractError(err, '创建专题失败')
  } finally {
    creating.value = false
  }
}

onMounted(() => {
  void load()
})
</script>