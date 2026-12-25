const paths = { photo: 'photo', collection: 'collections', creator: 'u', challenge: 'challenges' }
export type ShareKind = keyof typeof paths
// Keep the same finite channel values as the public router and aggregate API.
const sources = [
  'direct', 'wechat', 'weixin', 'moments', 'wechat_moments', 'qq', 'qzone', 'weibo', 'xiaohongshu', 'xhs',
  'douyin', 'bilibili', 'telegram', 'twitter', 'github', 'blog', 'notion', 'qr', 'poster', 'copy', 'link',
  'web', 'sakura', 'internal', 'other', 'unknown',
]
export const channels = {
  from: sources,
  utm_source: sources,
  utm_medium: ['direct', 'social', 'share', 'link', 'copy', 'qr', 'qrcode', 'poster', 'card', 'image',
    'embed', 'referral', 'native', 'web', 'other', 'unknown'],
  utm_campaign: ['sakura', 'sakura_gallery', 'share', 'gallery', 'launch', 'challenge', 'campus',
    'v16', 'spring', 'summer', 'autumn', 'winter', 'campus-picks', 'campus-real'],
  utm_content: ['hero', 'card', 'poster', 'link', 'qr', 'share_intent', 'copy_ok', 'native_handoff',
    'poster_ready', 'pack_ready', 'share_clicks', 'photo', 'collection', 'creator', 'challenge',
    'home', 'spectrum', 'open-api', 'challenges'],
  entry: ['qr', 'link', 'poster', 'card'],
}
type ShareOptions = Partial<Record<keyof typeof channels, string>>

function absolute(path: string, key: string) {
  if (!key.trim() || /^\.{1,2}$/.test(key)) throw new Error('无效的分享目标')
  const origin = typeof window === 'undefined' ? 'https://buct-sakura.cn' : window.location.origin
  return new URL(`/${path}/${encodeURIComponent(key)}`, origin)
}

export function buildShareEntryUrl(kind: ShareKind, key: string, opts: ShareOptions = {}) {
  const url = absolute('s/' + kind, key)
  for (const field of Object.keys(channels) as (keyof typeof channels)[]) {
    const value = opts[field]
    if (value && channels[field].includes(value)) url.searchParams.set(field, value)
  }
  return url.href
}

export function buildCleanCanonicalUrl(kind: ShareKind, key: string) {
  return absolute(paths[kind], key).href
}

export function downloadBlob(blob: Blob, filename: string) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename
  try { a.click() } finally { setTimeout(() => URL.revokeObjectURL(a.href), 30000) }
}

export function canvasBlob(canvas: HTMLCanvasElement, type = 'image/png'): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error('画布导出失败')), type, 0.94)
  })
}

// A cancelled system sheet must never fall through to copy or download.
export async function handoff(data: ShareData) {
  try {
    if (!navigator.share || (navigator.canShare && !navigator.canShare(data))) return 'fallback'
    await navigator.share(data)
    return 'shared'
  } catch (error) {
    return (error as Error)?.name === 'AbortError' ? 'cancelled' : 'fallback'
  }
}
