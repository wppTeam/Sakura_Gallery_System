<template>
  <article class="photo-card" :class="[`photo-card--${variant}`, { 'is-aigc': photo.aigc }]">
    <div class="thumb-wrap" :class="{ 'is-ready': loaded, 'is-broken': broken }">
      <div
        class="thumb media-ph"
        :class="{ 'has-lqip': Boolean(photo.lqip || photo.lqipColor) }"
        :style="thumbStyle"
      >
        <RouterLink
          v-if="!broken"
          class="thumb-link"
          :to="`/photo/${photo.id}`"
          :aria-label="`查看作品：${photo.title}`"
        >
          <picture class="thumb-picture">
            <!-- 响应式图：WebP 优先，JPEG 兜底；无变体时退回 thumbUrl 单图 -->
            <source
              v-if="webpSrcset"
              type="image/webp"
              :srcset="webpSrcset"
              :sizes="SRC_SIZES"
            />
            <img
              class="thumb-img"
              :src="photo.thumbUrl"
              :srcset="jpegSrcset || undefined"
              :sizes="jpegSrcset ? SRC_SIZES : undefined"
              :alt="imgAlt"
              :width="photo.width || undefined"
              :height="photo.height || undefined"
              :loading="eager ? 'eager' : 'lazy'"
              :fetchpriority="eager ? 'high' : 'auto'"
              decoding="async"
              @load="loaded = true"
              @error="broken = true"
            />
          </picture>
        </RouterLink>
        <div v-else class="thumb-fallback">
          <svg width="34" height="34" viewBox="0 0 64 64" fill="none" aria-hidden="true">
            <circle cx="32" cy="32" r="30" fill="var(--sakura-pale)" />
            <path d="M0 -3.2c5.6 -6.2 6.2 -12.2 0 -15.4-6.2 3.2-5.6 9.2 0 15.4Z" transform="translate(32 32) rotate(0)" fill="var(--sakura)" opacity="0.6" />
            <path d="M0 -3.2c5.6 -6.2 6.2 -12.2 0 -15.4-6.2 3.2-5.6 9.2 0 15.4Z" transform="translate(32 32) rotate(144)" fill="var(--sakura)" opacity="0.6" />
            <path d="M0 -3.2c5.6 -6.2 6.2 -12.2 0 -15.4-6.2 3.2-5.6 9.2 0 15.4Z" transform="translate(32 32) rotate(288)" fill="var(--sakura)" opacity="0.6" />
            <circle cx="32" cy="32" r="3" fill="var(--sakura-deep)" />
          </svg>
          <span>图片加载失败</span>
          <RouterLink class="fallback-link" :to="`/photo/${photo.id}`">去详情页</RouterLink>
        </div>

        <div v-if="photo.aigc || photo.privacyLevel === 'sensitive'" class="badge-stack">
          <span v-if="photo.aigc" class="aigc-badge">{{ photo.aigcLabel || 'AI 生成' }}</span>
          <span v-if="photo.aigcSourceWorkId" class="remix-badge">实景二创</span>
          <span
            v-if="photo.privacyLevel === 'sensitive'"
            class="privacy-badge"
            :title="photo.isRedacted ? '人像作品默认隐藏，当前展示的是脱敏图' : '人像作品：你看到的是原图'"
          >
            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M12 4.5a7.5 7.5 0 0 0-7.5 7.5 7.5 7.5 0 0 0 15 0A7.5 7.5 0 0 0 12 4.5Z" stroke="currentColor" stroke-width="1.8" />
              <path d="M9 14v1.5M15 14v1.5M8.5 9.5h7" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
            </svg>
            {{ photo.isRedacted ? '人像 · 已脱敏' : '人像' }}
          </span>
        </div>

        <div class="shade" aria-hidden="true" />

        <span v-if="showAuthor" class="author-chip">
          <span class="author-avatar" aria-hidden="true">{{ authorInitial }}</span>
          <span class="author-name">{{ authorName }}</span>
        </span>

        <div class="card-actions">
          <button
            type="button"
            class="card-act card-act--like"
            :class="{ 'is-liked': liked }"
            :disabled="likePending"
            :aria-label="liked ? `取消点赞：${photo.title}` : `点赞作品：${photo.title}`"
            @click.stop.prevent="toggleQuickLike"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" :fill="liked ? 'currentColor' : 'none'" aria-hidden="true">
              <path d="M12 20.4s-7.4-4.7-9.5-9C.9 8.2 2.8 4.6 6.4 4.6c2 0 3.6 1 4.6 2.4 1-1.4 2.6-2.4 4.6-2.4 3.6 0 5.5 3.6 3.9 6.8-2.1 4.3-9.5 9-9.5 9Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            </svg>
          </button>
          <a
            v-if="photo.canViewOriginal"
            class="card-act"
            :href="photo.downloadUrl"
            download
            :aria-label="`下载作品：${photo.title}`"
            @click.stop
          >
            <svg width="17" height="17" viewBox="0 0 20 20" fill="none" aria-hidden="true">
              <path d="M10 3v9m0 0 3.4-3.4M10 12 6.6 8.6M4 15.2h12" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
          </a>
        </div>
      </div>
    </div>

    <div v-if="showCaption" class="meta">
      <h3 class="title">
        <RouterLink :to="`/photo/${photo.id}`" class="title-link">{{ photo.title }}</RouterLink>
      </h3>
      <p class="sub">
        <span v-if="seasonMeta" class="season-tag" :class="`season-tag--${seasonMeta.key}`">
          {{ seasonMeta.label }}
        </span>
        <span v-if="seasonMeta && placeText" class="sep" aria-hidden="true">·</span>
        <span v-if="placeText" class="place">{{ placeText }}</span>
        <span v-if="displayLikesCount > 0" class="card-likes" :class="{ 'is-liked': liked }" aria-label="点赞数">
          ♥ {{ displayLikesCount }}
        </span>
      </p>
    </div>

    <section
      v-if="showAigcMeta && photo.aigc"
      class="aigc-meta"
      :aria-label="`${photo.title} 的 AI 生成信息`"
    >
      <p class="aigc-model" :title="aigcModelText">
        <span class="aigc-model-label">模型</span>
        <span class="aigc-model-value">{{ aigcModelText }}</span>
      </p>
      <p v-if="photo.aigcPrompt" class="aigc-prompt" :title="photo.aigcPrompt">
        {{ photo.aigcPrompt }}
      </p>
      <p v-else class="aigc-prompt aigc-prompt--private">作者未公开提示词</p>
      <div class="aigc-card-actions">
        <button
          v-if="photo.aigcPrompt"
          type="button"
          class="aigc-copy"
          :class="{ 'is-copied': copyState === 'copied' }"
          :disabled="copyState === 'copying'"
          :aria-label="`复制《${photo.title}》的公开提示词`"
          @click="copyPublicPrompt"
        >
          {{ copyButtonText }}
        </button>
        <RouterLink
          class="aigc-create"
          :to="photo.aigcPrompt ? `/create?from=${encodeURIComponent(photo.id)}` : '/create'"
        >
          {{ photo.aigcPrompt ? '做同款' : '去创作工坊' }} <span aria-hidden="true">→</span>
        </RouterLink>
      </div>
      <span class="sr-only" role="status" aria-live="polite">{{ copyAnnouncement }}</span>
    </section>
  </article>
