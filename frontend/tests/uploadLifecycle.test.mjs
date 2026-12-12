import test from 'node:test'
import assert from 'node:assert/strict'
import { canStartUpload, createPreviewUrl, isAbortError, releasePreviewUrl } from '../src/utils/uploadLifecycle.ts'

test('preview object URLs are created and released exactly once', () => {
  const created = new Map()
  const revoked = []
  globalThis.URL = {
    createObjectURL(file) {
      const url = `blob:${created.size + 1}`
      created.set(url, file)
      return url
    },
    revokeObjectURL(url) {
      assert.equal(created.has(url), true)
      created.delete(url)
      revoked.push(url)
    },
  }
  const url = createPreviewUrl({ size: 12 })
  releasePreviewUrl(url)
  releasePreviewUrl(null)
  assert.deepEqual(revoked, ['blob:1'])
  assert.equal(created.size, 0)
})

test('only finished or explicitly skipped preflights are uploadable', () => {
  for (const preflightStatus of ['completed', 'failed', 'skipped']) {
    assert.equal(canStartUpload({ status: 'pending', preflightStatus }), true)
  }
  for (const preflightStatus of ['queued', 'running']) {
    assert.equal(canStartUpload({ status: 'pending', preflightStatus }), false)
  }
  for (const status of ['uploading', 'success']) {
    assert.equal(canStartUpload({ status, preflightStatus: 'completed' }), false)
  }
})

test('request cancellation is not treated as an upload failure', () => {
  assert.equal(isAbortError(new DOMException('Aborted', 'AbortError')), true)
  assert.equal(isAbortError({ code: 'ERR_CANCELED' }), true)
  assert.equal(isAbortError({ __CANCEL__: true }), true)
  assert.equal(isAbortError(new Error('network failed')), false)
})
