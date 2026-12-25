import type { WorkDetail } from '../components/detail/workDetail'
import type { PublicPhoto, CreatorProfile } from '../api/public'
import type { ChallengeSummary, ChallengeDetail } from '../api/challenges'
import type { CollectionDetail } from '../api/collections'
import type { Credit } from './citationPack'
import { buildShareEntryUrl, canvasBlob, type ShareKind } from './links.ts'

export type Poster = 'red' | 'instant' | 'lock' | 'grid' | 'creator' | 'challenge'
export const formats = {
  red: ['小红书宣传卡', 1080, 1440],
  instant: ['朋友圈拍立得', 1080, 1260],
  lock: ['手机锁屏', 1080, 2400],
  grid: ['校园九宫格', 1800, 1800],
  creator: ['创作者名片卡', 1080, 1440],
  challenge: ['征集招募 / 参赛纪念卡', 1080, 1440],
} as const

export interface ShareTarget {
  kind: ShareKind
  key: string
  title: string
  works: Credit[]
  count: number
  colors?: string[]
  quote?: string
  camera?: string
  challenge?: ChallengeSummary
}

export function photoTarget(work: WorkDetail): ShareTarget {
  return {
    kind: 'photo', key: work.id, title: work.title, count: 1, quote: work.description,
    works: [{ id: work.id, author: work.author, title: work.title, license: work.license?.code || null,
      aigc: !!work.aigc || work.kind === 'aigc' }],
    colors: work.paletteColors,
    camera: work.exifRows.filter(row => ['相机', '镜头', '焦距', '光圈', '快门', 'ISO'].includes(row.label))
      .map(row => row.value).join('  ·  '),
  }
}

function publicWorks(items: PublicPhoto[]): Credit[] {
  return items.filter(work => work.privacyLevel === 'normal' && !work.isRedacted)
    .map(({ id, title, author, license, aigc }) => ({ id, title, author, license, aigc }))
}

export function collectionTarget(data: CollectionDetail): ShareTarget {
  return { kind: 'collection', key: data.slug, title: data.title, count: data.photoCount, works: publicWorks(data.photos) }
}

export function creatorTarget(data: CreatorProfile, photos: PublicPhoto[]): ShareTarget {
  const works = publicWorks(photos)
  return { kind: 'creator', key: data.username, title: data.displayName || data.username, count: data.worksCount, works }
}

export function challengeTarget(data: ChallengeSummary | ChallengeDetail): ShareTarget {
  return {
    kind: 'challenge', key: data.slug, title: data.title, count: data.entry_count, challenge: data,
    works: 'entries' in data ? data.entries.map(({ id, author, title, license, is_aigc }) =>
      ({ id, author, title, license, aigc: is_aigc })) : [],
  }
}

function withoutLinks(value: string) {
  return value.replace(/(?:https?:\/\/|www\.)\S+/gi, '').trim()
}

export function caption(target: ShareTarget, linked: boolean) {
  const work = target.works[0]
  const text = [`《${target.title}》${work.aigc ? ' · AI 生成' : ''}`, `创作 / ${work.author} · ${work.license || '许可未标明'}`,
    linked ? buildShareEntryUrl('photo', work.id, { from: 'xhs' }) : '',
    '#北京化工大学 #视觉百花 ' + (work.aigc ? '#AI生成' : '#校园摄影')].filter(Boolean).join('\n')
  return linked ? text : withoutLinks(text)
}

const ink = '#392637'
const muted = '#785867'
const rose = '#b92f5c'

