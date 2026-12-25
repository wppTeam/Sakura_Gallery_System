<template>
  <section class="wrap open-api-page">
    <header class="oa-hero">
      <p class="oa-eyebrow">OPEN CREATIVE API · CC BY / CC0</p>
      <h1 class="oa-title">北化开源随机一图 API</h1>
      <p class="oa-sub">
        面向北化同学的免费只读接口：把校园开源摄影与樱花配色直接接入你的个人博客、Notion 封面、GitHub README 或浏览器新标签页。
      </p>
      <div v-if="stats" class="oa-stats">
        <span><strong>{{ stats.total_works }}</strong> 公开作品</span>
        <span><strong>{{ stats.open_cc_works }}</strong> 开源 CC 作品</span>
        <span><strong>{{ stats.total_downloads }}</strong> 累计下载</span>
        <span><strong>{{ stats.creators }}</strong> 活跃创作者</span>
      </div>
    </header>

    <div class="oa-grid">
      <section class="oa-card">
        <h2 class="oa-card-title">参数定制与实时预览</h2>
        <div class="oa-filters">
          <label class="oa-field">
            <span>更新频率</span>
            <select v-model="cadence">
              <option value="daily">每日校园一图</option>
              <option value="random">每次随机</option>
            </select>
          </label>
          <label class="oa-field">
            <span>季节</span>
            <select v-model="season">
              <option value="">不限季节</option>
              <option value="spring">春</option>
              <option value="summer">夏</option>
              <option value="autumn">秋</option>
              <option value="winter">冬</option>
            </select>
          </label>
          <label class="oa-field">
            <span>光线时段</span>
            <select v-model="period">
              <option value="">不限时段</option>
              <option value="dawn">晨</option>
              <option value="noon">昼</option>
              <option value="dusk">暮</option>
              <option value="night">夜</option>
            </select>
          </label>
          <label class="oa-field">
            <span>构图方向</span>
            <select v-model="aspect">
              <option value="">不限方向</option>
              <option value="landscape">横图（封面/壁纸）</option>
              <option value="portrait">竖图（手机）</option>
              <option value="square">方图</option>
            </select>
          </label>
          <label class="oa-field">
            <span>樱色光谱</span>
            <select v-model="palette">
              <option value="">不限色系</option>
              <option value="pink">樱粉</option>
              <option value="gold">金</option>
              <option value="green">绿</option>
              <option value="blue">蓝</option>
              <option value="ink">墨</option>
            </select>
          </label>
        </div>

        <label class="oa-check">
          <input v-model="allowFallback" type="checkbox" />
          <span>默认仅开源池。勾选后无匹配时可预览其他公开作品，仅限站内预览，复制代码仍只使用开源池。</span>
        </label>

        <div class="oa-preview-actions">
          <button type="button" class="btn btn--primary" :disabled="loading" @click="roll">
            {{ loading ? '抽图中…' : cadence === 'daily' ? '预览今日作品' : '随机抽一张预览' }}
          </button>
        </div>

        <p v-if="error" class="oa-error">{{ error }}</p>
        <div v-else-if="sample" class="oa-sample">
          <RouterLink :to="`/photo/${sample.id}`" class="oa-sample-img-wrap">
            <img :src="sample.thumb_url" :alt="sample.title" class="oa-sample-img" />
          </RouterLink>
          <div class="oa-sample-meta">
            <strong>{{ sample.title }}{{ sample.is_aigc ? ' · AI 生成' : '' }}</strong>
            <span>{{ sample.author }} · {{ sample.license_name }}</span>
            <p class="oa-attr">{{ sample.attribution_text }}</p>
          </div>
        </div>
      </section>

      <section class="oa-card">
        <h2 class="oa-card-title">一键复制接入代码</h2>

        <div class="oa-snippet">
          <div class="oa-snippet-head">
            <span>1. 图片直跳 URL（适合 Notion 封面 / 博客头图）</span>
            <button type="button" class="oa-copy" @click="copy(redirectUrl)">复制</button>
          </div>
          <code>{{ redirectUrl }}</code>
        </div>

        <div class="oa-snippet">
          <div class="oa-snippet-head">
            <span>2. GitHub README Markdown 徽章卡片（SVG）</span>
            <button type="button" class="oa-copy" @click="copy(markdownSvg)">复制</button>
          </div>
          <code>{{ markdownSvg }}</code>
          <div class="oa-badge-preview">
            <span class="oa-badge-preview-label">SVG 徽章实时预览</span>
            <img :src="svgUrl" alt="视觉百花随机一图 SVG 徽章预览" class="oa-badge-img" loading="lazy" />
          </div>
        </div>

        <div class="oa-snippet">
          <div class="oa-snippet-head">
            <span>3. JSON 接口（含作品元信息、配色与署名文案）</span>
            <button type="button" class="oa-copy" @click="copy(jsonUrl)">复制</button>
          </div>
          <code>{{ jsonUrl }}</code>
        </div>

        <div class="oa-snippet">
          <div class="oa-snippet-head">
            <span>4. 个人博客背景墙 HTML 代码</span>
            <button type="button" class="oa-copy" @click="copy(blogHtml)">复制 HTML</button>
          </div>
          <details><summary>查看代码</summary><code>{{ blogHtml }}</code></details>
        </div>
        <p class="oa-tip">
          接口按 IP 限流 60 次/分钟；仅返回已审核通过、非人像敏感的公开作品。使用时请遵循作品所标注的 CC 署名协议。
        </p>
      </section>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { fetchOpenRandomWork, fetchOpenStats, type OpenRandomWork, type OpenStats } from '../api/community'