</template>

<script setup lang="ts">
import { resolveAuthorName, resolveAuthorInitial } from '../../utils/author'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { buildSrcset, type PublicPhoto } from '../../api/public'
import { likePhoto, unlikePhoto } from '../../api/community'
import { seasonKicker } from '../../constants/public'
import { useAuthStore } from '../../stores/auth'

const props = withDefaults(
  defineProps<{
    photo: PublicPhoto
    showCaption?: boolean
    showAuthor?: boolean
    showAigcMeta?: boolean
    eager?: boolean
    variant?: 'default' | 'compact'
  }>(),
  {
    showCaption: true,
    showAuthor: true,
    showAigcMeta: false,
    eager: false,
    variant: 'default',
  },
)

const loaded = ref(false)
const broken = ref(false)
const router = useRouter()
const auth = useAuthStore()
const liked = ref(false)
const likePending = ref(false)
const localLikesCount = ref<number | null>(null)
const displayLikesCount = computed(() => localLikesCount.value ?? props.photo.likesCount ?? 0)

watch(
  () => props.photo.id,
  () => {
    liked.value = false
    localLikesCount.value = null
  },
)

async function toggleQuickLike() {
  if (likePending.value) return
  if (!auth.isAuthenticated) {
    void router.push({ path: '/login', query: { redirect: `/photo/${props.photo.id}` } })
    return
  }
  likePending.value = true
  try {
    const res = liked.value ? await unlikePhoto(props.photo.id) : await likePhoto(props.photo.id)
    liked.value = res.liked
    localLikesCount.value = res.likes_count
  } catch {
    // 静默回退
  } finally {
    likePending.value = false
  }
}

