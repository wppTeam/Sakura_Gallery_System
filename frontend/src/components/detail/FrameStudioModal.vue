<template>
  <n-modal
    :show="show"
    preset="card"
    title="摄影边框 · 北化电子明信片生成器"
    style="width: min(860px, 95vw)"
    @update:show="$emit('update:show', $event)"
  >
    <div class="fs-layout">
      <div class="fs-preview">
        <canvas ref="canvasRef" class="fs-canvas" />
        <p v-if="rendering" class="fs-hint">正在浏览器本地离屏合成…</p>
        <p v-else-if="loadError" class="fs-error">{{ loadError }}</p>
      </div>

      <div class="fs-controls">
        <button class="btn btn--ghost" type="button" @click="studio = true">切换至宣传图工坊</button>
        <div class="fs-group">
          <span class="fs-label">画框风格</span>
          <div class="fs-presets">
            <button
              v-for="p in PRESETS"
              :key="p.key"
              type="button"
              class="fs-preset"
              :class="{ 'is-active': preset === p.key }"
              @click="preset = p.key"
            >
              <strong>{{ p.name }}</strong>
              <span>{{ p.desc }}</span>
            </button>
          </div>
        </div>

        <div class="fs-group fs-toggles">
          <label class="fs-check">
            <input v-model="showExif" type="checkbox" />
            <span>展示拍摄参数（EXIF）</span>
          </label>
          <label class="fs-check">
            <input v-model="showLicense" type="checkbox" />
            <span>展示署名与授权协议</span>
          </label>
          <label class="fs-check">
            <input v-model="showPalette" type="checkbox" />
            <span>附带 5 色灵感色点</span>
          </label>
        </div>

        <p class="fs-note">
          浏览器本地合成，所有预设均保留完整构图。
        </p>

        <div class="fs-actions">
          <button
            type="button"
            class="btn btn--primary"
            :disabled="rendering || Boolean(loadError)"
            @click="exportImage('image/jpeg', 'jpg')"
          >
            导出高清 JPEG
          </button>
          <button
            type="button"
            class="btn btn--ghost"
            :disabled="rendering || Boolean(loadError)"
            @click="exportImage('image/png', 'png')"
          >
            导出无损 PNG
          </button>
        </div>
      </div>
    </div>
  </n-modal>
  <ShareStudioModal v-if="show && studio" :key="detail.id" :target="photoTarget(detail)" @close="studio = false" />
</template>

<script setup lang="ts">
import { labelCanvas, readPublic, verifiedAssets, type CanvasLabel } from '../../share/assets'
import { photoTarget } from '../../share/templates'
import { downloadBlob, canvasBlob } from '../../share/links'
import ShareStudioModal from '../share/ShareStudioModal.vue'
import { nextTick, ref, watch } from 'vue'
import { NModal, useMessage } from 'naive-ui'
import type { WorkDetail } from './workDetail'

type FramePreset = 'leica' | 'film' | 'sakura' | 'wallpaper'

const PRESETS: Array<{ key: FramePreset; name: string; desc: string }> = [
  { key: 'leica', name: '经典白框', desc: '摄影展级纯白留白 + 参数栏' },
  { key: 'film', name: '暗室胶片', desc: '深炭黑画框 + 暖金参数' },
  { key: 'sakura', name: '樱花明信片', desc: '视觉百花柔和樱粉底 + 色点' },
  { key: 'wallpaper', name: '16:9 壁纸', desc: '桌面横屏壁纸 + 右下署名角标' },
]

const props = defineProps<{
  show: boolean
  detail: WorkDetail
}>()

defineEmits<{ (event: 'update:show', value: boolean): void }>()

const message = useMessage()
const canvasRef = ref<HTMLCanvasElement | null>(null)
const preset = ref<FramePreset>('sakura')
const showExif = ref(true)
const showLicense = ref(true)
const showPalette = ref(true)
const rendering = ref(false)
const studio = ref(false)
const loadError = ref('')

let loadedImage: HTMLImageElement | null = null
let loadedSrc = ''
let canvasLabel: CanvasLabel | undefined

function exifSummary(): string {
  const parts: string[] = []
  for (const row of props.detail.exifRows) {
    if (['相机', '镜头', '焦距', '光圈', '快门', 'ISO'].includes(row.label) && row.value) {
      parts.push(row.value)
    }
  }
  return parts.slice(0, 5).join('  ·  ')
}

