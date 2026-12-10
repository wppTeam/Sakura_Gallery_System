import assert from 'node:assert/strict'
import { afterEach, beforeEach, test } from 'node:test'

import {
  adminPhotoThumbnailPath,
  clearAdminPhotoThumbCache,
  fetchAdminPhotoThumbUrl,
} from '../src/utils/adminMedia.ts'

const globals = ['localStorage', 'sessionStorage', 'fetch']
const originalDescriptors = new Map(
  globals.map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]),
)
const originalCreateObjectURL = URL.createObjectURL
const originalRevokeObjectURL = URL.revokeObjectURL

let requests
let createdBlobs
let revokedUrls
let fetchImpl

function storage() {
  const values = new Map()
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
  }
}

function imageResponse() {
  return new Response(new Uint8Array([0xff, 0xd8, 0xff, 0xd9]), {
    headers: { 'Content-Type': 'image/jpeg' },
  })
}

beforeEach(() => {
  clearAdminPhotoThumbCache()
  requests = []
  createdBlobs = []
  revokedUrls = []
  fetchImpl = imageResponse
  globalThis.localStorage = storage()
  globalThis.sessionStorage = storage()
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options })
    return fetchImpl()
  }
  URL.createObjectURL = (blob) => {
    createdBlobs.push(blob)
    return `blob:admin-thumb-${createdBlobs.length}`
  }
  URL.revokeObjectURL = (url) => revokedUrls.push(url)
})

afterEach(() => {
  clearAdminPhotoThumbCache()
  for (const [name, descriptor] of originalDescriptors) {
    if (descriptor) Object.defineProperty(globalThis, name, descriptor)
    else delete globalThis[name]
  }
  URL.createObjectURL = originalCreateObjectURL
  URL.revokeObjectURL = originalRevokeObjectURL
})

test('使用作品 ID 构造受鉴权保护的媒体路径，而不是存储 key', () => {
  assert.equal(
    adminPhotoThumbnailPath('photo /一'),
    '/api/v1/photos/photo%20%2F%E4%B8%80/image/thumbnail',
  )
  assert.throws(() => adminPhotoThumbnailPath('  '), /photoId is required/)
})

test('携带登录令牌，返回真实图片 object URL 并缓存', async () => {
  localStorage.setItem('auth_token', 'local-test-token')
  sessionStorage.setItem('auth_token', 'session-test-token')
  const first = await fetchAdminPhotoThumbUrl('photo-1')
  assert.equal(first, 'blob:admin-thumb-1')
  assert.equal(requests[0].url, '/api/v1/photos/photo-1/image/thumbnail')
  assert.equal(requests[0].options.headers.Authorization, 'Bearer local-test-token')
  assert.equal(createdBlobs[0].type, 'image/jpeg')
  assert.equal(await createdBlobs[0].bytes().then((bytes) => bytes[0]), 0xff)
  assert.equal(await fetchAdminPhotoThumbUrl('photo-1'), first)
  assert.equal(requests.length, 1)

  localStorage.setItem('auth_token', '')
  await fetchAdminPhotoThumbUrl('photo-2')
  assert.equal(requests[1].options.headers.Authorization, 'Bearer session-test-token')
})

test('拒绝 SPA 回退的 200 HTML，失败结果不缓存且之后可重试', async () => {
  fetchImpl = () => new Response('<!doctype html><title>Sakura Gallery</title>', {
    headers: { 'Content-Type': 'text/html; charset=utf-8' },
  })
  assert.equal(await fetchAdminPhotoThumbUrl('html-fallback'), null)
  assert.equal(createdBlobs.length, 0)
  fetchImpl = imageResponse
  assert.equal(await fetchAdminPhotoThumbUrl('html-fallback'), 'blob:admin-thumb-1')
  assert.equal(requests.length, 2)
})

test('鉴权失败、媒体不存在和网络异常不产生破图 URL', async () => {
  for (const [index, status] of [401, 404].entries()) {
    fetchImpl = () => new Response(null, { status })
    assert.equal(await fetchAdminPhotoThumbUrl(`http-${status}`), null)
    assert.equal(requests[index].options.headers.Authorization, undefined)
  }
  fetchImpl = () => { throw new TypeError('network unavailable') }
  assert.equal(await fetchAdminPhotoThumbUrl('network-error'), null)
  assert.equal(createdBlobs.length, 0)
})

test('清理缓存会回收 object URL，随后重新拉取', async () => {
  const first = await fetchAdminPhotoThumbUrl('photo-cache')
  clearAdminPhotoThumbCache()
  assert.deepEqual(revokedUrls, [first])
  assert.equal(await fetchAdminPhotoThumbUrl('photo-cache'), 'blob:admin-thumb-2')
  assert.equal(requests.length, 2)
})
