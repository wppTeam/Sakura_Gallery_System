import { runInNewContext } from 'node:vm'
import { trackShareArrival } from '../src/share/attribution.ts'
import { channels as attributionValues } from '../src/share/links.ts'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, beforeEach, test } from 'node:test'
import { parse } from 'vue/compiler-sfc'
import { ref } from 'vue'
import { createPinia } from 'pinia'
import ts from 'typescript'
import { createServer } from 'vite'

const server = await createServer({
  configFile: false,
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
after(() => server.close())
const api = await server.ssrLoadModule('/src/api/index.ts')
const { streamAgentSearch } = await server.ssrLoadModule('/src/api/search.ts')
const { fetchPublicPhotos, fetchSpectrum } = await server.ssrLoadModule('/src/api/public.ts')

function storage() {
  const data = new Map()
  return {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: key => data.delete(key),
  }
}
beforeEach(() => {
  globalThis.localStorage = storage()
  globalThis.sessionStorage = storage()
})

// 在无 DOM 环境执行 script setup 的实际声明，注入可控制完成顺序的网络与视图依赖。
function declarations(file, names, dependencies = {}) {
  const source = readFileSync(new URL('../src/' + file, import.meta.url), 'utf8')
  const script = file.endsWith('.vue') ? parse(source).descriptor.scriptSetup.content : source
  const ast = ts.createSourceFile(file, script, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS)
  const selected = ast.statements.filter(node => {
    const name = ts.isVariableStatement(node) ? node.declarationList.declarations[0].name : node.name
    return name && names.includes(name.getText(ast))
  })
  const code = ts.transpileModule(selected.map(node => node.getText(ast)).join('\n'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText
  return Function(...Object.keys(dependencies), code + '\nreturn {' + names.join(',') + '}')(...Object.values(dependencies))
}

test('SSE 跨字节分块，精排返回前已回调归一化 preview', async t => {
  let controller
  const body = new ReadableStream({ start(c) { controller = c } })
  t.mock.method(globalThis, 'fetch', async () => new Response(body))
  const events = []
  const send = text => {
    for (const byte of new TextEncoder().encode(text)) controller.enqueue(Uint8Array.of(byte))
  }
  const result = streamAgentSearch({ q: '春', onPreview: payload => events.push(payload.works[0].title, payload.label) })
  send('event: preview\r\ndata: {"results":[{"photo_id":"p","title":"春季"}],"label":"首批作品"}\r\n\r\n')
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(events, ['春季', '首批作品'])
  send('event: results\ndata: {"results":[{"id":"final"}]}')
  controller.close()
  assert.equal((await result).works[0].id, 'final')
})

test('流失败只降级一次快速检索，已有预览或取消时不重试', async () => {
  const modes = []
  const works = ref([])
  const { streamWithPreview } = declarations('views/SearchView.vue', ['streamWithPreview'], {
    searchSeq: 1, PAGE_SIZE: 24, streamNotice: ref(''), works,
    streamAgentSearch: async () => { throw new Error('offline') },
    searchWorks: async params => modes.push(params.mode),
  })
  await streamWithPreview(1, { q: '花' })
  works.value = [{ id: 'a' }]
  await streamWithPreview(1, { q: '花' })
  works.value = []
  await streamWithPreview(1, { q: '花', signal: AbortSignal.abort() })
  await streamWithPreview(0, { q: '早期查询' })
  assert.deepEqual(modes, ['fast'])
})

test('匿名 GET 按参数合并，单个读者取消不影响同伴，完成即释放，登录旁路', async t => {
  const calls = []
  t.mock.method(api.default, 'get', async (_, config) => {
    calls.push(config)
    return { items: [], total: 12 }
  })
  const a = new AbortController()
  const b = new AbortController()
  const query = { scope: 'campus', limit: 4 }
  const first = fetchPublicPhotos(query, a.signal)
  const second = fetchPublicPhotos({ limit: 4, scope: 'campus' }, b.signal)
  a.abort()
  await assert.rejects(first, { name: 'AbortError' })
  assert.equal((await second).total, 12)
  assert.equal(calls.length, 1)
  assert.equal(calls[0].signal.aborted, false)
  await Promise.all([fetchPublicPhotos(query), fetchPublicPhotos({ scope: 'all', limit: 4 })])
  assert.equal(calls.length, 3)
  sessionStorage.setItem('auth_token', 'test')
  await Promise.all([fetchPublicPhotos(query), fetchPublicPhotos(query)])
  assert.equal(calls.length, 5)
})

test('光谱首屏每个色带最多八张，不请求全量专题', async t => {
  const calls = []
  t.mock.method(api.default, 'get', async (url, config) => {
    calls.push([url, config.params])
    const photos = Array.from({ length: 100 }, (_, i) => ({ id: String(i) }))
    return { palettes: Array.from({ length: 5 }, () => ({ photos, photo_count: 100 })) }
  })
  const { palettes } = await fetchSpectrum({ per_band: 8 })
  assert.equal(palettes.flatMap(p => p.photos).length, 40)
  assert.deepEqual(calls, [['/api/v1/collections/spectrum', { per_band: 8 }]])
})

test('探索快速筛选中止旧请求，乱序完成不会覆盖最新页或结束新一轮加载', async () => {
  const calls = []
  const items = ref([])
  const loading = ref(false)
  const { loadPage } = declarations('views/ExploreView.vue', ['requestSeq', 'activeRequest', 'loadPage'], {
    loading, items, error: ref(''), total: ref(0), initialLoading: ref(true), PAGE_SIZE: 24,
    baseQuery: () => ({}), observeSentinel() {}, nextTick: async () => {},
    fetchPublicPhotos: (_, signal) => new Promise(resolve => calls.push({ signal, resolve })),
  })
  const a = loadPage(true)
  const b = loadPage(true)
  const c = loadPage(true)
  assert.deepEqual(calls.map(c => c.signal.aborted), [true, true, false])
  calls[1].resolve({ items: ['夏'], total: 1 })
  await b
  assert.equal(loading.value, true)
  calls[2].resolve({ items: ['秋'], total: 1 })
  await c
  calls[0].resolve({ items: ['春'], total: 1 })
  await a
  assert.deepEqual(items.value, ['秋'])
  assert.equal(loading.value, false)
})

test('游客草稿只恢复一次，30 分钟过期，损坏内容安全丢弃', t => {
  const { DRAFT_KEY, saveDraft, takeDraft } = declarations('views/CreateView.vue',
    ['DRAFT_KEY', 'DRAFT_TTL', 'saveDraft', 'takeDraft'])
  const draft = {
    mode: 'inspire', prompt: '花', landmark: 'library', style: null, season: 'spring', light: 'dawn',
    challenge: 'spring', remixId: null, size: 'portrait', preset: 'anime', remixPrompt: '', remixSize: '',
  }
  const now = Date.now()
  const clock = t.mock.method(Date, 'now', () => now)
  saveDraft(draft)
  assert.deepEqual(takeDraft(), draft)
  assert.equal(takeDraft(), null)
  saveDraft(draft)
  clock.mock.mockImplementation(() => now + 30 * 60 * 1000)
  assert.equal(takeDraft(), null)
  sessionStorage.setItem(DRAFT_KEY, '{')
  assert.equal(takeDraft(), null)
  assert.equal(sessionStorage.getItem(DRAFT_KEY), null)
})

test('归因只保留白名单枚举，删除非法值，保留专题翻页和工坊来源', () => {
  const { captureAttribution } = declarations('router/index.ts', ['captureAttribution'], { attributionValues })
  const clean = captureAttribution('/search', {
    utm_source: 'wechat', utm_medium: 'social', utm_campaign: 'private@example.com',
    utm_content: ['poster', 'qr'], from: '<script>', q: '校园',
  })
  assert.deepEqual(clean, { q: '校园' })
  assert.deepEqual(JSON.parse(sessionStorage.getItem('sakura:attr')), { utm_source: 'wechat', utm_medium: 'social' })
  assert.equal(captureAttribution('/search', clean), null)
  assert.equal(captureAttribution('/photo/id', { from: 'collection:spring' }), null)
  assert.equal(captureAttribution('/create', { from: 'bbfc48ed-d810-4bcd-b470-14c175ca16e0' }), null)
})

test('参赛失败保留上传回执，只重试报名，同一张作品不会重复提交', async t => {
  const { useUploadStore } = await server.ssrLoadModule('/src/stores/upload.ts')
  const store = useUploadStore(createPinia())
  const calls = []
  const adapter = api.default.defaults.adapter
  t.after(() => { api.default.defaults.adapter = adapter })
  api.default.defaults.adapter = async config => {
    calls.push(config.url)
    const data = config.url.endsWith('/upload') ? { id: 'work', status: 'pending' } : { ok: calls.length > 2 }
    return { data, config, status: 200 }
  }
  store.aigc.declared = false
  store.fileList.push({
    file: new File(['image'], 'spring.jpg'), id: 'local', status: 'pending', preflightStatus: 'skipped',
    metadata: { classifications: {} }, tags: [],
  })
  await store.startUpload(null, 'spring')
  const item = store.fileList[0]
  assert.deepEqual([item.status, item.photoId, item.photoStatus, item.challengeState], ['success', 'work', 'pending', 'failed'])
  await Promise.all([store.joinChallenge(item), store.joinChallenge(item)])
  assert.equal(item.challengeState, 'joined')
  assert.deepEqual(calls, ['/api/v1/photos/upload', '/api/v1/challenges/spring/submit', '/api/v1/challenges/spring/submit'])
})

test('后台队列在翻页时传入服务端人工审核和隐私筛选', async t => {
  const { getModerationQueue } = await server.ssrLoadModule('/src/api/moderation.ts')
  const adapter = api.default.defaults.adapter
  t.after(() => { api.default.defaults.adapter = adapter })
  let actual
  api.default.defaults.adapter = async config => {
    actual = config.params
    return { data: { items: [], total: 0 }, config, status: 200 }
  }
  await getModerationQueue({ actionable: true, privacy_level: 'sensitive', offset: 20, limit: 20 })
  assert.deepEqual(actual, { actionable: 'true', privacy_level: 'sensitive', offset: 20, limit: 20 })
})

test('短链 replace 无 referrer 时仍仅归因一次，保留白名单且不沿用旧渠道', t => {
  const { captureAttribution } = declarations('router/index.ts', ['captureAttribution'], { attributionValues })
  const js = readFileSync(new URL('../public/share-entry.js', import.meta.url), 'utf8')
  const events = []
  t.mock.method(globalThis, 'fetch', async (_, init) => events.push(JSON.parse(init.body).events[0]))
  const oldDocument = globalThis.document
  globalThis.document = { referrer: '' }
  t.after(() => { globalThis.document = oldDocument })
  for (const [path, kind] of [['/photo/p', 'photo'], ['/collections/s', 'collection'], ['/u/user', 'creator'],
    ['/challenges/s', 'challenge'], ['/spectrum', 'spectrum'], ['/open-api', 'open-api'], ['/challenges', 'challenges'], ['/', 'home']]) {
    let target
    const origin = 'https://gallery.example'
    const search = path === '/' ? '' : '?from=wechat&entry=qr&utm_content=https://example.com&token=private'
    const location = { origin, search, replace: value => { target = new URL(value, origin) } }
    runInNewContext(js, { window: { location }, URL, URLSearchParams, sessionStorage,
      document: { querySelector: () => ({ content: path }) } })
    assert.equal(target.pathname, path)
    assert.doesNotMatch(target.search, /example|private/)
    captureAttribution(path, Object.fromEntries(target.searchParams))
    const before = events.length
    trackShareArrival(path)
    trackShareArrival(path)
    assert.equal(events.length, before + 1)
    assert.deepEqual(events.at(-1), {
      event: 'landing', content: 'share_clicks', target_kind: kind, campaign: '',
      source: search ? 'wechat' : 'direct', medium: search ? 'qr' : 'direct',
    })
  }
})

test('同一缓冲区内取消检索后不再派发旧事件', async t => {
  const controller = new AbortController()
  const chunk = 'event: preview\ndata: {"results":[]}\n\nevent: step\ndata: {"label":"旧查询"}\n\n'
  t.mock.method(globalThis, 'fetch', async () => new Response(chunk))
  let steps = 0
  await assert.rejects(streamAgentSearch({
    q: '花', signal: controller.signal, onPreview: () => controller.abort(), onStep: () => steps++,
  }), { name: 'AbortError' })
  assert.equal(steps, 0)
})

test('征集请求传递偏移量，重复投稿不重复计数', async t => {
  const { fetchChallengeDetail, submitPhotoToChallenge } = await server.ssrLoadModule('/src/api/challenges.ts')
  t.mock.method(api.default, 'get', async (url, config) => ({ url, ...config.params }))
  assert.deepEqual(await fetchChallengeDetail('spring', 'newest', 20), {
    url: '/api/v1/challenges/spring', sort: 'newest', skip: 20, limit: 20,
  })
  const events = []
  t.mock.method(globalThis, 'fetch', async (_, init) => events.push(JSON.parse(init.body).events[0]))
  let added = true
  t.mock.method(api.default, 'post', async () => ({ ok: true, added }))
  await submitPhotoToChallenge('spring', 'private-id')
  added = false
  await submitPhotoToChallenge('spring', 'private-id')
  assert.deepEqual(events, [{ event: 'challenge_submit', content: 'challenge', target_kind: 'challenge',
    campaign: '', source: 'direct', medium: 'direct' }])
})