/**
 * 瀑布流列宽近似值：Explore 最多 5 列 / 首页 3 列。
 * 卡片级最高选用 640w 档位，防止 1440px 2× Retina 屏因 24vw=690px 跳级拉取 1080w（省 40-60% 流量）。
 */
const SRC_SIZES = '(max-width: 640px) 50vw, (max-width: 960px) 46vw, (max-width: 1280px) 33vw, 24vw'
const cardVariants = computed(() => {
  const capped = props.photo.variants.filter((v) => v.size <= 640)
  return capped.length ? capped : props.photo.variants
})
const webpSrcset = computed(() => buildSrcset(cardVariants.value, 'webp'))
const jpegSrcset = computed(() => buildSrcset(cardVariants.value, 'jpeg'))

const thumbStyle = computed(() => {
  const style: Record<string, string> = { aspectRatio: String(props.photo.aspectRatio) }
  if (loaded.value) {
    // 锐利图片加载完成后撤掉模糊 LQIP 背景，避免超宽/超长图 letterbox 周围永久露糊边
    style.backgroundImage = 'none'
    if (props.photo.lqipColor) style.backgroundColor = props.photo.lqipColor
  } else if (props.photo.lqip) {
    style.backgroundImage = `url("${props.photo.lqip}")`
  } else if (props.photo.lqipColor) {
    // 没有 LQIP 小图时至少用主色占位，避免露出渐变纹理
    style.backgroundImage = 'none'
    style.backgroundColor = props.photo.lqipColor
  }
  return style
})

const seasonMeta = computed(() => seasonKicker(props.photo.season))
const placeText = computed(() => props.photo.place || props.photo.campus || '')
const authorName = computed(() => resolveAuthorName(props.photo))
const authorInitial = computed(() => resolveAuthorInitial(props.photo))
const aigcModelText = computed(() =>
  [props.photo.aigcModel || '模型未标注', props.photo.aigcProvider].filter(Boolean).join(' · '),
)

type CopyState = 'idle' | 'copying' | 'copied' | 'failed'
const copyState = ref<CopyState>('idle')
const copyButtonText = computed(() => ({
  idle: '复制公开提示词',
  copying: '复制中…',
  copied: '已复制',
  failed: '复制失败，重试',
})[copyState.value])
const copyAnnouncement = computed(() => {
  if (copyState.value === 'copied') return '公开提示词已复制'
  if (copyState.value === 'failed') return '复制失败，请重试或进入详情页手动复制'
  return ''
})
let copyResetTimer: number | undefined

async function writeClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // 剪贴板权限被拒绝时尝试兼容路径
  }
  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  try {
    textarea.select()
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    textarea.remove()
  }
}

async function copyPublicPrompt() {
  const prompt = props.photo.aigcPrompt
  if (!prompt || copyState.value === 'copying') return
  if (copyResetTimer !== undefined) window.clearTimeout(copyResetTimer)
  copyState.value = 'copying'
  copyState.value = (await writeClipboard(prompt)) ? 'copied' : 'failed'
  copyResetTimer = window.setTimeout(() => {
    copyState.value = 'idle'
    copyResetTimer = undefined
  }, 2200)
}

onBeforeUnmount(() => {
  if (copyResetTimer !== undefined) window.clearTimeout(copyResetTimer)
})

/** 读屏用：作品标题 + 作者，不重复装饰性信息 */
const imgAlt = computed(() =>
  `${props.photo.title} · ${authorName.value}`,
)
</script>

<style scoped>
.photo-card {
  position: relative;
  min-width: 0;
}

.thumb-wrap {
  position: relative;
  border-radius: var(--r-photo);
  transition: box-shadow var(--dur) var(--ease-out);
}

.photo-card:hover .thumb-wrap {
  box-shadow: var(--shadow-lift);
}

.thumb {
  position: relative;
  overflow: hidden;
  width: 100%;
  border-radius: var(--r-photo);
  background-color: var(--sakura-mist);
  /* LQIP 是 20px 级小图：必须 cover + 不重复，否则慢网下会平铺成圆点花纹 */
  background-repeat: no-repeat;
  background-position: center;
  background-size: cover;
}

