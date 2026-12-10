const thumbCache = new Map<string, string>()

export function adminPhotoThumbnailPath(photoId: string): string {
  const id = photoId.trim()
  if (!id) throw new Error('photoId is required')
  return `/api/v1/photos/${encodeURIComponent(id)}/image/thumbnail`
}

export async function fetchAdminPhotoThumbUrl(photoId: string): Promise<string | null> {
  const url = adminPhotoThumbnailPath(photoId)
  const cached = thumbCache.get(url)
  if (cached) return cached
  const token = localStorage.getItem('auth_token') || sessionStorage.getItem('auth_token')
  try {
    const response = await fetch(url, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
    if (!response.ok) return null
    const contentType = response.headers.get('content-type') || ''
    if (!contentType.toLowerCase().startsWith('image/')) return null
    const objectUrl = URL.createObjectURL(await response.blob())
    thumbCache.set(url, objectUrl)
    return objectUrl
  } catch {
    return null
  }
}

export function clearAdminPhotoThumbCache(): void {
  for (const url of thumbCache.values()) URL.revokeObjectURL(url)
  thumbCache.clear()
}