async function loadWorkImage(signal: AbortSignal): Promise<HTMLImageElement> {
  const { id } = props.detail
  if (loadedImage && loadedSrc === id) return loadedImage
  const { label } = await verifiedAssets(photoTarget(props.detail).works, signal, true)
  const response = await readPublic(`/api/v1/photos/${encodeURIComponent(id)}/image/compressed`, signal)
  const src = URL.createObjectURL(await response.blob())
  try {
    const img = new Image()
    img.src = src
    await img.decode()
    signal.throwIfAborted()
    canvasLabel = label
    loadedImage = img
    loadedSrc = id
    return img
  } finally {
    URL.revokeObjectURL(src)
  }
}

function markAI(ctx: CanvasRenderingContext2D) {
  if (!props.detail.aigc && props.detail.kind !== 'aigc') return
  ctx.fillStyle = '#ae2e55'
  ctx.fillRect(10, 10, 118, 40)
  ctx.fillStyle = '#fff'
  ctx.font = '700 24px system-ui'
  ctx.fillText('AI 生成', 24, 39)
}

async function renderCanvas(signal: AbortSignal) {
  if (!props.show) return
  await nextTick()
  const canvas = canvasRef.value
  if (!canvas || signal.aborted) return
  rendering.value = true
  loadError.value = ''
  try {
    const img = await loadWorkImage(signal)
    signal.throwIfAborted()
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    const nw = img.naturalWidth
    const nh = img.naturalHeight
    const maxEdge = 1600
    const scale = Math.min(1, maxEdge / Math.max(nw, nh))
    const iw = Math.round(nw * scale)
    const ih = Math.round(nh * scale)

    if (preset.value === 'wallpaper') {
      const w = 1920
      const h = 1080
      canvas.width = w
      canvas.height = h
      ctx.fillStyle = '#18151a'
      ctx.fillRect(0, 0, w, h)
      // Preserve the complete composition behind the desktop frame.
      const coverScale = Math.min(w / nw, h / nh)
      const dw = nw * coverScale
      const dh = nh * coverScale
      ctx.drawImage(img, (w - dw) / 2, (h - dh) / 2, dw, dh)
      // Subtle bottom gradient for legibility
      const grad = ctx.createLinearGradient(0, h - 180, 0, h)
      grad.addColorStop(0, 'rgba(0,0,0,0)')
      grad.addColorStop(1, 'rgba(18,12,16,0.68)')
      ctx.fillStyle = grad
      ctx.fillRect(0, h - 180, w, 180)
      ctx.fillStyle = '#ffffff'
      ctx.font = '600 32px "Noto Sans SC", system-ui, sans-serif'
      ctx.fillText(props.detail.title || '视觉百花', 64, h - 84)
      ctx.fillStyle = 'rgba(255,255,255,0.82)'
      ctx.font = '400 20px "Noto Sans SC", system-ui, sans-serif'
      const sub = [
        props.detail.author ? `@${props.detail.author}` : '',
        showLicense.value && props.detail.license ? props.detail.license.shortName : '',
        '视觉百花 Sakura Gallery',
      ]
        .filter(Boolean)
        .join('  ·  ')
      ctx.fillText(sub, 64, h - 46)
      markAI(ctx)
      return
    }

    const pad = Math.max(44, Math.round(Math.min(iw, ih) * 0.055))
    const footerH = Math.max(150, Math.round(iw * 0.14))
    canvas.width = iw + pad * 2
    canvas.height = ih + pad + footerH

    if (preset.value === 'film') {
      ctx.fillStyle = '#19161b'
    } else if (preset.value === 'sakura') {
      const grad = ctx.createLinearGradient(0, 0, canvas.width, canvas.height)
      grad.addColorStop(0, '#fff6f9')
      grad.addColorStop(1, '#ffe9f0')
      ctx.fillStyle = grad
    } else {
      ctx.fillStyle = '#ffffff'
    }
    ctx.fillRect(0, 0, canvas.width, canvas.height)

    // Subtle photo shadow
    ctx.save()
    ctx.shadowColor = preset.value === 'film' ? 'rgba(0,0,0,0.45)' : 'rgba(74,43,53,0.12)'
    ctx.shadowBlur = 24
    ctx.shadowOffsetY = 8
    ctx.drawImage(img, pad, pad, iw, ih)
    ctx.restore()

    const ink = preset.value === 'film' ? '#f6eef1' : '#4a2b35'
    const muted = preset.value === 'film' ? '#b8a6ae' : '#63474f'
    const accent = preset.value === 'film' ? '#f0a6be' : '#c93a63'

    const baseY = pad + ih + Math.round(footerH * 0.42)
    ctx.fillStyle = ink
    ctx.font = `700 ${Math.max(24, Math.round(iw * 0.024))}px "Noto Sans SC", system-ui, sans-serif`
    ctx.fillText((props.detail.title || '未命名作品').slice(0, 32), pad, baseY)

    const line2Parts: string[] = []
    if (showLicense.value) {
      if (props.detail.author) line2Parts.push(`摄影 / 创作：${props.detail.author}`)
      if (props.detail.license?.shortName) line2Parts.push(props.detail.license.shortName)
    }
    if (showExif.value) {
      const ex = exifSummary()
      if (ex) line2Parts.push(ex)
    }
    ctx.fillStyle = muted
    ctx.font = `400 ${Math.max(16, Math.round(iw * 0.015))}px "Noto Sans SC", system-ui, sans-serif`
    ctx.fillText(line2Parts.join('  ·  ') || '视觉百花 Sakura Gallery · BUCT', pad, baseY + Math.round(footerH * 0.28))

    // Right side brand stamp + palette dots
    ctx.textAlign = 'right'
    ctx.fillStyle = accent
    ctx.font = `700 ${Math.max(16, Math.round(iw * 0.015))}px system-ui, sans-serif`
    ctx.fillText('SAKURA GALLERY · BUCT', canvas.width - pad, baseY)
    ctx.textAlign = 'left'

    if (showPalette.value && props.detail.paletteColors?.length) {
      const r = Math.max(8, Math.round(iw * 0.008))
      const gap = r * 2.8
      const startX = canvas.width - pad - (props.detail.paletteColors.length - 1) * gap - r
      const dotY = baseY + Math.round(footerH * 0.25)
      props.detail.paletteColors.slice(0, 5).forEach((hex, idx) => {
        ctx.beginPath()
        ctx.arc(startX + idx * gap, dotY, r, 0, Math.PI * 2)
        ctx.fillStyle = hex
        ctx.fill()
        ctx.strokeStyle = preset.value === 'film' ? 'rgba(255,255,255,0.35)' : 'rgba(74,43,53,0.16)'
        ctx.lineWidth = 1.5
        ctx.stroke()
      })
    }
    markAI(ctx)
  } catch (err: any) {
    if (!signal.aborted) {
      canvas.width = 0
      loadError.value = err?.message || '生成失败'
    }
  } finally {
    if (!signal.aborted) rendering.value = false
  }
}

