<template>
  <section class="work-comments" aria-labelledby="comments-heading">
    <header class="wc-head">
      <h2 id="comments-heading" class="wc-title">
        交流与评论 <span class="wc-count">{{ total }}</span>
      </h2>
    </header>

    <div v-if="auth.isAuthenticated" class="wc-composer">
      <div v-if="replyTarget" class="wc-reply-bar">
        <span>回复 {{ replyTarget.author.display_name }}</span>
        <button type="button" class="wc-link" @click="replyTarget = null">取消回复</button>
      </div>
      <textarea
        v-model="draft"
        class="wc-input"
        rows="3"
        maxlength="500"
        placeholder="写下你对这张作品的感受、构图夸夸或交流问题…"
        :disabled="submitting"
      />
      <div class="wc-composer-foot">
        <span class="wc-len">{{ draft.trim().length }} / 500</span>
        <button
          type="button"
          class="btn btn--primary wc-submit"
          :disabled="submitting || !draft.trim()"
          @click="submit"
        >
          {{ submitting ? '发送中…' : '发布评论' }}
        </button>
      </div>
    </div>
    <p v-else class="wc-login-hint">
      <RouterLink :to="{ path: '/login', query: { redirect: route.fullPath } }">登录后</RouterLink>即可发表评论、点赞和收藏作品。
    </p>

    <div v-if="loading" class="wc-state">正在加载评论…</div>
    <p v-else-if="!items.length" class="wc-state">还没有评论，来做第一个留言的人吧。</p>
    <ul v-else class="wc-list">
      <li
        v-for="item in items"
        :key="item.id"
        class="wc-item"
        :class="{ 'is-reply': Boolean(item.parent_id) }"
      >
        <div class="wc-meta">
          <RouterLink
            v-if="item.author.username"
            class="wc-author"
            :to="`/u/${item.author.username}`"
          >
            {{ item.author.display_name }}
          </RouterLink>
          <span v-else class="wc-author">{{ item.author.display_name }}</span>
          <span
            v-if="item.author.buct_verified"
            class="wc-badge"
            title="已通过北化校园邮箱认证"
          >
            ✓ 北化认证
          </span>
          <time class="wc-time">{{ formatTime(item.created_at) }}</time>
          <div class="wc-item-actions">
            <button
              v-if="auth.isAuthenticated"
              type="button"
              class="wc-link"
              @click="replyTarget = item"
            >
              回复
            </button>
            <button
              v-if="item.can_delete"
              type="button"
              class="wc-link wc-link--danger"
              @click="remove(item)"
            >
              删除
            </button>
          </div>
        </div>
        <p class="wc-content">{{ item.content }}</p>
      </li>
    </ul>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useMessage } from 'naive-ui'
import { useAuthStore } from '../../stores/auth'
import {
  deletePhotoComment,
  fetchPhotoComments,
  postPhotoComment,
  type PhotoComment,
} from '../../api/community'

const props = defineProps<{ workId: string }>()
const route = useRoute()
const auth = useAuthStore()
const message = useMessage()

const items = ref<PhotoComment[]>([])
const total = ref(0)
const loading = ref(false)
const submitting = ref(false)
const draft = ref('')
const replyTarget = ref<PhotoComment | null>(null)

function formatTime(raw: string): string {
  const normalized = /[zZ]|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : `${raw}Z`
  const d = new Date(normalized)
  if (Number.isNaN(d.getTime())) return raw
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

async function load(id: string) {
  if (!id) return
  loading.value = true
  try {
    const res = await fetchPhotoComments(id)
    if (props.workId !== id) return
    items.value = res.items
    total.value = res.total
  } catch {
    // 评论加载失败不阻塞主详情页
  } finally {
    loading.value = false
  }
}

async function submit() {
  const text = draft.value.trim()
  if (!text || submitting.value) return
  submitting.value = true
  try {
    const created = await postPhotoComment(props.workId, text, replyTarget.value?.id || null)
    items.value = [...items.value, created]
    total.value += 1
    draft.value = ''
    replyTarget.value = null
    message.success('评论已发布')
  } catch (err: any) {
    message.error(err?.response?.data?.detail || '发布评论失败')
  } finally {
    submitting.value = false
  }
}

async function remove(item: PhotoComment) {
  try {
    await deletePhotoComment(props.workId, item.id)
    items.value = items.value.filter((c) => c.id !== item.id)
    total.value = Math.max(0, total.value - 1)
    message.success('评论已删除')
  } catch (err: any) {
    message.error(err?.response?.data?.detail || '删除失败')
  }
}

watch(
  () => props.workId,
  (id) => {
    replyTarget.value = null
    draft.value = ''
    void load(id)
  },
  { immediate: true },
)
</script>

<style scoped>
.work-comments {
  margin-top: 28px;
  padding: 20px 22px;
  border-radius: var(--r-card, 20px);
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
  box-shadow: var(--shadow-soft, 0 6px 24px rgba(201, 58, 99, 0.08));
}

.wc-head {
  margin-bottom: 14px;
}

.wc-title {
  margin: 0;
  font-size: 17px;
  color: var(--ink, #4a2b35);
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.wc-count {
  padding: 1px 9px;
  border-radius: 999px;
  background: var(--sakura-wash, #ffe9f0);
  color: var(--sakura-deep, #c93a63);
  font-size: 12px;
}

.wc-reply-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
  font-size: 12px;
  color: var(--muted, #63474f);
}

.wc-input {
  width: 100%;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--line, #f3dde5);
  background: var(--ground, #fff6f9);
  color: var(--ink, #4a2b35);
  font: inherit;
  font-size: 14px;
  resize: vertical;
  box-sizing: border-box;
}

.wc-input:focus {
  outline: 2px solid rgba(201, 58, 99, 0.28);
  border-color: var(--sakura-deep, #c93a63);
}

.wc-composer-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 8px;
}

.wc-len {
  font-size: 12px;
  color: var(--muted, #63474f);
}

.wc-submit {
  padding: 6px 18px;
  font-size: 13px;
}

.wc-login-hint {
  margin: 0 0 12px;
  font-size: 13px;
  color: var(--muted, #63474f);
}

.wc-login-hint a {
  color: var(--sakura-deep, #c93a63);
  font-weight: 600;
}

.wc-state {
  margin: 14px 0 4px;
  font-size: 13px;
  color: var(--muted, #63474f);
}

.wc-list {
  list-style: none;
  margin: 16px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.wc-item {
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--ground, #fff6f9);
}

.wc-item.is-reply {
  margin-left: 22px;
  border-left: 3px solid var(--sakura-pale, #ffd7e4);
}

.wc-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.wc-author {
  font-weight: 700;
  color: var(--ink, #4a2b35);
  text-decoration: none;
}

.wc-author:hover {
  color: var(--sakura-deep, #c93a63);
}

.wc-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  color: var(--sakura-deep, #c93a63);
  background: var(--sakura-pale, #fde4ed);
}

.wc-time {
  color: var(--muted, #63474f);
}

.wc-item-actions {
  margin-left: auto;
  display: inline-flex;
  gap: 10px;
}

.wc-link {
  border: none;
  background: transparent;
  color: var(--sakura-deep, #c93a63);
  font-size: 12px;
  cursor: pointer;
  padding: 0;
}

.wc-link--danger {
  color: #a63d40;
}

.wc-content {
  margin: 6px 0 0;
  font-size: 14px;
  line-height: 1.65;
  color: var(--ink, #4a2b35);
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