/* 有 LQIP 时不再叠白色脉冲，让用户看到模糊预览而不是一块白 */
.thumb.has-lqip::after {
  display: none;
}

.thumb-link {
  position: absolute;
  inset: 0;
  display: block;
  z-index: 1;
}

/* 图片容器 overflow:hidden 会裁掉外描边，焦点态改用内描边兜底（键盘可达性） */
.thumb-link:focus-visible {
  outline: none;
  box-shadow: inset 0 0 0 3px var(--sakura-deep), inset 0 0 0 5px rgba(255, 255, 255, 0.9);
}

.card-act:focus-visible {
  outline: none;
  box-shadow: 0 0 0 3px rgba(255, 255, 255, 0.95), 0 0 0 5px var(--sakura-deep);
}

.thumb-picture {
  display: block;
  width: 100%;
  height: 100%;
}

.thumb-img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain; /* 容器比例受 clamp 限制时也不裁切原图 */
  opacity: 0;
  transform: scale(1.02);
  transition: opacity 420ms var(--ease-out), transform 420ms var(--ease-out);
}

.is-ready .thumb-img {
  opacity: 1;
  transform: scale(1);
}

.photo-card:hover .thumb-img,
.photo-card:focus-within .thumb-img {
  transform: scale(1.015);
  transition: opacity 420ms var(--ease-out), transform 180ms var(--ease-out);
}

.thumb.media-ph::after {
  transition: opacity var(--dur-slow) var(--ease-out);
}

.is-ready .thumb.media-ph::after,
.is-broken .thumb.media-ph::after {
  animation: none;
  opacity: 0;
}

.thumb-fallback {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 100%;
  min-height: 160px;
  color: var(--muted);
  font-size: var(--fs-xs);
}

.fallback-link {
  color: var(--sakura-deep);
  font-size: var(--fs-xs);
  text-decoration: underline;
  text-underline-offset: 3px;
}

/* 角标栈：AI 生成（法定显式标识）与人像脱敏角标并列时不互相挤压 */
.badge-stack {
  position: absolute;
  top: 10px;
  left: 10px;
  z-index: 2;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  max-width: calc(100% - 20px);
  pointer-events: none;
}

.aigc-badge,
.privacy-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 24px;
  padding: 0 9px;
  border-radius: var(--r-pill);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  white-space: nowrap;
  box-shadow: 0 2px 8px rgba(74, 43, 53, 0.18);
}

