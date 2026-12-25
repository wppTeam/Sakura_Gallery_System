import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { unzipSync, strFromU8, strToU8 } from 'fflate'
import QRCode from 'qrcode'
import { buildShareEntryUrl, buildCleanCanonicalUrl, handoff } from '../src/share/links.ts'
import { labelCanvas, verifiedAssets } from '../src/share/assets.ts'
import { trackShare } from '../src/share/attribution.ts'
import { qrModules } from '../src/share/qr.ts'
import { caption, formats, photoTarget, renderPoster } from '../src/share/templates.ts'
import { citationPolicy, citationText, createCitationPack, labeledJpeg } from '../src/share/citationPack.ts'

const source = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const work = { id: 'spring', title: '樱花', author: '小花', license: 'CC-BY-SA-4.0', aigc: false }

function mock(t, key, value) {
  const original = Object.getOwnPropertyDescriptor(globalThis, key)
  Object.defineProperty(globalThis, key, { value, configurable: true })
  t.after(() => original ? Object.defineProperty(globalThis, key, original) : delete globalThis[key])
}

test('clean links encode a single segment and never inherit dirty parameters, hash or referrer', t => {
  const origin = 'https://gallery.example'
  mock(t, 'window', { location: { origin, href: origin + '/photo/old?token=private&from=old#secret' } })
  assert.equal(buildShareEntryUrl('photo', '1'), origin + '/s/photo/1')
  assert.equal(buildShareEntryUrl('creator', 'a/b?#'), origin + '/s/creator/a%2Fb%3F%23')
  assert.equal(buildShareEntryUrl('photo', 'id', { from: 'sensitive-token', utm_campaign: 'private' }), origin + '/s/photo/id')
  assert.throws(() => buildShareEntryUrl('collection', '..'))
  const params = { from: 'wechat', utm_campaign: 'campus', utm_source: 'xhs', utm_medium: 'qr',
    utm_content: 'poster', entry: 'qr' }
  const url = new URL(buildShareEntryUrl('challenge', '2026', { ...params, token: 'no', extra: 'no' }))
  assert.deepEqual(Object.fromEntries(url.searchParams), params)
  for (const [kind, segment] of Object.entries({ photo: 'photo', creator: 'u', collection: 'collections', challenge: 'challenges' })) {
    assert.equal(buildCleanCanonicalUrl(kind, 'id'), origin + '/' + segment + '/id')
  }
})

test('cancelled native share never requests a clipboard or download fallback', async t => {
  mock(t, 'navigator', { share: async () => { throw new DOMException('cancel', 'AbortError') } })
  assert.equal(await handoff({ url: 'https://example.org' }), 'cancelled')
  assert.equal(await handoff({ files: [] }), 'cancelled')
  navigator.canShare = () => false
  assert.equal(await handoff({ files: [] }), 'fallback')
})

test('aggregate events use batch contract, omit credentials, URL, free-form strings and failures', t => {
  const calls = []
  mock(t, 'sessionStorage', { getItem: key => key === 'sakura:attr' && JSON.stringify({
    from: 'wechat', utm_medium: 'qr', utm_campaign: 'secret', utm_content: 'secret', uid: 'secret',
  }) })
  mock(t, 'fetch', (url, init) => { calls.push({ url, ...init }); return Promise.reject(Error()) })
  for (const event of ['share_intent', 'native_handoff', 'copy_ok', 'poster_ready', 'pack_ready', 'share_clicks']) {
    trackShare(event, 'creator')
  }
  trackShare('secret', 'photo')
  assert.equal(calls.length, 6)
  for (const call of calls) {
    assert.equal(call.url, '/api/v1/stats/share')
    assert.equal(call.keepalive, true)
    assert.equal(call.credentials, 'omit')
    assert.equal(call.referrerPolicy, 'no-referrer')
    assert.ok(!call.body.includes('secret'))
    const [event] = JSON.parse(call.body).events
    assert.equal(event.source, 'wechat')
    assert.equal(event.medium, 'qr')
    assert.equal(event.target_kind, 'creator')
  }
})

test('CC license matrix requires explicit non-commercial confirmation for department use', () => {
  for (const scene of ['club', 'department', 'commercial']) {
    for (const code of ['CC0', 'CC-BY-4.0', 'CC-BY-SA-4.0']) assert.ok(citationPolicy(code, scene).allowed)
    for (const code of ['ARR', null, 'unknown', '__proto__']) assert.equal(citationPolicy(code, scene, true).allowed, false)
    assert.equal(citationPolicy('BUCT-NC', scene).allowed, scene === 'club')
    assert.equal(citationPolicy('BUCT-NC', scene, true).allowed, scene !== 'commercial')
  }
  assert.match(citationPolicy('CC-BY-SA-4.0', 'club').note, /相同方式共享/)
})

