import { strToU8, zipSync } from 'fflate'
import { buildCleanCanonicalUrl, canvasBlob } from './links.ts'

export type Scenario = 'club' | 'department' | 'commercial'
export const scenes = { club: '社团非商业', department: '院系公众号推文', commercial: '商业或不确定' }
export type Credit = { id: string; author: string; title: string; license: string | null; aigc: boolean }

const cc = 'https://creativecommons.org/'
const licenses = new Map([
  ['CC0', ['CC0 1.0 公共领域奉献', 'publicdomain/zero/1.0', '可商用，鼓励署名。']],
  ['CC-BY-4.0', ['知识共享 署名 4.0 国际', 'licenses/by/4.0', '可商用，须署名、附许可链接并说明改动。']],
  ['CC-BY-SA-4.0', ['知识共享 署名-相同方式共享 4.0 国际', 'licenses/by-sa/4.0', '可商用，须署名、附许可链接并说明改动。分享改编作品时须以相同方式共享。']],
  ['BUCT-NC', ['北化校园非商用共享（署名-非商业性使用 4.0 国际）', 'licenses/by-nc/4.0', '仅限非商业使用，须署名、附许可链接并说明改动。']],
])

export function citationPolicy(code: string | null, scene: Scenario, confirmed = false) {
  const license = licenses.get(code || '')
  if (!license) return {
    allowed: false, name: code === 'ARR' ? '保留所有权利' : '许可未知', url: '',
    note: '仅可复制链接，转载前请联系作者授权。',
  }
  const [name, path, note] = license
  const allowed = code !== 'BUCT-NC' || scene === 'club' || (scene === 'department' && confirmed)
  return { name, url: cc + path + '/deed.zh-hans', allowed,
    note: note + (allowed ? '' : '商业或用途不确定时请联系作者授权。') }
}

function line(text: string) {
  return text.replace(/[\r\n\t]+/g, ' ').trim()
}

export function citationText(work: Credit) {
  const policy = citationPolicy(work.license, 'club')
  const url = buildCleanCanonicalUrl('photo', work.id)
  if (!policy.allowed) return url
  return `《${line(work.title)}》${work.aigc ? '【AI 生成】' : ''} / ${line(work.author)}\n视觉百花 ${url}\n${policy.name}（${work.license}） ${policy.url}\n构图仅缩放，未裁切。展示副本已转码并移除原始元数据。`
}