/* 法定显式标识：纯白底 + 深墨字（对比度约 12:1），不依赖模糊，任何图片上都可读 */
.aigc-badge {
  border: 1px solid rgba(74, 43, 53, 0.1);
  background: var(--surface, #fff);
  color: var(--ink, #4a2b35);
}

/* 人像脱敏角标：深樱底 + 白字（对比度约 5.2:1），与 AI 角标一眼可分 */
.privacy-badge {
  border: 1px solid rgba(74, 43, 53, 0.14);
  background: var(--sakura-deep, #c93a63);
  color: var(--on-accent, #fff);
}

.shade {
  position: absolute;
  inset: 0;
  z-index: 1;
  background: linear-gradient(
    180deg,
    rgba(74, 43, 53, 0) 46%,
    rgba(74, 43, 53, 0.34) 100%
  );
  opacity: 0;
  transition: opacity var(--dur) var(--ease-out);
  pointer-events: none;
}

.card-actions {
  position: absolute;
  top: 10px;
  right: 10px;
  z-index: 3;
  display: flex;
  gap: 6px;
  opacity: 0;
  transform: translateY(6px);
  transition: opacity 180ms var(--ease-out), transform 180ms var(--ease-out);
  pointer-events: none;
}

.card-act {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.94);
  color: var(--ink);
  box-shadow: 0 4px 12px rgba(74, 43, 53, 0.14);
  backdrop-filter: blur(4px);
  transition: background-color var(--dur-fast) var(--ease-out), color var(--dur-fast) var(--ease-out);
}

.card-act:hover {
  background: var(--sakura-deep);
  color: var(--on-accent);
}

.author-chip {
  position: absolute;
  left: 10px;
  bottom: 10px;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  max-width: calc(100% - 20px);
  padding: 3px 10px 3px 3px;
  border-radius: var(--r-pill);
  background: rgba(255, 255, 255, 0.92);
  color: var(--ink);
  font-size: var(--fs-xs);
  opacity: 0;
  transform: translateY(4px);
  transition: opacity var(--dur) var(--ease-out), transform var(--dur) var(--ease-out);
  backdrop-filter: blur(4px);
}

.author-avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--sakura-pale);
  color: var(--sakura-deep);
  font-family: var(--font);
  font-size: 12px;
  font-weight: 700;
}

.author-name {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.photo-card:hover .shade,
.photo-card:focus-within .shade {
  opacity: 1;
}

.photo-card:hover .card-actions,
.photo-card:focus-within .card-actions {
  opacity: 1;
  transform: translateY(0);
  pointer-events: auto;
}

.photo-card:hover .author-chip,
.photo-card:focus-within .author-chip {
  opacity: 1;
  transform: translateY(0);
}

/* 触屏没有 hover：作者常显，下载按钮收起（详情页仍可下载），减少噪声 */
@media (hover: none) {
  .author-chip {
    opacity: 1;
    transform: none;
  }

  .card-actions {
    display: none;
  }
}

/* ---------- 说明文字 ---------- */
.meta {
  padding: 10px 4px 0;
}

.title {
  overflow: hidden;
  color: var(--ink);
  font-family: var(--font);
  font-size: var(--fs-14);
  font-weight: 500;
  letter-spacing: 0;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.title-link:hover {
  color: var(--sakura-deep);
}

.sub {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 5px;
  overflow: hidden;
  color: var(--faint);
  font-size: var(--fs-xs);
  line-height: 1.4;
  white-space: nowrap;
}

.season-tag {
  flex-shrink: 0;
  padding: 1px 7px;
  border-radius: var(--r-pill);
  color: var(--ink);
  font-size: 11px;
}

.season-tag--spring {
  background: var(--spring-pale);
}

.season-tag--summer {
  background: var(--summer-pale);
}

.season-tag--autumn {
  background: var(--autumn-pale);
}

.season-tag--winter {
  background: var(--winter-pale);
}

.sep {
  opacity: 0.7;
}

.place {
  overflow: hidden;
  text-overflow: ellipsis;
}

.card-likes {
  margin-left: auto;
  flex-shrink: 0;
  color: var(--faint);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.card-likes.is-liked {
  color: var(--sakura-deep);
  font-weight: 600;
}

.remix-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: var(--r-pill);
  background: rgba(33, 107, 81, 0.86);
  color: #fff;
  font-size: 10.5px;
  font-weight: 600;
  backdrop-filter: blur(6px);
}

.card-act--like.is-liked {
  color: var(--sakura-deep);
  background: rgba(255, 240, 245, 0.96);
}

/* ---------- AIGC 频道附加信息（普通卡片默认不渲染） ---------- */
.aigc-meta {
  margin-top: 10px;
  padding: 11px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
}

.aigc-model {
  display: flex;
  align-items: baseline;
  gap: 7px;
  min-width: 0;
  color: var(--muted);
  font-size: var(--fs-xs);
  line-height: 1.5;
}

.aigc-model-label {
  flex: none;
  color: var(--faint);
}

.aigc-model-value {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.aigc-prompt {
  display: -webkit-box;
  margin-top: 7px;
  overflow: hidden;
  color: var(--muted);
  font-size: var(--fs-xs);
  line-height: 1.65;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
}

.aigc-prompt--private {
  color: var(--faint);
  -webkit-line-clamp: 1;
  line-clamp: 1;
}

.aigc-card-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 14px;
  margin-top: 9px;
}

.aigc-copy {
  min-height: 32px;
  padding: 0 12px;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-pill);
  background: var(--sakura-wash);
  color: var(--sakura-deep);
  font-size: var(--fs-xs);
  font-weight: 600;
}

.aigc-copy:hover:not(:disabled) {
  border-color: var(--sakura);
  background: var(--sakura-pale);
}

.aigc-copy.is-copied {
  border-color: var(--summer);
  color: var(--summer);
}

.aigc-copy:disabled {
  cursor: wait;
  opacity: 0.7;
}

.aigc-create {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  color: var(--sakura-deep);
  font-size: var(--fs-xs);
  font-weight: 600;
}

.aigc-create:hover {
  text-decoration: underline;
  text-underline-offset: 3px;
}

@media (pointer: coarse) {
  .aigc-copy,
  .aigc-create {
    min-height: 44px;
  }
}

.photo-card--compact .meta {
  padding-top: 8px;
}

.photo-card--compact .title {
  font-size: 13px;
}

.photo-card--compact .sub {
  margin-top: 3px;
  font-size: 11px;
}
</style>
