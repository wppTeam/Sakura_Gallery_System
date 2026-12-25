/**
 * v1.4 B5：主题征集与社区精选评审 API 客户端。
 */
import request from './index'
import { trackShare } from '../share/attribution'

export type ChallengePhase = 'upcoming' | 'active' | 'ended'

export interface ChallengeEntry {
  id: string
  title: string
  author: string
  author_username: string | null
  author_buct_verified: boolean
  is_aigc: boolean
  aigc_label: string | null
  license: string | null
  width: number | null
  height: number | null
  aspect_ratio: number | null
  thumb_url: string
  likes_count: number
  views: number
  published_at: string | null
}

export interface ChallengeSummary {
  id: string
  slug: string
  title: string
  subtitle: string | null
  description: string | null
  rules: string | null
  phase: ChallengePhase
  starts_at: string | null
  ends_at: string | null
  entry_count: number
  cover_thumb_url: string | null
}

export interface ChallengeDetail extends ChallengeSummary {
  entries: ChallengeEntry[]
}

export async function fetchChallenges(): Promise<{ items: ChallengeSummary[]; total: number }> {
  const res = await request.get<{ items?: ChallengeSummary[]; total?: number }>('/api/v1/challenges')
  return { items: Array.isArray(res?.items) ? res.items : [], total: Number(res?.total || 0) }
}

export async function fetchChallengeDetail(
  slug: string,
  sort: 'popular' | 'newest' = 'popular',
  skip = 0,
): Promise<ChallengeDetail> {
  return await request.get<ChallengeDetail>(`/api/v1/challenges/${encodeURIComponent(slug)}`, {
    params: { sort, skip, limit: 20 },
  })
}

export async function submitPhotoToChallenge(
  slug: string,
  photoId: string,
): Promise<{ ok: boolean; added: boolean; message: string }> {
  const result = await request.post<{ ok: boolean; added: boolean; message: string }>(`/api/v1/challenges/${encodeURIComponent(slug)}/submit`, {
    photo_id: photoId,
  })
  if (result.added) trackShare('challenge_submit', 'challenge')
  return result
}

export async function createAdminChallenge(payload: {
  title: string
  subtitle?: string
  description?: string
  rules?: string
  slug?: string
  starts_at?: string | null
  ends_at?: string | null
}): Promise<ChallengeSummary> {
  return await request.post<ChallengeSummary>('/api/v1/admin/challenges', payload)
}

export async function promoteChallengeEntry(
  slug: string,
  photoId: string,
): Promise<{ ok: boolean; added_to_featured: boolean; featured_slug: string; message: string }> {
  return await request.post(
    `/api/v1/admin/challenges/${encodeURIComponent(slug)}/promote/${encodeURIComponent(photoId)}`,
  )
}
