import type { Credit } from './citationPack'

interface PublicAsset {
  id: string
  author: string
  title: string
  can_export: boolean
  license: string
  is_aigc: boolean
  variants: Record<string, unknown> | null
}

// Keep anonymous media separate from authenticated previews and cached display images.
// A CORS failure on a storage redirect must never fall back to an opaque canvas source.
export async function readPublic(url: string, signal: AbortSignal) {
  const res = await fetch(url, {
    signal, mode: 'cors', credentials: 'omit', referrerPolicy: 'no-referrer', cache: 'no-store',
  })
  if (!res.ok) throw new Error('作品暂不可用，请刷新页面后重试')
  return res
}

export interface CanvasLabel { jpeg: string; png: string }

export async function verifiedAssets(works: Credit[], signal: AbortSignal, canvas = false):
Promise<{ assets: PublicAsset[]; label?: CanvasLabel }> {
  if (!works.length) return { assets: [] }
  const needsLabel = canvas && works.some(work => work.aigc)
  const ids = works.map(work => encodeURIComponent(work.id)).join(',')
  const response = await readPublic('/api/v1/share/assets/photo/' + ids + (needsLabel ? '?canvas=true' : ''), signal)
  const { items, canvas_label: label } = await response.json()
  if (needsLabel && (!label?.jpeg || !label?.png)) throw new Error('缺少 AI 隐式标识，已停止导出')
  const assets = works.map((work, index) => {
    const live = items?.[index]
    if (live?.id !== work.id || live.can_export !== true || live.license !== work.license || live.is_aigc !== work.aigc) {
      throw new Error('作品公开状态或许可已变化，或未授权二创，请仅分享链接')
    }
    return live
  })
  return { assets, label: needsLabel ? label : undefined }
}

// Fresh canvas output has no source metadata. Insert after JPEG SOI or PNG IHDR.
export async function labelCanvas(blob: Blob, label?: CanvasLabel) {
  if (!label) return blob
  const header = new Uint8Array(await blob.slice(0, 33).arrayBuffer())
  const jpeg = header[0] === 0xff && header[1] === 0xd8
  const png = header.length === 33 && header[0] === 0x89 && header[11] === 13 &&
    String.fromCharCode(...header.slice(12, 16)) === 'IHDR'
  if (!jpeg && !png) throw new Error('无法保留 AI 隐式标识，已停止导出')
  const offset = jpeg ? 2 : 33
  const segment = Uint8Array.from(atob(jpeg ? label.jpeg : label.png), char => char.charCodeAt(0))
  return new Blob([blob.slice(0, offset), segment, blob.slice(offset)], { type: blob.type })
}
