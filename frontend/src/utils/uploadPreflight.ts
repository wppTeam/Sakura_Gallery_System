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
