<template>
  <div class="wrap landmarks">
    <header class="masthead">
      <div>
        <p class="eyebrow">SAKURA LANDMARKS · 北京化工大学</p>
        <h1>北化<span>八景</span></h1>
        <p>从晨光到晚霞，沿着同学们的镜头，重走熟悉的校园。</p>
        <p v-if="data.items.length" class="summary">
          {{ data.items.length }} 处校园地标 · 已收录 {{ data.totalPhotos.toLocaleString('zh-CN') }} 张实拍
        </p>
      </div>
      <nav v-if="data.items.length" aria-label="按地标跳转">
        <a v-for="(item, i) in data.items" :key="item.key" :href="'#spot-' + i" :style="{ '--accent': item.accent }">
          <small>{{ number(i) }}</small>{{ item.name }}
        </a>
      </nav>
    </header>

    <div v-if="loading" class="spread" aria-busy="true" aria-label="正在加载北化八景">
      <div v-for="n in 4" :key="n" class="skeleton" />
    </div>
    <EmptyState v-else-if="!data.items.length"
      :title="failed ? '暂时无法加载北化八景' : '八景图册正在整理中'"
      :description="failed ? '请检查网络连接，稍后再试。' : '地标尚未收录，请稍后回来看看。'"
      :error="failed" action-label="重新加载" @action="load(true)"
    />
    <div v-else class="spread">
      <article v-for="(item, i) in data.items" :id="'spot-' + i" :key="item.key"
        :style="{ '--accent': item.accent, '--tint': item.tint }">
        <div class="caption">
          <span class="ribbon">{{ number(i) }} · {{ item.tag || '校园地标' }}</span>
          {{ item.campus }}
          <span class="count">{{ item.photoCount.toLocaleString('zh-CN') }} 张实拍</span>
        </div>
        <h2>{{ item.name }}</h2>
        <p>{{ item.desc }}</p>
        <div v-if="item.photos.length" class="gallery" :class="{ solo: item.photos.length === 1 }">
          <RouterLink v-for="photo in item.photos" :key="photo.id" :to="'/photo/' + encodeURIComponent(photo.id)">
            <img :src="photo.thumbUrl" :alt="photo.title || item.name" loading="lazy" decoding="async" />
          </RouterLink>
        </div>
        <div v-else class="blank">这里还没有实拍，来记录第一张吧。</div>
        <footer>
          <RouterLink :to="{ path: '/search', query: { q: item.query } }">看全部实拍</RouterLink>
          <RouterLink to="/upload">投稿此地标</RouterLink>
          <RouterLink :to="{ path: '/create', query: { landmark: item.key } }">AI 重绘此景</RouterLink>
        </footer>
      </article>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { fetchLandmarks } from '../api/public'
import EmptyState from '../components/public/EmptyState.vue'

const data = ref<Awaited<ReturnType<typeof fetchLandmarks>>>({ items: [], totalPhotos: 0 })
const loading = ref(true)
const failed = ref(false)
const number = (i: number) => String(i + 1).padStart(2, '0')

async function load(forceRefresh = false) {
  loading.value = true
  failed.value = false
  try {
    data.value = await fetchLandmarks(forceRefresh)
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}
onMounted(() => load())
</script>

<style scoped>
.landmarks { max-width: 1240px; padding-block: clamp(32px, 5vw, 72px) 80px; overflow-wrap: anywhere; }
.masthead { display: flex; flex-wrap: wrap; align-items: end; justify-content: space-between; gap: 28px; margin-bottom: 32px; }
h1, h2 { font-family: var(--display); font-weight: 400; line-height: 1.15; margin: 12px 0; }
h1 { font-size: var(--fs-display); letter-spacing: .04em; }
h1 span { color: var(--sakura); }
p { color: var(--muted); line-height: 1.8; font-size: var(--fs-sm); }
.summary, .eyebrow { color: var(--sakura-deep); font-size: var(--fs-xs); }
.summary { margin-top: 10px; }
nav, .spread { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 24px; }
nav { gap: 12px 24px; width: min(440px, 100%); font-size: var(--fs-sm); }
nav a, .ribbon { border-left: 4px solid var(--accent); padding-left: 10px; }
small { margin-right: 8px; color: var(--muted); }
article, .skeleton {
  min-width: 0; padding: clamp(16px, 2vw, 28px); background: white;
  border: 1px solid var(--line); border-radius: 22px; box-shadow: var(--shadow-soft);
}
article { display: flex; flex-direction: column; scroll-margin-top: calc(var(--nav-h) + 16px); }
.skeleton { height: 420px; background: linear-gradient(120deg, white, var(--sakura-mist), white); }
.caption { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-size: var(--fs-xs); color: var(--muted); }
.ribbon { padding: 6px 12px; background: var(--tint); color: var(--ink); border-radius: 0 12px 12px 0; }
.count { margin-left: auto; }
h2 { font-size: clamp(30px, 3vw, 42px); }
article p { margin-bottom: 20px; }
.gallery, .blank { height: clamp(210px, 23vw, 300px); margin-top: auto; }
.gallery { display: grid; grid-template-columns: 3fr 1fr; grid-auto-rows: minmax(0, 1fr); gap: 6px; }
.gallery a, .blank { min-width: 0; display: grid; place-items: center; border-radius: 10px; background: var(--tint); position: relative; }
.gallery a:first-child { grid-row: 1 / span 3; }
.gallery a:nth-child(2):last-child { grid-row: span 3; }
.gallery a:nth-child(3):last-child { grid-row: span 2; }
.gallery.solo { grid-template-columns: 1fr; }
.gallery img { position: absolute; width: 100%; height: 100%; object-fit: contain; }
.gallery a:hover { outline: 2px solid var(--accent); }
.blank { font-size: var(--fs-sm); color: var(--muted); }
footer { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 18px; font-size: 13px; }
footer a { padding: 10px 14px; border: 1px solid var(--line); border-radius: 99px; }
footer a:first-child { background: var(--sakura-deep); color: white; }
footer a:hover, nav a:hover { text-decoration: underline; text-underline-offset: 4px; }
@media (max-width: 820px) {
  .spread { grid-template-columns: minmax(0, 1fr); }
  footer { gap: 5px; font-size: 12px; }
  footer a { padding: 11px 9px; }
}
</style>
