# 北化每日一景

Chrome Manifest V3 新标签页示例。只访问视觉百花站点的公开接口，不读取标签页、浏览历史、Cookie 或账户。图片由浏览器按站点缓存策略加载。停用或移除扩展即可恢复原来的新标签页。

## 安装

1. 在本目录运行下面的命令。Manifest V3 禁止在扩展页执行内联脚本，这一步把下方代码保存为同目录的独立文件 `newtab.js`。也可以手动复制脚本保存，无需安装依赖。
2. 打开 `chrome://extensions`，开启开发者模式，点击「加载已解压的扩展程序」，选择本目录。
3. 打开新标签页。需站点公开接口允许跨域读取。按北京时间每天首次打开时请求一次 JSON，仅在扩展本地缓存当天的展示字段。点击标题查看原作，点击许可查看条款。接口失败、无可用实景或返回 AI 作品时显示图库入口。

```sh
node -e "const fs=require('node:fs');fs.writeFileSync('newtab.js',fs.readFileSync('README.md','utf8').split('source -->').pop().trim().slice(5,-3).trim()+'\n')"
```

## 本地脚本

<!-- source -->
```js
const link = document.getElementById('work')
const license = document.getElementById('license')
const photo = document.querySelector('img')
const site = 'https://buct-sakura.cn'
async function today() {
  const day = new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 10)
  const key = 'sakura:daily'
  const cache = JSON.parse(localStorage.getItem(key) || '{}')
  if (cache.day === day) return cache.work
  const res = await fetch(site + '/api/v1/open/random?format=json&cadence=daily&aspect=landscape&only_open=true&allow_fallback=false', {
    credentials: 'omit', referrerPolicy: 'no-referrer'
  })
  if (!res.ok) throw Error()
  const w = await res.json()
  const work = w.is_aigc === false && ['CC0', 'CC-BY-4.0', 'CC-BY-SA-4.0'].includes(w.license)
    ? { id: w.id, title: w.title, author: w.author, license: w.license_name, url: w.license_url }
    : null
  localStorage.setItem(key, JSON.stringify({ day, work }))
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
  photo.src = site + '/api/v1/photos/' + id + '/image/variant/1080'
}).catch(() => {
  link.textContent = '今日校园摄影暂不可用 · 前往视觉百花'
})
```
