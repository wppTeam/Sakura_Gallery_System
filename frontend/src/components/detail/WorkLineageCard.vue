<template>
  <section v-if="shouldRender" class="lineage-card" aria-labelledby="lineage-heading">
    <div class="ln-head">
      <div>
        <span class="ln-badge">创意衍生 · Remix</span>
        <h2 id="lineage-heading" class="ln-title">原作与 AI 二创谱系</h2>
      </div>
      <div v-if="lineage?.allows_remix" class="ln-head-actions">
        <button
          type="button"
          class="ln-remix-btn"
          @click="onRemixClick"
        >
          ✨ 快速 AI 二创
        </button>
        <RouterLink
          class="ln-studio-link"
          :to="`/create?remix=${encodeURIComponent(workId)}`"
        >
          在工坊中深度二创 →
        </RouterLink>
      </div>
    </div>

    <div v-if="lineage?.source_work" class="ln-source">
      <span class="ln-sub">灵感源自原作</span>
      <RouterLink :to="`/photo/${lineage.source_work.id}`" class="ln-work-row">
        <img :src="resolveThumb(lineage.source_work.thumb_url)" :alt="lineage.source_work.title" loading="lazy" />
        <div class="ln-work-info">
          <strong>{{ lineage.source_work.title }}</strong>
          <span>by {{ lineage.source_work.author }} · {{ lineage.source_work.license || 'CC' }}</span>
        </div>
        <span class="ln-go">查看原作 →</span>
      </RouterLink>
    </div>

    <div v-if="lineage?.remixes?.length" class="ln-remixes">
      <span class="ln-sub">由此衍生的 AI 二创（{{ lineage.remixes.length }}）</span>
      <div class="ln-grid">
        <RouterLink
          v-for="item in lineage.remixes"
          :key="item.id"
          :to="`/photo/${item.id}`"
          class="ln-tile"
        >
          <img :src="resolveThumb(item.thumb_url)" :alt="item.title" loading="lazy" />
          <div class="ln-tile-meta">
            <strong>{{ item.title }}</strong>
            <span>{{ item.author }} · {{ item.likes_count }} 赞</span>
          </div>
        </RouterLink>
      </div>
    </div>

    <p v-else-if="lineage?.allows_remix" class="ln-empty">
      本作品采用开源许可协议，欢迎在保留原作者署名的前提下点击右上角发起第一件校园 AI 二创！
    </p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useMessage } from 'naive-ui'
import { fetchPhotoLineage, type PhotoLineage } from '../../api/aigc'
import { getImageUrl } from '../../utils/format'
import { useAuthStore } from '../../stores/auth'

const props = defineProps<{ workId: string }>()
const emit = defineEmits<{ 'open-remix': [] }>()

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const message = useMessage()

const lineage = ref<PhotoLineage | null>(null)

const shouldRender = computed(
  () =>
    Boolean(
      lineage.value &&
        (lineage.value.allows_remix ||
          lineage.value.source_work ||
          lineage.value.remixes.length > 0),
    ),
)

function resolveThumb(url: string): string {
  if (!url) return ''
  if (/^(https?:)?\/\//.test(url)) return url
  return getImageUrl(url)
}

function onRemixClick() {
  if (!auth.isAuthenticated) {
    message.info('登录后即可发起校园 AI 二创')
    void router.push({ path: '/login', query: { redirect: route.fullPath } })
    return
  }
  emit('open-remix')
}

async function load(id: string) {
  if (!id) return
  lineage.value = null
  try {
    const res = await fetchPhotoLineage(id)
    if (props.workId === id) lineage.value = res
  } catch {
    // 静默忽略
  }
}

watch(
  () => props.workId,
  (id) => {
    void load(id)
  },
  { immediate: true },
)
</script>

<style scoped>
.lineage-card {
  margin: 18px 0 12px;
  padding: 18px 22px;
  border-radius: var(--r-card, 16px);
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
}

.ln-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.ln-badge {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  color: var(--sakura-deep, #c93a63);
  background: var(--sakura-pale, #fde4ed);
  margin-bottom: 4px;
}

.ln-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--ink, #4a2b35);
}

.ln-head-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
}

.ln-remix-btn {
  padding: 7px 14px;
  border-radius: 999px;
  border: 1px solid var(--sakura-deep, #c93a63);
  background: var(--sakura-mist, #fff6f9);
  color: var(--sakura-deep, #c93a63);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.ln-studio-link {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--sakura-deep, #c93a63);
  text-decoration: none;
}

.ln-studio-link:hover {
  text-decoration: underline;
  text-underline-offset: 3px;
}

.ln-remix-btn:hover {
  background: var(--sakura-deep, #c93a63);
  color: #fff;
}

.ln-sub {
  display: block;
  margin: 14px 0 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--muted, #8e6c77);
}

.ln-work-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--line, #f3dde5);
  background: var(--sakura-mist, #fff6f9);
  text-decoration: none;
  color: var(--ink, #4a2b35);
}

.ln-work-row img {
  width: 64px;
  height: 48px;
  object-fit: cover;
  border-radius: 8px;
}

.ln-work-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.ln-work-info strong {
  font-size: 14px;
}

.ln-work-info span,
.ln-go {
  font-size: 12px;
  color: var(--muted, #8e6c77);
}

.ln-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  gap: 12px;
}

.ln-tile {
  display: flex;
  flex-direction: column;
  border-radius: 12px;
  overflow: hidden;
  border: 1px solid var(--line, #f3dde5);
  text-decoration: none;
  color: var(--ink, #4a2b35);
}

.ln-tile img {
  width: 100%;
  height: 112px;
  object-fit: cover;
}

.ln-tile-meta {
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.ln-tile-meta strong {
  font-size: 13px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ln-tile-meta span {
  font-size: 11px;
  color: var(--muted, #8e6c77);
}

.ln-empty {
  margin: 12px 0 0;
  font-size: 13px;
  color: var(--muted, #8e6c77);
}
</style>