async function exportImage(mime: 'image/jpeg' | 'image/png', ext: 'jpg' | 'png') {
  const canvas = canvasRef.value
  if (!canvas) return
  try {
    const safeTitle = (props.detail.title || 'sakura-work').replace(/[\\/:*?"<>|]/g, '_').slice(0, 40)
    const label = canvasLabel
    const blob = await labelCanvas(await canvasBlob(canvas, mime), label)
    downloadBlob(blob, `${safeTitle}-${preset.value}.${ext}`)
    message.success('已导出到本地')
  } catch {
    message.error('浏览器阻止了画布导出，请尝试直接下载原图')
  }
}

watch(
  [() => props.show, preset, showExif, showLicense, showPalette, () => props.detail.id],
  (_, __, onCleanup) => {
    if (props.show) {
      const controller = new AbortController()
      onCleanup(() => controller.abort())
      void renderCanvas(controller.signal)
    } else {
      rendering.value = false
      studio.value = false
      canvasLabel = undefined
      loadedImage = null
      loadedSrc = ''
    }
  },
)
</script>

<style scoped>
.fs-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(240px, 1fr);
  gap: 20px;
  align-items: start;
}

.fs-preview {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 280px;
  padding: 14px;
  border-radius: 14px;
  background: #f3eff1;
}

.fs-canvas {
  max-width: 100%;
  max-height: 460px;
  border-radius: 8px;
  box-shadow: 0 8px 24px rgba(74, 43, 53, 0.14);
}

.fs-hint,
.fs-error {
  margin: 10px 0 0;
  font-size: 13px;
}

.fs-error {
  color: var(--sakura-deep, #c93a63);
}

.fs-controls {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.fs-label {
  display: block;
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 700;
  color: var(--ink, #4a2b35);
}

.fs-presets {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.fs-preset {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1.5px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
  text-align: left;
  cursor: pointer;
}

.fs-preset strong {
  font-size: 13px;
  color: var(--ink, #4a2b35);
}

.fs-preset span {
  font-size: 11px;
  color: var(--muted, #63474f);
}

.fs-preset.is-active {
  border-color: var(--sakura-deep, #c93a63);
  background: var(--sakura-wash, #ffe9f0);
}

.fs-toggles {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.fs-check {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--ink, #4a2b35);
  cursor: pointer;
}

.fs-note {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--muted, #63474f);
}

.fs-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

@media (max-width: 720px) {
  .fs-layout {
    grid-template-columns: 1fr;
  }
}
</style>
