const link = document.getElementById('work')
const license = document.getElementById('license')
const photo = document.querySelector('img')
const site = 'https://buct-sakura.cn'
async function today() {
  const day = new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 10)
  const key = 'sakura:daily'
  try {
    const cache = JSON.parse(localStorage.getItem(key) || '{}')
    if (cache.day === day) return cache.work
  } catch { /* 缓存损坏时重新获取 */ }
  const res = await fetch(site + '/api/v1/open/random?format=json&cadence=daily&aspect=landscape&only_open=true&allow_fallback=false', {
    credentials: 'omit', referrerPolicy: 'no-referrer'
  })
  if (!res.ok) throw Error()
  const w = await res.json()
  const work = w.is_aigc === false && ['CC0', 'CC-BY-4.0', 'CC-BY-SA-4.0'].includes(w.license)
    ? { id: w.id, title: w.title, author: w.author, license: w.license_name, url: w.license_url }
    : null
  try { localStorage.setItem(key, JSON.stringify({ day, work })) } catch { /* 无缓存仍可展示 */ }
  return work
}
navigator.locks.request('sakura:daily', today).then(work => {
  if (!work) throw Error()
  const id = encodeURIComponent(work.id)
  link.href = site + '/photo/' + id
  link.textContent = '《' + work.title + '》 · ' + work.author + ' · 视觉百花'
  license.textContent = work.license
  if (work.url?.startsWith('https://creativecommons.org/')) license.href = work.url
  photo.alt = work.title
  photo.onload = () => { photo.hidden = false }
  photo.onerror = unavailable
  photo.src = site + '/api/v1/photos/' + id + '/image/variant/1080'
}).catch(unavailable)

function unavailable() {
  photo.hidden = true
  link.href = site + '/'
  license.textContent = ''
  license.removeAttribute('href')
  link.textContent = '今日校园摄影暂不可用 · 前往视觉百花'
}
