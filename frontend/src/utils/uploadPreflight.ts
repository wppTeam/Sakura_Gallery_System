const MAX_PREFLIGHT_EDGE = 1024

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
}

async function loadImage(file: File, signal?: AbortSignal): Promise<{ source: CanvasImageSource; width: number; height: number; close?: () => void }> {
  throwIfAborted(signal)
  if (typeof createImageBitmap === 'function') {
    const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' })
    if (signal?.aborted) {
      bitmap.close()
      throwIfAborted(signal)
    }
    return { source: bitmap, width: bitmap.width, height: bitmap.height, close: () => bitmap.close() }
  }
  const url = URL.createObjectURL(file)
  try {
    const image = new Image()
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve()
      image.onerror = () => reject(new Error('浏览器无法读取这张图片'))
      image.src = url
    })
    throwIfAborted(signal)
    return { source: image, width: image.naturalWidth, height: image.naturalHeight }
  } finally {
    URL.revokeObjectURL(url)
  }
}

export async function createPreflightPreview(file: File, signal?: AbortSignal): Promise<Blob> {
  const image = await loadImage(file, signal)
  try {
    throwIfAborted(signal)
    const scale = Math.min(1, MAX_PREFLIGHT_EDGE / Math.max(image.width, image.height))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(image.width * scale))
    canvas.height = Math.max(1, Math.round(image.height * scale))
    const context = canvas.getContext('2d')
    if (!context) throw new Error('浏览器无法生成预审预览')
    context.drawImage(image.source, 0, 0, canvas.width, canvas.height)
    return await new Promise<Blob>((resolve, reject) => {
      canvas.toBlob(blob => {
        if (signal?.aborted) reject(new DOMException('Aborted', 'AbortError'))
        else if (blob) resolve(blob)
        else reject(new Error('浏览器无法生成预审预览'))
      }, 'image/jpeg', 0.85)
    })
  } finally {
    image.close?.()
  }
}

const seasons = ['春季', '夏季', '秋季', '冬季']

export function seasonName(raw?: string | null) {
  if (typeof raw !== 'string') return ''
  const value = raw.trim().toLowerCase()
  const index = ['spring', 'summer', 'autumn', 'winter'].indexOf(value)
  return seasons[index] || seasons.find(name => [name, name[0], name[0] + '天'].includes(value)) || ''
}

/** 使用照片上记录的当地月份，避免时区换算跨月。 */
function captureMonth(value: unknown) {
  if (value instanceof Date) return value.getMonth() + 1
  if (typeof value === 'number') return value
  if (typeof value !== 'string') return NaN
  const date = value.trim()
  if (/^\d{1,2}$/.test(date)) return Number(date)
  const parts = /^(\d{4})[-:/](\d{1,2})[-:/](\d{1,2})(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$/.exec(date)
  if (!parts) return NaN
  const [, year, month, day] = parts.map(Number)
  const last = new Date(Date.UTC(year, month, 0)).getUTCDate()
  return day >= 1 && day <= last ? month : NaN
}

export function detectSeasonMonthConflict(capturedAtOrMonth: unknown, selectedSeason?: string | null) {
  const month = captureMonth(capturedAtOrMonth)
  const currentSeason = seasonName(selectedSeason)
  if (!currentSeason || !Number.isInteger(month) || month < 1 || month > 12) return null
  const expectedSeason = month < 3 || month === 12 ? '冬季' : month <= 5 ? '春季' : month <= 8 ? '夏季' : '秋季'
  if (currentSeason === expectedSeason) return null
  const message = `拍摄时间为 ${month} 月，通常是${expectedSeason}。当前选择了${currentSeason}，也可以保留。`
  return { month, expectedSeason, currentSeason, message }
}

/** Canvas 预览会丢弃 EXIF。仅在本机读取 JPEG APP1 中的 DateTimeOriginal，不保存完整元数据。 */
export async function readCaptureMonth(file: Blob): Promise<number | null> {
  try {
    const header = new DataView(await file.slice(0, 256 * 1024).arrayBuffer())
    if (header.getUint16(0) !== 0xffd8) return null
    for (let offset = 2; offset + 4 <= header.byteLength;) {
      const marker = header.getUint16(offset)
      const size = header.getUint16(offset + 2)
      if (size < 2 || marker === 0xffda || marker === 0xffd9) break
      const start = offset + 4
      offset += 2 + size
      if (marker !== 0xffe1 || size < 16 || header.getUint32(start) !== 0x45786966
        || header.getUint16(start + 4) !== 0) continue

      const tiff = new DataView(header.buffer, start + 6, size - 8)
      const little = tiff.getUint16(0) === 0x4949
      if (!little && tiff.getUint16(0) !== 0x4d4d) return null
      const u16 = (pos: number) => tiff.getUint16(pos, little)
      const u32 = (pos: number) => tiff.getUint32(pos, little)
      if (u16(2) !== 42) return null
      function findTag(directory: number, tag: number) {
        const count = u16(directory)
        for (let i = 0; i < count; i++) {
          const entry = directory + 2 + i * 12
          if (u16(entry) === tag) return entry
        }
        return null
      }
      const root = u32(4)
      const exif = findTag(root, 0x8769)
      // 部分导出工具将 DateTimeOriginal 直接写到主目录。
      const original = (exif && findTag(u32(exif + 8), 0x9003)) ?? findTag(root, 0x9003)
      if (!original || u16(original + 2) !== 2 || u32(original + 4) !== 20) return null
      const pos = u32(original + 8)
      if (pos + 20 > tiff.byteLength) return null
      const date = new TextDecoder().decode(new Uint8Array(tiff.buffer, tiff.byteOffset + pos, 19))
      const month = captureMonth(date)
      return month >= 1 && month <= 12 ? month : null
    }
  } catch {
    // 不完整的文件头、异常偏移或浏览器读取失败均不影响预审。
  }
  return null
}