test('citation includes title, public credit, clean permalink, full license and modification', () => {
  const text = citationText(work)
  for (const field of ['樱花', '小花', '/photo/spring', '署名-相同方式共享', 'creativecommons.org/licenses/by-sa/4.0', '未裁切']) {
    assert.ok(text.includes(field))
  }
  assert.equal(citationText({ ...work, license: 'ARR' }), buildCleanCanonicalUrl('photo', work.id))
  assert.match(citationText({ ...work, aigc: true }), /AI 生成/)
})

test('local QR matrix preserves all ECC M modules and a four-module white border', () => {
  const url = buildShareEntryUrl('collection', 'spring')
  const rows = qrModules(url)
  const { modules } = QRCode.create(url, { errorCorrectionLevel: 'M' })
  assert.equal(rows.length, modules.size + 8)
  rows.forEach((row, y) => row.forEach((bit, x) => {
    const border = Math.min(x, y, row.length - x - 1, rows.length - y - 1) < 4
    assert.equal(bit, border ? 0 : Number(modules.get(y - 4, x - 4)))
  }))
})

function canvasMocks(t) {
  const drawn = []
  const labels = []
  const dimensions = []
  const ctx = {
    createLinearGradient: () => ({ addColorStop() {} }),
    fillText: value => labels.push(value), fillRect() {},
    measureText: value => ({ width: value.length * 10 }),
    getImageData: () => ({ data: [10, 20, 30, 255] }),
    drawImage: (...args) => drawn.push(args),
  }
  mock(t, 'document', { createElement: () => ({
    getContext: () => ctx,
    toBlob(cb, type) {
      dimensions.push([this.width, this.height])
      cb(new Blob([Uint8Array.of(255, 216, 255, 217)], { type }))
    },
  }) })
  mock(t, 'createImageBitmap', async () => ({ width: 3000, height: 1000, close() {} }))
  return { drawn, labels, dimensions }
}

test('all posters export at exact sizes, retain composition, mark AI and skip links on request', async t => {
  const { drawn, labels, dimensions } = canvasMocks(t)
  mock(t, 'fetch', async () => new Response('image'))
  const target = photoTarget({ ...work, license: { code: work.license }, aigc: true,
    exifRows: [{ label: 'ISO', value: 'ISO 100' }, { label: 'GPS', value: 'secret' }] })
  assert.equal(target.camera, 'ISO 100')
  assert.doesNotMatch(caption(target, false), /https:/)
  for (const mode of Object.keys(formats)) {
    drawn.length = labels.length = 0
    await renderPoster({ ...target, challenge: { phase: 'active' } }, mode, false, new AbortController().signal)
    assert.deepEqual(dimensions.at(-1), formats[mode].slice(1))
    assert.equal(drawn.length, 1)
    assert.ok(labels.includes('AI 生成'))
    const [, , y, width, height] = drawn[0]
    assert.ok(Math.abs(width / height - 3) < 1e-8)
    if (mode === 'lock') assert.ok(y >= 600)
  }
  for (const count of [8, 9]) {
    drawn.length = 0
    await renderPoster({ ...target, works: Array(count).fill(work) }, 'grid', true, new AbortController().signal)
    assert.equal(drawn.length, (count === 9 ? 9 : 4) + 1)
  }
})

test('pack rechecks public licenses, uses STORE, strips private fields and preserves AI XMP', async t => {
  canvasMocks(t)
  const signal = new AbortController().signal
  const packet = '<?xpacket begin=""?><sakura:IsAIGC>true</sakura:IsAIGC><sakura:WorkID>ai</sakura:WorkID><?xpacket end="w"?>'
  const works = [work, { ...work, id: 'ai', aigc: true }]
  const requests = []
  mock(t, 'fetch', async url => {
    requests.push(url)
    if (url.includes('/assets/')) return Response.json({ items: works.map(w => ({
      ...w, variants: { 1600: {} }, can_export: true, is_aigc: w.aigc, uploader_student_id: 'secret',
    })) })
    if (url.endsWith('/download')) return new Response('secret' + packet, { headers: { 'X-AIGC-Implicit-Label': 'xmp' } })
    return new Response('secret')
  })
  await assert.rejects(createCitationPack(Array(10).fill(work), 'club', false, signal))
  await assert.rejects(createCitationPack([{ ...work, license: 'ARR' }], 'club', false, signal))
  assert.equal(requests.length, 0)
  await assert.rejects(createCitationPack([{ ...work, license: 'CC0' }], 'club', false, signal), /变化/)
  const bytes = new Uint8Array(await (await createCitationPack(works, 'club', false, signal)).arrayBuffer())
  const zip = unzipSync(bytes, { filter: entry => { assert.equal(entry.compression, 0); return true } })
  assert.ok(requests.includes('/api/v1/photos/spring/image/variant/1600'))
  assert.ok(requests.includes('/api/v1/photos/ai/download'))
  assert.doesNotMatch(strFromU8(bytes), /secret/)
  assert.ok(strFromU8(zip['02-AI生成.jpg']).includes(packet))
  assert.match(strFromU8(zip['署名.txt']), /小花/)
  assert.match(strFromU8(zip['公众号引用.md']), /01.jpg/)
  assert.match(strFromU8(zip['授权说明.txt']), /相同方式共享/)
  assert.ok(JSON.parse(strFromU8(zip['manifest.json'])).items[0].verified_at)
  assert.throws(() => labeledJpeg(bytes, strToU8('unlabeled'), 'ai'))
})

