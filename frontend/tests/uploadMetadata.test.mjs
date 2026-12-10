import test from 'node:test'
import assert from 'node:assert/strict'
import { applyPreflightSuggestions, createMetadata } from '../src/utils/uploadMetadata.ts'

const facets = [
  {
    id: 1,
    key: 'season',
    name: '季节',
    description: null,
    selection_mode: 'single',
    is_system: true,
    is_active: true,
    sort_order: 1,
    created_at: '',
    updated_at: '',
    nodes: [
      {
        id: 11,
        facet_id: 1,
        parent_id: null,
        key: 'spring',
        name: '春季',
        description: null,
        sort_order: 1,
        is_active: true,
        is_selectable: true,
        created_at: '',
        updated_at: '',
        aliases: [{ id: 1, alias: '春天', created_at: '' }],
        children: [],
      },
    ],
  },
]

function response(status = 'completed') {
  return {
    id: 'preflight-1',
    status,
    suggestions: status === 'completed' ? {
      title: '花影小径',
      description: '花枝沿小径展开。',
      tags: ['花影', '小径'],
      facets: { season: '春天' },
      has_identifiable_person: false,
    } : null,
    model_id: 'deepseek-v4.1-flash-1017',
    latency_ms: 10,
    expires_at: '',
    error: null,
  }
}

test('AI fills blank fields and resolves taxonomy aliases', () => {
  const result = applyPreflightSuggestions(createMetadata(), [], response(), facets)
  assert.equal(result.metadata.title, '花影小径')
  assert.equal(result.metadata.description, '花枝沿小径展开。')
  assert.equal(result.metadata.classifications.season, 11)
  assert.deepEqual(result.tags, ['花影', '小径'])
})

test('AI never overwrites user metadata or established tags', () => {
  const current = createMetadata({
    title: '作者标题',
    description: '作者描述',
    classifications: { season: 99 },
  })
  const result = applyPreflightSuggestions(current, ['花影'], response(), facets)
  assert.equal(result.metadata.title, '作者标题')
  assert.equal(result.metadata.description, '作者描述')
  assert.equal(result.metadata.classifications.season, 99)
  assert.deepEqual(result.tags, ['花影', '小径'])
  assert.equal(current.title, '作者标题')
  assert.deepEqual(current.classifications, { season: 99 })
})

test('failed preflight leaves all user input untouched', () => {
  const current = createMetadata({ title: '手工标题' })
  const result = applyPreflightSuggestions(current, ['手工'], response('failed'), facets)
  assert.equal(result.metadata.title, '手工标题')
  assert.deepEqual(result.tags, ['手工'])
})
