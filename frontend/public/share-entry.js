(() => {
  const path = document.querySelector('meta[name="sakura-redirect"]')?.content
  if (!path || !/^\/(?!\/)[a-zA-Z0-9_/-]*$/.test(path)) return
  const target = new URL(path, window.location.origin)
  const params = new URLSearchParams(window.location.search)
  for (const key of ['from', 'utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'entry']) {
    const value = params.get(key)
    if (value && /^[a-z_-][a-z0-9_-]{0,31}$/.test(value)) target.searchParams.set(key, value)
  }
  // 只传递本次跳转标记，避免依赖 Referer 或沿用上一条分享的归因。
  try {
    sessionStorage.removeItem('sakura:attr')
    sessionStorage.setItem('sakura:arrival', JSON.stringify({ path, at: Date.now() }))
  } catch { /* 禁用存储时仍可访问目标页 */ }
  window.location.replace(target.pathname + target.search)
})()