test('Open API defaults to strict open pool and copied snippets cannot inherit preview fallback', () => {
  const page = source('../src/views/OpenApiView.vue')
  assert.match(page, /allowFallback = ref\(false\)/)
  assert.match(page, /params.set\('allow_fallback', 'false'\)/)
  assert.doesNotMatch(page, /params.set\('allow_fallback', 'true'\)/)
  assert.match(page, /params.set\('cadence', cadence.value\)/)
  assert.match(source('../src/api/community.ts'), /allow_fallback: false/)
  assert.match(source('../../examples/blog-wall/index.html'), /format=json&cadence=daily/)
})

test('new tab local script uses a single daily JSON request and no extension permissions', async () => {
  const manifest = JSON.parse(source('../../examples/new-tab/manifest.json'))
  assert.equal(manifest.manifest_version, 3)
  assert.ok(!manifest.permissions && !manifest.host_permissions)
  assert.match(source('../../examples/new-tab/newtab.html'), /<script src="newtab.js" defer><\/script>/)
  const js = source('../../examples/new-tab/newtab.js')
  const cache = new Map()
  let calls = 0
  const element = {}
  for (let i = 0; i < 2; i++) {
    await runInNewContext(js, {
      navigator: { locks: { request: (_, fn) => fn() } },
      localStorage: { getItem: k => cache.get(k), setItem: (k, v) => cache.set(k, v) },
      fetch: async () => { calls++; return Response.json({ ...work, is_aigc: false, license_name: work.license }) },
      document: { getElementById: id => id === 'work' ? element : {}, querySelector: () => ({}) },
    })
  }
  assert.equal(calls, 1)
  assert.match(element.textContent, /小花/)
  assert.match(element.href, /photo\/spring/)
})

test('poster, frame and citation assets require fresh anonymous export permission', async t => {
  const signal = new AbortController().signal
  const asset = { ...work, is_aigc: false, can_export: true }
  mock(t, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/share/assets/photo/spring')
    assert.equal(options.mode, 'cors')
    assert.equal(options.credentials, 'omit')
    assert.equal(options.cache, 'no-store')
    assert.equal(options.signal, signal)
    return Response.json({ items: [asset] })
  })
  assert.equal((await verifiedAssets([work], signal)).assets[0].author, work.author)
  asset.can_export = false
  await assert.rejects(verifiedAssets([work], signal), /未授权/)
})

test('canvas exports insert the server marker after JPEG SOI or PNG IHDR and fail closed without it', async t => {
  const signal = new AbortController().signal
  const ai = { ...work, aigc: true }
  const response = { items: [{ ...work, is_aigc: true, can_export: true }] }
  mock(t, 'fetch', async path => {
    assert.equal(path, '/api/v1/share/assets/photo/spring?canvas=true')
    return Response.json(response)
  })
  await assert.rejects(verifiedAssets([ai], signal, true), /隐式标识/)
  response.canvas_label = { jpeg: btoa('APP1'), png: btoa('iTXt') }
  const { label } = await verifiedAssets([ai], signal, true)
  const jpg = new Blob([Uint8Array.of(255, 216, 255, 217)], { type: 'image/jpeg' })
  const png = new Uint8Array(34)
  png[0] = 137
  png[11] = 13
  png.set(strToU8('IHDR'), 12)
  const labeled = await labelCanvas(jpg, label)
  assert.equal(await labeled.slice(2, 6).text(), 'APP1')
  assert.equal(labeled.type, jpg.type)
  assert.equal(await (await labelCanvas(new Blob([png]), label)).slice(33, 37).text(), 'iTXt')
  assert.equal(await labelCanvas(jpg), jpg)
  await assert.rejects(labelCanvas(new Blob(['invalid']), label))
})
