import request from './index'
import { normalizeShareAnalytics, type ShareDays } from '../utils/shareAnalytics'

export async function fetchShareAnalytics(days: ShareDays) {
  const data = await request.get<unknown>('/api/v1/admin/stats/share', { params: { days } })
  return normalizeShareAnalytics(data, days)
}