const message = useMessage()
const season = ref('')
const period = ref('')
const aspect = ref('landscape')
const palette = ref('')
const allowFallback = ref(false)
const cadence = ref<'daily' | 'random'>('daily')

const loading = ref(false)
const error = ref('')
const sample = ref<OpenRandomWork | null>(null)
const stats = ref<OpenStats | null>(null)

const origin = computed(() =>
  typeof window !== 'undefined' ? window.location.origin : 'https://buct-sakura.cn',
)

function buildUrl(format: 'json' | 'redirect' | 'svg'): string {
  const params = new URLSearchParams()
  if (season.value) params.set('season', season.value)
  if (period.value) params.set('period', period.value)
  if (aspect.value) params.set('aspect', aspect.value)
  if (palette.value) params.set('palette', palette.value)
  params.set('cadence', cadence.value)
  params.set('only_open', 'true')
  params.set('allow_fallback', 'false')
  params.set('format', format)
  return `${origin.value}/api/v1/open/random?${params.toString()}`
}

const redirectUrl = computed(() => buildUrl('redirect'))
const jsonUrl = computed(() => buildUrl('json'))
const svgUrl = computed(() => buildUrl('svg'))
const markdownSvg = computed(
  () => `[![视觉百花 Sakura Gallery](${svgUrl.value})](${origin.value})`,
)

const blogHtml = computed(() => `<figure style="margin:auto;max-width:960px;background:#fff5f8;padding:16px">
  <img alt="" style="width:100%;max-height:75vh;object-fit:contain">
  <figcaption>正在加载北化校园一图…</figcaption>
</figure>
<script>
(async (card) => {
  const label = card.querySelector('figcaption')
  try {
    const res = await fetch('${jsonUrl.value}', {credentials:'omit',referrerPolicy:'no-referrer'})
    const w = await res.json()
    if (!res.ok || !['CC0','CC-BY-4.0','CC-BY-SA-4.0'].includes(w.license)) throw Error()
    const link = document.createElement('a')
    link.href = '${origin.value}/photo/' + encodeURIComponent(w.id)
    link.textContent = (w.is_aigc ? 'AI 生成 · ' : '') + w.attribution_text
    label.replaceChildren(link)
    const image = card.querySelector('img')
    image.alt = w.title
    image.src = '${origin.value}/api/v1/photos/' + encodeURIComponent(w.id) + '/image/variant/1080'
  } catch { label.textContent = '暂无匹配的校园作品' }
})(document.currentScript.previousElementSibling)
<\/script>`)

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制到剪贴板')
  } catch {
    message.warning('请手动选中复制')
  }
}

let revision = 0
watch([jsonUrl, allowFallback], () => {
  revision++
  sample.value = null
  loading.value = false
  error.value = ''
})