export async function renderPoster(target: ShareTarget, mode: Poster, linked: boolean, signal: AbortSignal) {
  const canvas = document.createElement('canvas')
  const [, width, height] = formats[mode]
  canvas.width = width
  canvas.height = height
  const ctx = canvas.getContext('2d')!

  function fill(x: number, y: number, w: number, h: number, color: string) {
    ctx.fillStyle = color
    ctx.fillRect(x, y, w, h)
  }
  function text(value: string, x: number, y: number, size: number, max: number, color = ink, bold = false) {
    ctx.fillStyle = color
    ctx.font = `${bold ? 700 : 450} ${size}px "Noto Sans SC", system-ui, sans-serif`
    const letters = Array.from(linked ? value.trim() : withoutLinks(value)).slice(0, 128)
    let line = letters.join('')
    if (ctx.measureText(line).width > max) {
      while (letters.length && ctx.measureText(letters.join('') + '…').width > max) letters.pop()
      line = letters.join('') + '…'
    }
    ctx.fillText(line, x, y)
  }
  async function photo(work: Credit, x: number, y: number, w: number, h: number, small = false) {
    const base = '/api/v1/photos/' + encodeURIComponent(work.id) + '/image/'
    const res = await fetch(base + (small ? 'thumbnail' : 'compressed'), {
      signal, credentials: 'omit', referrerPolicy: 'no-referrer',
    })
    if (!res.ok) throw new Error('无法读取公开展示图，请刷新后重试')
    const img = await createImageBitmap(await res.blob())
    try {
      signal.throwIfAborted()
      const scale = Math.min(w / img.width, h / img.height)
      const dw = img.width * scale
      const dh = img.height * scale
      ctx.drawImage(img, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh)
      if (work.aigc) {
        fill(x + 10, y + 10, 126, 46, rose)
        text('AI 生成', x + 27, y + 42, 26, 100, '#fff', true)
      }
    } finally { img.close() }
  }
  async function stamp(max: number, margin: number) {
    if (!linked) return
    const { qrCanvas } = await import('./qr.ts')
    const qr = qrCanvas(buildShareEntryUrl(target.kind, target.key, { from: 'poster', entry: 'qr' }), max)
    ctx.drawImage(qr, width - margin - qr.width, height - margin - qr.height)
    qr.width = qr.height = 0
  }
  async function mosaic(top: number, area: number, columns: number) {
    const works = target.works.slice(0, columns ** 2)
    const rows = Math.ceil(works.length / columns)
    const gap = 16
    const w = (width - 120 - (columns - 1) * gap) / columns
    const h = (area - (rows - 1) * gap) / rows
    for (const [i, work] of works.entries()) {
      const n = Math.min(columns, works.length - Math.floor(i / columns) * columns)
      const x = 60 + (i % columns + (columns - n) / 2) * (w + gap)
      const y = top + Math.floor(i / columns) * (h + gap)
      fill(x, y, w, h, '#fff')
      await photo(work, x + 8, y + 8, w - 16, h - 60, true)
      text(`${work.author}  ·  ${work.license || '许可未标明'}`, x + 18, y + h - 18, 21, w - 36, muted)
    }
  }

  const colors = (target.colors || []).filter(c => /^#[\da-f]{6}$/i.test(c)).slice(0, 5)
  const wash = ctx.createLinearGradient(0, 0, width, height)
  wash.addColorStop(0, mode === 'lock' && colors.length ? colors[0] + '44' : '#fffbf9')
  wash.addColorStop(1, '#f7dee6')
  fill(0, 0, width, height, '#fff')
  if (mode !== 'instant') {
    ctx.fillStyle = wash
    ctx.fillRect(0, 0, width, height)
  }
  const brand = '视觉百花    /    SAKURA GALLERY'
  const work = target.works[0]
  try {
    if (mode === 'grid') {
      await mosaic(60, 1430, target.works.length >= 9 ? 3 : 2)
      text(target.title, 68, 1615, 70, 1320, ink, true)
      text(brand, 68, 1708, 38, 1200, rose, true)
      await stamp(240, 40)
    } else if (mode === 'creator') {
      text(brand, 60, 92, 28, 960, rose, true)
      text(target.title, 60, 206, 76, 960, ink, true)
      text(`@${target.key}    /    ${target.count} 件作品`, 60, 272, 32, 960, muted)
      await mosaic(342, 815, 2)
      text('我的校园作品集', 60, 1308, 46, 640, ink, true)
      await stamp(198, 46)
    } else if (mode === 'challenge' && target.challenge) {
      const { phase, ends_at } = target.challenge
      const deadline = ends_at && new Date(/Z$|[+-]\d\d:?\d\d$/i.test(ends_at) ? ends_at : ends_at + 'Z')
      text(brand, 60, 96, 28, 960, rose, true)
      text(target.title, 60, 224, 68, 960, ink, true)
      text(phase === 'ended' ? '参赛纪念卡' : '校园作品招募', 60, 306, 40, 960, muted)
      if (work) await mosaic(366, 734, target.works.length > 1 ? 2 : 1)
      else {
        fill(60, 366, 960, 734, '#fff9fa')
        text('BUCT', 122, 784, 268, 840, '#e69ab2', true)
        text('把你的校园故事，留在这里。', 132, 920, 48, 832, rose)
      }
      const phaseText = { active: '征集进行中', upcoming: '即将开始', ended: '已截稿' }
      text(`${phaseText[phase]}  ·  ${target.count} 件参赛作品`, 60, 1220, 44, 700, ink, true)
      text('截止  /  ' + (deadline ? deadline.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) + ' 北京时间' : '未设置'), 60, 1315, 30, 700, muted)
      await stamp(208, 56)
    } else {
      const by = `${work.author}    /    ${work.license || '许可未标明'}`
      if (mode === 'lock') {
        await photo(work, 0, 600, width, 1530)
        text(target.title, 54, 2222, 48, 710, ink, true)
        text(by, 54, 2290, 29, 710, muted)
        await stamp(165, 65)
      } else if (mode === 'instant') {
        await photo(work, 54, 54, 972, 905)
        text(target.quote || target.title, 58, 1064, 44, 756, ink, true)
        text(by, 58, 1130, 28, 756, muted)
        text(brand, 58, 1194, 22, 710, rose, true)
        await stamp(164, 58)
      } else {
        text(brand, 54, 78, 25, 900, rose, true)
        await photo(work, 54, 125, 972, 815)
        text(target.title, 54, 1040, 56, 938, ink, true)
        text(by, 54, 1110, 32, 922, muted)
        text(target.camera || '', 54, 1180, 24, 720, muted)
        if (colors.length < 5) {
          // Older works may not have a saved palette. Sample the visible canvas locally.
          for (let i = colors.length; i < 5; i++) {
            const rgb = ctx.getImageData(340 + i * 100, 520, 1, 1).data
            colors.push('#' + [...rgb.slice(0, 3)].map(n => n.toString(16).padStart(2, '0')).join(''))
          }
        }
        colors.forEach((hex, i) => {
          fill(54 + 140 * i, 1248, 140, 70, hex)
          text(hex.toUpperCase(), 56 + 140 * i, 1364, 23, 135, ink, true)
        })
        await stamp(212, 54)
      }
    }
    signal.throwIfAborted()
    return await canvasBlob(canvas)
  } finally { canvas.width = canvas.height = 0 }
}
