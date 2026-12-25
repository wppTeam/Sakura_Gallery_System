import type { PublicPhoto } from '../api/public'
import type { Photo } from '../types/photo'

function text(value: unknown) {
  return typeof value === 'string' ? value.trim() : ''
}

function color(value: unknown, fallback: string) {
  return /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(text(value)) ? text(value) : fallback
}

function count(value: unknown, fallback: number) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : fallback
}

export function normalizeLandmarks(raw: unknown, convert: (photo: Photo) => PublicPhoto) {
  const data = raw as { items?: unknown[]; total_photos?: number } | null
  const keys = new Set<string>()
  const items = (Array.isArray(data?.items) ? data.items : []).flatMap(entry => {
    const item = entry as Record<string, unknown> | null
    const key = text(item?.key)
    const name = text(item?.name)
    if (!item || !key || !name || keys.has(key)) return []
    keys.add(key)
    const photos: PublicPhoto[] = []
    const candidates = [item.cover_photo, ...(Array.isArray(item.photos) ? item.photos : [])]
    for (const photo of candidates) {
      if (!text(photo?.id) || photos.some(p => p.id === photo.id)) continue
      // 兼容接口直接返回前端 PublicPhoto 及普通作品序列化两种结构。
      const preview: PublicPhoto = text(photo.thumbUrl) ? photo : convert(photo)
      if (!preview.aigc && preview.kind !== 'aigc' && !photo.is_aigc
        && preview.privacyLevel !== 'sensitive' && photo.privacy_level !== 'sensitive') photos.push(preview)
      if (photos.length === 4) break
    }
    return [{
      key, name, photos, photoCount: count(item.photo_count, photos.length),
      campus: text(item.campus), tag: text(item.tag), desc: text(item.desc),
      query: text(item.query) || name,
      accent: color(item.accent, '#e8628c'), tint: color(item.tint, '#fff2f7'),
    }]
  })
  return { items, totalPhotos: count(data?.total_photos, items.reduce((n, item) => n + item.photoCount, 0)) }
}
