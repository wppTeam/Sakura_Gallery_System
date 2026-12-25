import type { ModerationReview } from '../api/moderation'

/** 仅预选，提交时服务端仍须按最新审核记录复查。 */
export function safeApprovalBlocker(review: ModerationReview): string | null {
  const { photo, rules, prefilter } = review
  if (!review.photoId || photo?.status !== 'pending' || review.finalDecision) return '已处理或非待审作品'
  if (review.status !== 'completed' || review.error || review.tier !== 'L0' || review.suggestedTier !== 'L0') return '未完成 L0 审核'
  if (!rules?.checked || rules.blocked || rules.maxSeverity === 'block' || rules.maxSeverity === 'warn'
    || rules.hits.some(hit => hit.severity !== 'info')) return '规则未通过或有告警'
  if (photo.privacyLevel !== 'normal' || photo.isRedacted || prefilter?.sensitiveContent
    || prefilter?.hasIdentifiablePerson) return '敏感、含人像或隐私级别未知'
  if (photo.isAigc !== false || rules.aigcDeclaration?.declared || prefilter?.likelyAigc) return 'AI 生成或来源未确认'
  if (review.escalation?.needsHuman) return '需人工复核'
  if (!review.safeL0) return '服务端未确认符合安全批审条件'
  return null
}
