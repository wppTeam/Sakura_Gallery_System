/**
 * v1.2 开源协议、社区轻量互动（点赞 / 评论 / 关注 / 快捷收入专辑）、
 * 北化校园邮箱认证与开源随机一图 API 客户端。
 */
import request from './index'

export interface LicenseSpec {
  code: string
  name: string
  short_name: string
  url: string
  summary: string
  allows_commercial: boolean
  allows_derivative: boolean
  requires_attribution: boolean
  is_open: boolean
}

export interface LikeState {
  liked: boolean
  likes_count: number
}

export interface CommentAuthor {
  username: string | null
  display_name: string
  avatar_url: string | null
  buct_verified: boolean
}

export interface PhotoComment {
  id: string
  photo_id: string
  parent_id: string | null
  content: string
  created_at: string
  author: CommentAuthor
  can_delete: boolean
}

export interface FollowState {
  following: boolean
  followers_count: number
  following_count: number
}

export interface OpenRandomWork {
  is_aigc?: boolean
  aigc_label?: string | null
  id: string
  title: string
  author: string
  author_username: string | null
  author_buct_verified: boolean
  license: string | null
  license_name: string
  license_url: string
  width: number | null
  height: number | null
  aspect_ratio: number | null
  palette_colors: string[]
  image_url: string
  thumb_url: string
  page_url: string
  attribution_text: string
}

export interface OpenStats {
  total_works: number
  open_cc_works: number
  total_downloads: number
  creators: number
}

export async function fetchSupportedLicenses(): Promise<LicenseSpec[]> {
  const res = (await request.get('/api/v1/photos/licenses')) as unknown as { items?: LicenseSpec[] }
  return Array.isArray(res?.items) ? res.items : []
}

export async function getPhotoLikeState(photoId: string): Promise<LikeState> {
  return (await request.get(`/api/v1/photos/${encodeURIComponent(photoId)}/like`)) as unknown as LikeState
}

export async function likePhoto(photoId: string): Promise<LikeState> {
  return (await request.post(`/api/v1/photos/${encodeURIComponent(photoId)}/like`)) as unknown as LikeState
}

export async function unlikePhoto(photoId: string): Promise<LikeState> {
  return (await request.delete(`/api/v1/photos/${encodeURIComponent(photoId)}/like`)) as unknown as LikeState
}

export async function fetchPhotoComments(
  photoId: string,
  limit = 50,
  offset = 0,
): Promise<{ items: PhotoComment[]; total: number }> {
  return (await request.get(`/api/v1/photos/${encodeURIComponent(photoId)}/comments`, {
    params: { limit, offset },
  })) as unknown as { items: PhotoComment[]; total: number }
}

export async function postPhotoComment(
  photoId: string,
  content: string,
  parentId?: string | null,
): Promise<PhotoComment> {
  return (await request.post(`/api/v1/photos/${encodeURIComponent(photoId)}/comments`, {
    content,
    parent_id: parentId || null,
  })) as unknown as PhotoComment
}

export async function deletePhotoComment(photoId: string, commentId: string): Promise<void> {
  await request.delete(
    `/api/v1/photos/${encodeURIComponent(photoId)}/comments/${encodeURIComponent(commentId)}`,
  )
}

export async function getCreatorFollowState(username: string): Promise<FollowState> {
  return (await request.get(
    `/api/v1/creators/${encodeURIComponent(username)}/follow`,
  )) as unknown as FollowState
}

export async function followCreator(username: string): Promise<FollowState> {
  return (await request.post(
    `/api/v1/creators/${encodeURIComponent(username)}/follow`,
  )) as unknown as FollowState
}

export async function unfollowCreator(username: string): Promise<FollowState> {
  return (await request.delete(
    `/api/v1/creators/${encodeURIComponent(username)}/follow`,
  )) as unknown as FollowState
}

export async function addPhotoToCollection(
  collectionId: string,
  photoId: string,
): Promise<{ ok: boolean; added: boolean }> {
  return (await request.post(
    `/api/v1/collections/${encodeURIComponent(collectionId)}/photos/${encodeURIComponent(photoId)}`,
  )) as unknown as { ok: boolean; added: boolean }
}

export async function sendBuctVerifyCode(campusEmail: string): Promise<{
  ok: boolean
  already_verified?: boolean
  expires_in?: number
  cooldown_seconds?: number
  dev_code?: string
  message?: string
}> {
  return (await request.post('/api/v1/user/buct-verify/send-code', {
    campus_email: campusEmail,
  })) as unknown as {
    ok: boolean
    already_verified?: boolean
    expires_in?: number
    cooldown_seconds?: number
    dev_code?: string
    message?: string
  }
}

export async function confirmBuctVerify(campusEmail: string, code: string) {
  return await request.post('/api/v1/user/buct-verify/confirm', {
    campus_email: campusEmail,
    code,
  })
}

export async function fetchOpenRandomWork(params?: {
  season?: string
  period?: string
  aspect?: string
  palette?: string
  cadence?: 'daily' | 'random'
  only_open?: boolean
  allow_fallback?: boolean
}): Promise<OpenRandomWork> {
  return (await request.get('/api/v1/open/random', {
    // Each random draw needs its own cache key. The shared HTTP client caches anonymous GETs for 60s.
    params: {
      only_open: true, allow_fallback: false, cadence: 'random', ...params, format: 'json',
      ...(params?.cadence === 'daily' ? {} : { _: Date.now() }),
    },
  })) as unknown as OpenRandomWork
}

export async function fetchOpenStats(): Promise<OpenStats> {
  return (await request.get('/api/v1/open/stats')) as unknown as OpenStats
}

export async function batchUpdateMyLicense(
  license: string,
  onlyUnset = true,
): Promise<{ updated: number; license: string }> {
  return (await request.post('/api/v1/photos/batch-license', {
    license,
    only_unset: onlyUnset,
  })) as unknown as { updated: number; license: string }
}
