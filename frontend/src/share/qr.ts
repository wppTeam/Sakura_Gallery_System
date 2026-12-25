import QRCode from 'qrcode'

export function qrModules(text: string) {
  const { modules } = QRCode.create(text, { errorCorrectionLevel: 'M' })
  const size = modules.size + 8
  return Array.from({ length: size }, (_, y) => Uint8Array.from({ length: size }, (_, x) =>
    x >= 4 && y >= 4 && x < size - 4 && y < size - 4 ? Number(modules.get(y - 4, x - 4)) : 0,
  ))
}

// Integer pixels per module, including a four-module quiet zone on all sides.
export function qrCanvas(text: string, maxSize = 240) {
  const rows = qrModules(text)
  const scale = Math.max(1, Math.floor(maxSize / rows.length))
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = rows.length * scale
  const ctx = canvas.getContext('2d')!
  ctx.fillStyle = '#fff'
  ctx.fillRect(0, 0, canvas.width, canvas.height)
  ctx.fillStyle = '#141014'
  rows.forEach((row, y) => row.forEach((dark, x) => {
    if (dark) ctx.fillRect(x * scale, y * scale, scale, scale)
  }))
  return canvas
}
