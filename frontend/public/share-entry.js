(() => {
  const path = document.querySelector('meta[name="sakura-redirect"]')?.content
  if (!path || !/^\/(?!\/)[a-zA-Z0-9_/-]*$/.test(path)) return
  const target = new URL(path, window.location.origin)
  const params = new URLSearchParams(window.location.search)
  for (const key of ['from', 'utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'entry']) {
    if (params.has(key)) target.searchParams.set(key, params.get(key))
  }
  window.location.replace(target.pathname + target.search)
})()
