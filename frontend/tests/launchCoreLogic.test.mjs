import assert from 'node:assert/strict'
import { after, beforeEach, test } from 'node:test'
import axios from 'axios'
import { createServer } from 'vite'
import { resolveAuthorName, resolveAuthorInitial } from '../src/utils/author.ts'

function storage() {
  const map = new Map()
  return {
    getItem: key => map.get(key) ?? null,
    setItem: (key, value) => map.set(key, value),
    removeItem: key => map.delete(key),
  }
}

beforeEach(() => {
  globalThis.localStorage = storage()
  globalThis.sessionStorage = storage()
})

// 使用应用的 Vite 转换处理 import.meta.env 和无扩展名的 TS 导入。
const server = await createServer({
  configFile: false,
  plugins: [{
    name: 'test-router',
    load(id) {
      if (id.endsWith('/src/router/index.ts')) return 'export default globalThis.testRouter'
    },
  }],
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
after(() => server.close())
const tokens = await server.ssrLoadModule('/src/utils/authToken.ts')
const api = await server.ssrLoadModule('/src/api/index.ts')
const { streamAgentSearch } = await server.ssrLoadModule('/src/api/search.ts')
const { fetchPublicPhotoRaw } = await server.ssrLoadModule('/src/api/public.ts')

test('登录互斥存储，刷新保持原位置，退出清空两处并通知订阅者', () => {
  const changes = []
  const unsubscribe = tokens.onTokenChange((...pair) => changes.push(pair))
  for (const [selected, other] of [[sessionStorage, localStorage], [localStorage, sessionStorage]]) {
    tokens.setTokens('old', 'old-refresh', other)
    tokens.setTokens('current', 'refresh', selected)
    tokens.setTokens('new', 'new-refresh')
    assert.equal(tokens.getTokenStorage(), selected)
    assert.equal(tokens.getAccessToken(), 'new')
    assert.equal(tokens.getRefreshToken(), 'new-refresh')
    assert.equal(other.getItem('auth_token'), null)
    assert.equal(other.getItem('refresh_token'), null)
    tokens.clearTokens()
    assert.equal(selected.getItem('auth_token'), null)
    assert.equal(selected.getItem('refresh_token'), null)
    assert.deepEqual(changes.at(-1), [null, null])
  }
  unsubscribe()
})

test('署名按优先级跳过未知与空白，首字支持补充平面字符', () => {
  const item = { author: ' 花 ', uploader_display_name: '🌸春', uploader_name: '夏', uploader_username: '秋' }
  assert.equal(resolveAuthorName(item), '花')
  item.author = '未知'
  assert.equal(resolveAuthorName(item), '🌸春')
  assert.equal(resolveAuthorInitial(item), '🌸')
  item.uploader_display_name = ' '
  assert.equal(resolveAuthorName(item), '夏')
  item.uploader_name = null
  assert.equal(resolveAuthorName(item), '秋')
  assert.equal(resolveAuthorName({}), '校园创作者')
  assert.equal(resolveAuthorInitial({}), '校')
})

test('保留后端提示，422 只展示第一条有效消息', () => {
  for (const status of [400, 403, 404, 409, 429, 500, 502, 503]) {
    assert.equal(api.formatApiError(status, ' 具体原因 '), '具体原因')
  }
  assert.equal(api.formatApiError(422, [{}, { msg: '必填' }, { msg: '太长' }]), '数据验证失败：必填')
  assert.equal(api.formatApiError(422, []), '数据验证失败')
})

test('取消请求直接拒绝，无提示也不重试', async () => {
  const messages = []
  api.setGlobalErrorHandler(msg => messages.push(msg))
  for (const error of [{ __CANCEL__: true }, { code: 'ERR_CANCELED' }, { name: 'CanceledError' }]) {
    let calls = 0
    await assert.rejects(api.default.get('/cancel', { adapter: async () => {
      calls++
      throw error
    } }), value => value === error)
    assert.equal(calls, 1)
  }
  assert.deepEqual(messages, [])
})

test('公开详情仅登录且 404 才回退，路径参数编码一次', async t => {
  const calls = []
  let status = 404
  t.mock.method(api.default, 'get', async url => {
    calls.push(url)
    if (url.includes('/public/')) throw { response: { status } }
    return { id: 'a/b' }
  })
  await assert.rejects(fetchPublicPhotoRaw('a/b'))
  tokens.setTokens('a', 'r', sessionStorage)
  status = 403
  await assert.rejects(fetchPublicPhotoRaw('a/b'))
  status = 404
  assert.deepEqual(await fetchPublicPhotoRaw('a/b'), { id: 'a/b' })
  assert.deepEqual(calls, [...Array(3).fill('/api/v1/photos/public/a%2Fb'), '/api/v1/photos/a%2Fb'])
})

test('流式检索 error 事件保留服务端原因，空消息使用中文兜底', async t => {
  let message = '检索服务繁忙'
  t.mock.method(globalThis, 'fetch', async () => new Response(
    'event: error\r\ndata: ' + JSON.stringify({ message }) + '\r\n\r\n',
  ))
  await assert.rejects(streamAgentSearch({ q: '树' }), /检索服务繁忙/)
  message = ''
  await assert.rejects(streamAgentSearch({ q: '树' }), /流式检索失败/)
})

test('并发 401 只刷新一次，重试使用新令牌并保留会话存储', async t => {
  tokens.setTokens('old', 'refresh', sessionStorage)
  const post = t.mock.method(axios, 'post', async () => ({
    data: { access_token: 'new', refresh_token: 'next' },
  }))
  const adapter = async config => {
    if (!config._retry) throw { response: { status: 401 }, config }
    return { status: 200, config, data: config.headers.Authorization }
  }
  const result = await Promise.all(['/one', '/two'].map(url => api.default.get(url, { adapter })))
  assert.deepEqual(result, ['Bearer new', 'Bearer new'])
  assert.equal(post.mock.callCount(), 1)
  assert.equal(sessionStorage.getItem('refresh_token'), 'next')
  assert.equal(localStorage.getItem('auth_token'), null)
})

test('刷新成功后，旧令牌请求的迟到 401 用新令牌只重试一次', async t => {
  tokens.setTokens('old', 'refresh', sessionStorage)
  const post = t.mock.method(axios, 'post', async () => ({
    data: { access_token: 'new', refresh_token: 'next' },
  }))
  let markLateStarted
  const lateStarted = new Promise(resolve => { markLateStarted = resolve })
  let releaseLate
  const lateRelease = new Promise(resolve => { releaseLate = resolve })
  let lateCalls = 0
  const adapter = async config => {
    if (config.url === '/late') {
      lateCalls++
      if (!config._retry) {
        markLateStarted()
        await lateRelease
        throw { response: { status: 401 }, config }
      }
    } else if (!config._retry) {
      throw { response: { status: 401 }, config }
    }
    return { status: 200, config, data: config.headers.Authorization }
  }

  const late = api.default.get('/late', { adapter })
  await lateStarted
  assert.equal(await api.default.get('/trigger', { adapter }), 'Bearer new')
  releaseLate()
  assert.equal(await late, 'Bearer new')
  assert.equal(lateCalls, 2)
  assert.equal(post.mock.callCount(), 1)
})

test('公开页过期清理会话，受保护页刷新失败携带完整返回地址', async t => {
  const redirects = []
  globalThis.testRouter = {
    resolve: path => ({ meta: { requiresAuth: path.startsWith('/profile') } }),
    replace: target => redirects.push(target),
  }
  t.after(() => {
    delete globalThis.window
    delete globalThis.testRouter
  })
  globalThis.window = { location: { pathname: '/explore', search: '?q=a', hash: '#b' } }
  const adapter = async config => { throw { response: { status: 401 }, config } }
  sessionStorage.setItem('auth_token', 'expired')
  await assert.rejects(api.default.get('/auth/me', { adapter }))
  assert.equal(tokens.getAccessToken(), null)
  assert.deepEqual(redirects, [])
  window.location.pathname = '/profile'
  tokens.setTokens('expired', 'invalid', sessionStorage)
  t.mock.method(axios, 'post', async () => { throw new Error('expired') })
  await assert.rejects(api.default.get('/auth/me', { adapter }))
  assert.equal(tokens.getRefreshToken(), null)
  assert.deepEqual(redirects, [{ path: '/login', query: { redirect: '/profile?q=a#b' } }])
})
