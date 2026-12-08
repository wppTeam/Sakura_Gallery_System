/**
 * 后台聚类浏览与 agent 策展提案 API。
 */
import request from './index'
import type { Photo } from '../types/photo'

export interface ClusterSummary {
  cluster_id: number
  size: number
  covers: Photo[]
  top_tags: string[]
}

export interface ClustersResponse {
  clusters: ClusterSummary[]
  total_photos: number
  model: string | null
}

export interface ClusterPhotosResponse {
  items: Photo[]
  total: number
  cluster_id: number
}

export interface ClusterPick {
  photo_id: string
  title: string | null
  reason: string | null
  thumb_url: string | null
}

export interface ClusterProposal {
  title: string
  subtitle: string | null
  description: string | null
  note: string | null
  picks: ClusterPick[]
  candidates: number
  cost_usd: number
  latency_ms: number
}

export interface ClusterCollectionResult {
  id: string
  slug: string
  title: string
  status: string
  photo_count: number
}

export function fetchClusters(): Promise<ClustersResponse> {
  return request({ url: '/api/v1/admin/clusters', method: 'get' })
}

export function fetchClusterPhotos(
  clusterId: number,
  params?: { limit?: number; offset?: number },
): Promise<ClusterPhotosResponse> {
  return request({ url: `/api/v1/admin/clusters/${clusterId}/photos`, method: 'get', params })
}

export function requestClusterProposal(clusterId: number): Promise<ClusterProposal> {
  return request({
    url: `/api/v1/admin/clusters/${clusterId}/proposal`,
    method: 'post',
    timeout: 90000,
  })
}

export function createClusterCollection(
  clusterId: number,
  payload: {
    title: string
    subtitle?: string
    description?: string
    photo_ids: string[]
    publish?: boolean
  },
): Promise<ClusterCollectionResult> {
  return request({
    url: `/api/v1/admin/clusters/${clusterId}/create-collection`,
    method: 'post',
    data: payload,
  })
}