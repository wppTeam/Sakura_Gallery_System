import type { AgentSearchResult, SearchStep } from '../api/search'

export interface ActiveSearchFilter {
  key: string
  label: string
  value: string
}

export interface EffectiveSearchConditions {
  keywords: string[]
  filters: ActiveSearchFilter[]
}

type SearchResultConditions = Pick<AgentSearchResult, 'intent' | 'steps'>
type SearchResultNotice = Pick<AgentSearchResult, 'searchMode' | 'fallbackReason' | 'intent' | 'steps'>

const FILTER_LABELS: Record<string, string> = {
  season: '季节',
  category: '类别',
  campus: '校区',
  period: '时段',
  tag: '标签',
  landmark: '地标',
  building: '楼宇',
  landscape: '景观',
  facility: '设施',
  plant: '植物',
  animal: '动物',
  natural_phenomenon: '自然现象',
  photo_type: '类别',
  technique: '表现手法',
  gallery_series: '专区',
  gallery_year: '届次',
  award_level: '奖项',
  source_type: '来源',
  captured_from: '拍摄始于',
  captured_to: '拍摄止于',
  published_from: '发布始于',
  published_to: '发布止于',
}

const FILTER_VALUE_LABELS: Record<string, string> = {
  dawn: '清晨',
  noon: '白天',
  dusk: '黄昏',
  night: '夜晚',
  spring: '春季',
  summer: '夏季',
  autumn: '秋季',
  winter: '冬季',
  landscape: '风光',
  portrait: '人像',
  activity: '活动',
  documentary: '纪实',
}

const FALLBACK_MESSAGES: Record<string, string> = {
  timeout: '深度检索耗时较长，已为你保留当前最相关的匹配结果。',
  tool_agent_timeout: '深度检索耗时较长，已切回快速检索并展示匹配结果。',
  tool_agent_fallback: '已切回快速检索，继续为你呈现匹配结果。',
  fast_mode: '当前为快速检索，直接匹配关键词与语义。',
  direct_query: '',
  filters_relaxed: '',
  ai_disabled: '智能理解未启用，当前使用关键词与语义检索。',
  agent_search_disabled: '智能理解未启用，当前使用关键词与语义检索。',
  disabled: '智能理解未启用，当前使用关键词与语义检索。',
  agent_search_failed: '智能理解暂时不可用，已按原关键词和语义继续检索。',
  planner_failed: '智能理解暂时不可用，已按原关键词和语义继续检索。',
  planner_call_failed: '智能理解暂时不可用，已按原关键词和语义继续检索。',
  planner_invalid_output: '智能理解结果不可用，已按原关键词和语义继续检索。',
  ai_config_error: '智能理解暂时不可用，已按原关键词和语义继续检索。',
  ai_budget_exceeded: '智能理解今日用量已达上限，已按关键词和语义继续检索。',
  search_failed: '检索服务暂时不可用，请稍后重试。',
  explainer_failed: '结果说明已改用即时生成，不影响检索结果。',
  explainer_call_failed: '结果说明已改用即时生成，不影响检索结果。',
  explainer_invalid_output: '结果说明已改用即时生成，不影响检索结果。',
}

const NON_RETRYABLE_REASONS = new Set([
  'fast_mode',
  'direct_query',
  'filters_relaxed',
  'ai_disabled',
  'agent_search_disabled',
  'disabled',
  'ai_budget_exceeded',
])

function textValue(value: unknown): string {
  if (typeof value === 'string') return value.trim()
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return ''
}

function firstValue(value: unknown): string {
  if (Array.isArray(value)) {
    for (const entry of value) {
      const text = firstValue(entry)
      if (text) return text
    }
    return ''
  }
  if (typeof value === 'object' && value !== null) {
    const record = value as Record<string, unknown>
    return firstValue(record.label ?? record.name ?? record.value ?? record.node_name)
  }
  return textValue(value)
}

function stringValues(value: unknown): string[] {
  const values = Array.isArray(value) ? value : [value]
  return Array.from(new Set(values.map(firstValue).filter(Boolean)))
}