async function roll() {
  const request = ++revision
  loading.value = true
  error.value = ''
  try {
    const work = await fetchOpenRandomWork({
      cadence: cadence.value,
      season: season.value || undefined,
      period: period.value || undefined,
      aspect: aspect.value || undefined,
      palette: palette.value || undefined,
      allow_fallback: allowFallback.value,
    })
    if (revision === request) sample.value = work
  } catch (err: any) {
    if (revision !== request) return
    sample.value = null
    error.value = err?.response?.data?.detail || '暂未找到符合筛选条件的公开作品'
  } finally {
    if (revision === request) loading.value = false
  }
}

onMounted(async () => {
  document.title = '开源 API · 视觉百花 Sakura Gallery'
  try {
    stats.value = await fetchOpenStats()
  } catch {
    // ignore
  }
  void roll()
})
</script>

<style scoped>
.open-api-page {
  padding-top: 32px;
  padding-bottom: 64px;
}

.oa-hero {
  margin-bottom: 28px;
}

.oa-eyebrow {
  margin: 0 0 8px;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.14em;
  color: var(--sakura-deep, #c93a63);
}

.oa-title {
  margin: 0 0 10px;
  font-family: var(--display);
  font-size: clamp(28px, 4vw, 42px);
  color: var(--ink, #4a2b35);
}

.oa-sub {
  margin: 0;
  max-width: 38em;
  color: var(--muted, #63474f);
  line-height: 1.75;
}

.oa-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 16px;
}

.oa-stats span {
  padding: 6px 14px;
  border-radius: 999px;
  background: var(--surface, #fff);
  border: 1px solid var(--line, #f3dde5);
  font-size: 13px;
  color: var(--muted, #63474f);
}

.oa-stats strong {
  color: var(--sakura-deep, #c93a63);
  margin-right: 4px;
}

.oa-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
}

.oa-card {
  padding: 22px;
  border-radius: var(--r-card, 20px);
  background: var(--surface, #fff);
  border: 1px solid var(--line, #f3dde5);
  box-shadow: var(--shadow-soft);
}

.oa-card-title {
  margin: 0 0 16px;
  font-size: 18px;
  color: var(--ink, #4a2b35);
}

.oa-filters {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}

.oa-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  color: var(--muted, #63474f);
}

.oa-field select {
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid var(--line, #f3dde5);
  background: var(--ground, #fff6f9);
  color: var(--ink, #4a2b35);
}

.oa-check {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--muted, #63474f);
  margin-bottom: 14px;
}

.oa-preview-actions {
  margin-bottom: 16px;
}

.oa-error {
  color: var(--sakura-deep, #c93a63);
  font-size: 13px;
}

.oa-sample {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.oa-sample-img-wrap {
  display: block;
  border-radius: 14px;
  overflow: hidden;
  background: var(--sakura-mist, #fff7fa);
}

.oa-sample-img {
  width: 100%;
  max-height: 260px;
  object-fit: contain;
  display: block;
}

.oa-sample-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
  color: var(--muted, #63474f);
}

.oa-sample-meta strong {
  color: var(--ink, #4a2b35);
  font-size: 15px;
}

.oa-attr {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.5;
}

.oa-snippet {
  margin-bottom: 14px;
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--ground, #fff6f9);
  border: 1px solid var(--line, #f3dde5);
}

.oa-snippet-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink, #4a2b35);
}

.oa-copy {
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid var(--sakura-deep, #c93a63);
  background: #fff;
  color: var(--sakura-deep, #c93a63);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.oa-snippet details code { white-space: pre-wrap; max-height: 200px; overflow: auto; }
.oa-snippet code {
  display: block;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: var(--muted, #63474f);
  word-break: break-all;
}

.oa-badge-preview {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--line, #f3dde5);
}

.oa-badge-preview-label {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.06em;
  color: var(--faint, #a58a92);
}

.oa-badge-img {
  display: block;
  max-width: 100%;
  height: auto;
  border-radius: 8px;
}

.oa-tip {
  margin: 12px 0 0;
  font-size: 12px;
  line-height: 1.65;
  color: var(--muted, #63474f);
}

@media (max-width: 820px) {
  .oa-grid {
    grid-template-columns: 1fr;
  }
}
</style>