function markdown(text: string) {
  return text.replace(/[\\`*_[\]<>|~!#&]/g, '\\$&').replaceAll('\n', '  \n')
}

// Preserve the server-issued XMP packet while discarding other original metadata.
// The download service writes the same UTF-8 packet for JPEG, PNG and WebP.
export function labeledJpeg(jpeg: Uint8Array, original: Uint8Array, id: string) {
  const start = strToU8('<?xpacket begin=')
  const end = strToU8('<?xpacket end="w"?>')
  function find(pattern: Uint8Array, offset: number, limit: number) {
    for (let i = original.indexOf(60, offset); i >= 0 && i < limit; i = original.indexOf(60, i + 1)) {
      if (pattern.every((byte, j) => original[i + j] === byte)) return i
    }
    return -1
  }
  const from = find(start, 0, original.length)
  const to = find(end, from, from + 65535)
  const packet = original.subarray(from, to + end.length)
  const xml = new TextDecoder().decode(packet)
  const prefix = strToU8('http://ns.adobe.com/xap/1.0/\0')
  const length = prefix.length + packet.length + 2
  if (from < 0 || to < 0 || length > 65535 || !xml.includes('<sakura:IsAIGC>true</sakura:IsAIGC>')
    || !xml.includes(`<sakura:WorkID>${id}</sakura:WorkID>`) || jpeg[0] !== 255 || jpeg[1] !== 216) {
    throw new Error('无法保留 AI 隐式标识，已停止打包')
  }
  const result = new Uint8Array(jpeg.length + length + 2)
  result.set([255, 216, 255, 225, length >> 8, length & 255])
  result.set(prefix, 6)
  result.set(packet, 6 + prefix.length)
  result.set(jpeg.subarray(2), 4 + length)
  return result
}

async function read(url: string, signal: AbortSignal) {
  const res = await fetch(url, { credentials: 'omit', referrerPolicy: 'no-referrer', cache: 'no-store', signal })
  if (!res.ok) throw new Error('作品暂不可用，请刷新页面后重试')
  return res
}

async function displayImage(work: Credit, variants: Record<string, unknown> | null, signal: AbortSignal) {
  const base = '/api/v1/photos/' + encodeURIComponent(work.id)
  const size = ['2400', '1600'].find(key => variants?.[key])
  const path = work.aigc ? '/download' : size ? '/image/variant/' + size : '/image/compressed'
  const response = await read(base + path, signal)
  if (work.aigc && response.headers.get('X-AIGC-Implicit-Label') !== 'xmp') throw new Error('缺少 AI 隐式标识，已停止打包')
  const blob = await response.blob()
  const image = await createImageBitmap(blob)
  const canvas = document.createElement('canvas')
  try {
    const scale = Math.min(1, 2400 / Math.max(image.width, image.height))
    canvas.width = Math.max(1, Math.round(image.width * scale))
    canvas.height = Math.max(1, Math.round(image.height * scale))
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = '#fff'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height)
    const jpeg = new Uint8Array(await (await canvasBlob(canvas, 'image/jpeg')).arrayBuffer())
    return work.aigc ? labeledJpeg(jpeg, new Uint8Array(await blob.arrayBuffer()), work.id) : jpeg
  } finally {
    image.close()
    canvas.width = canvas.height = 0
  }
}

export async function createCitationPack(works: Credit[], scene: Scenario, confirmed: boolean, signal: AbortSignal) {
  if (!works.length || works.length > 9) throw new Error('请选择 1 至 9 件作品')
  const files: Record<string, Uint8Array> = {}
  const credits: string[] = []
  const posts: string[] = []
  const terms = new Set<string>()
  const items = []
  for (const work of works) {
    const policy = citationPolicy(work.license, scene, confirmed)
    if (!policy.allowed) throw new Error(policy.note)
  }
  // The share endpoint batches anonymous, approved, non-sensitive work checks.
  const ids = works.map(work => encodeURIComponent(work.id)).join(',')
  const { items: assets } = await (await read('/api/v1/share/assets/photo/' + ids, signal)).json()
  for (const [index, work] of works.entries()) {
    const policy = citationPolicy(work.license, scene, confirmed)
    const live = assets?.[index]
    if (live?.id !== work.id || !live.can_export || live.license !== work.license || live.is_aigc !== work.aigc) {
      throw new Error('作品公开状态或许可已变化，请刷新页面重新选择')
    }
    const filename: string = String(items.length + 1).padStart(2, '0') + (work.aigc ? '-AI生成' : '') + '.jpg'
    const credit = citationText({ ...work, title: live.title || '未命名作品', author: live.author || '校园创作者' })
    items.push({ id: work.id, license: work.license, aigc: work.aigc, filename, verified_at: new Date().toISOString() })
    files[filename] = await displayImage(work, live.variants, signal)
    credits.push(filename + '\n' + credit)
    posts.push(`![${filename}](${filename})\n\n${markdown(credit)}`)
    terms.add(`${work.license} · ${policy.name}\n${policy.note}\n${policy.url}`)
  }
  signal.throwIfAborted()
  files['署名.txt'] = strToU8(credits.join('\n\n'))
  files['公众号引用.md'] = strToU8(posts.join('\n\n---\n\n'))
  files['授权说明.txt'] = strToU8([scenes[scene], ...terms, '请保留署名及 AI 生成标识。其他权利请另行核实。'].join('\n\n'))
  files['manifest.json'] = strToU8(JSON.stringify({ scene, items }, null, 2))
  return new Blob([zipSync(files, { level: 0 }) as Uint8Array<ArrayBuffer>], { type: 'application/zip' })
}