function reasonCodes(reason: string | null | undefined): string[] {
  return (reason ?? '').split('|').map((item) => item.trim()).filter(Boolean)
}

function finalRetrievalStep(steps: SearchStep[]): SearchStep | undefined {
  let final: SearchStep | undefined
  for (const step of steps) {
    if (step.tool !== 'lexical_search' && step.tool !== 'keyword_search') continue
    if ('keywords' in step.args || 'filters' in step.args) final = step
  }
  return final
}

export function displaySearchFilter(key: string, value: unknown): ActiveSearchFilter | null {
  const rawValue = firstValue(value)
  if (!rawValue) return null
  return {
    key,
    label: FILTER_LABELS[key] ?? '筛选',
    value: FILTER_VALUE_LABELS[rawValue.trim().toLowerCase()] ?? rawValue,
  }
}

export function effectiveSearchConditions(result: SearchResultConditions): EffectiveSearchConditions {
  const step = finalRetrievalStep(result.steps)
  const keywords = stringValues(step?.args.keywords ?? result.intent.keywords)
  const rawFilters = step?.args.filters ?? result.intent.filters
  const filters: ActiveSearchFilter[] = []
  if (typeof rawFilters === 'object' && rawFilters !== null && !Array.isArray(rawFilters)) {
    for (const [key, value] of Object.entries(rawFilters)) {
      const filter = displaySearchFilter(key, value)
      if (filter) filters.push(filter)
    }
  }
  return { keywords, filters }
}

export function relaxedFilterMessage(result: SearchResultNotice): string {
  const attempted = result.steps.some(
    (step) => step.tool === 'lexical_search' && step.args.relaxed === true,
  )
  if (!attempted && !reasonCodes(result.fallbackReason).includes('filters_relaxed')) return ''

  const actual = new Map(effectiveSearchConditions(result).filters.map((filter) => [filter.key, filter.value]))
  const removed: string[] = []
  for (const [key, value] of Object.entries(result.intent.filters)) {
    const requested = displaySearchFilter(key, value)
    if (!requested || actual.get(key) === requested.value) continue
    removed.push(`${requested.label}「${requested.value}」`)
  }
  const detail = removed.length ? `：${removed.join('、')}` : ''
  return `为增加结果，已尝试放宽智能推断的筛选${detail}；手动选择的筛选不会被放宽。`
}

export function searchFallbackMessage(reason: string | null | undefined): string {
  const codes = reasonCodes(reason)
  let handled = false
  for (const code of codes) {
    if (!Object.prototype.hasOwnProperty.call(FALLBACK_MESSAGES, code)) continue
    handled = true
    const message = FALLBACK_MESSAGES[code]
    if (message) return message
  }
  if (handled) return ''
  return codes.length ? '部分智能能力暂时不可用，仍可调整关键词或筛选后重试。' : ''
}

export function shouldOfferAgentRetry(requestedMode: string, result: SearchResultNotice): boolean {
  if (requestedMode !== 'agent' || result.searchMode !== 'fast') return false
  const codes = reasonCodes(result.fallbackReason)
  return codes.some((code) => !NON_RETRYABLE_REASONS.has(code))
}

export function friendlyStepStatus(status: string): string {
  const normalized = status.trim().toLowerCase()
  if (normalized === 'ok:deterministic') return '即时说明'
  if (normalized === 'ok' || normalized === 'success') return '完成'
  if (normalized === 'empty' || normalized.endsWith(':no_results')) return '无结果'
  if (normalized === 'awaiting_user') return '等待选择'
  if (normalized === 'skipped:direct_query') return '无需模型'
  if (normalized.startsWith('skipped:no_vector') || normalized.startsWith('skipped:index_')) return '未启用'
  if (normalized.startsWith('skipped')) return '已跳过'
  if (normalized === 'degraded') return '已降级'
  if (normalized === 'timeout') return '超时'
  if (normalized.startsWith('failed') || normalized === 'error') return '失败'
  return '已记录'
}
