export interface UploadCandidate {
  status: 'pending' | 'uploading' | 'success' | 'error'
  preflightStatus: 'queued' | 'running' | 'completed' | 'failed' | 'skipped'
}

export function createPreviewUrl(file: Blob): string {
  return URL.createObjectURL(file)
}

export function releasePreviewUrl(url: string | null): void {
  if (url) URL.revokeObjectURL(url)
}

export function canStartUpload(item: UploadCandidate): boolean {
  return ['pending', 'error'].includes(item.status)
    && ['completed', 'failed', 'skipped'].includes(item.preflightStatus)
}

export function isAbortError(error: unknown): boolean {
  return Boolean(
    error
    && typeof error === 'object'
    && (
      (error as { name?: string }).name === 'AbortError'
      || (error as { code?: string }).code === 'ERR_CANCELED'
      || (error as { __CANCEL__?: boolean }).__CANCEL__ === true
    ),
  )
}
