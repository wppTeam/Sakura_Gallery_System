import assert from 'node:assert/strict'
import test from 'node:test'

import {
  displaySearchFilter,
  effectiveSearchConditions,
  friendlyStepStatus,
  relaxedFilterMessage,
  searchFallbackMessage,
  shouldOfferAgentRetry,
} from '../src/utils/searchExperience.ts'

function step(args, status = 'ok') {
  return { tool: 'lexical_search', args, status, resultCount: null, latencyMs: null }
}

function result(overrides = {}) {
  return {
    searchMode: 'agent',
    fallbackReason: null,
    intent: { keywords: ['樱花'], filters: {}, assumed: [] },
    steps: [step({ keywords: ['樱花'], filters: {} })],
    ...overrides,
  }
}

test('实际条件取最终一次检索，而不是 planner 的原始条件', () => {
  const value = result({
    intent: { keywords: ['原始词'], filters: { building: '图书馆' }, assumed: [] },
    steps: [
      step({ keywords: ['原始词'], filters: { building: '图书馆' } }),
      step({ keywords: ['樱花', '黄昏'], filters: { period: 'dusk' }, relaxed: true }),
    ],
  })
  assert.deepEqual(effectiveSearchConditions(value), {
    keywords: ['樱花', '黄昏'],
    filters: [{ key: 'period', label: '时段', value: '黄昏' }],
  })
})

test('数组同义筛选只展示用户可读的规范值', () => {
  assert.deepEqual(displaySearchFilter('season', ['秋季', 'Autumn', '秋']), {
    key: 'season',
    label: '季节',
    value: '秋季',
  })
  assert.deepEqual(displaySearchFilter('campus', ['昌平校区', '昌平']), {
    key: 'campus',
    label: '校区',
    value: '昌平校区',
  })
})

test('放宽说明列出被移除的智能筛选且不暴露内部码', () => {
  const value = result({
    fallbackReason: 'filters_relaxed',
    intent: {
      keywords: ['樱花'],
      filters: { building: '不存在的楼宇', period: 'dusk' },
      assumed: [],
    },
    steps: [
      step({ keywords: ['樱花'], filters: { building: '不存在的楼宇', period: 'dusk' } }, 'empty'),
      step({ keywords: ['樱花'], filters: { period: 'dusk' }, relaxed: true }),
    ],
  })
  const message = relaxedFilterMessage(value)
  assert.match(message, /楼宇「不存在的楼宇」/)
  assert.match(message, /手动选择的筛选不会被放宽/)
  assert.doesNotMatch(message, /filters_relaxed|building|dusk/)
  assert.equal(searchFallbackMessage(value.fallbackReason), '')
})

test('Agent 失败与组合降级原因都转成简洁中文', () => {
  for (const reason of [
    'agent_search_failed',
    'planner_call_failed',
    'agent_search_failed | filters_relaxed',
    'unknown_internal_code',
  ]) {
    const message = searchFallbackMessage(reason)
    assert.ok(message.length > 0)
    assert.doesNotMatch(message, /agent_search_failed|planner_call_failed|filters_relaxed|unknown_internal_code/)
  }
  assert.match(searchFallbackMessage('agent_search_failed'), /智能理解暂时不可用/)
})

test('只有可重试的 Agent 降级才提供重试入口', () => {
  const failed = result({ searchMode: 'fast', fallbackReason: 'agent_search_failed' })
  assert.equal(shouldOfferAgentRetry('agent', failed), true)
  assert.equal(shouldOfferAgentRetry('fast', failed), false)
  assert.equal(
    shouldOfferAgentRetry('agent', result({ searchMode: 'fast', fallbackReason: 'fast_mode' })),
    false,
  )
  assert.equal(shouldOfferAgentRetry('agent', result()), false)
})

test('执行步骤状态不显示后端英文原因', () => {
  assert.equal(friendlyStepStatus('skipped:direct_query'), '无需模型')
  assert.equal(friendlyStepStatus('ok:deterministic'), '即时说明')
  assert.equal(friendlyStepStatus('skipped:latency_budget'), '已跳过')
  assert.equal(friendlyStepStatus('failed:search_error'), '失败')
  assert.equal(friendlyStepStatus('unexpected_internal_status'), '已记录')
})
