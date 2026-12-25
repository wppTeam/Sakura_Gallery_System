<template>
  <n-modal show preset="card" title="小编引用包" style="width:min(94vw,590px)" @update:show="emit('close')">
    <div class="pack">
      <label>使用场景
        <select v-model="scene" :disabled="busy">
          <option value="" disabled>请先选择用途</option>
          <option v-for="(name, key) in scenes" :key="key" :value="key">{{ name }}</option>
        </select>
      </label>
      <label v-if="scene === 'department' && target.works.some(w => w.license === 'BUCT-NC')">
        <input type="checkbox" v-model="confirmed" :disabled="busy" /> 我已确认本次推文为非商业用途
      </label>
      <template v-if="scene">
        <p>最多选择 9 件。ZIP 含展示图、署名、公众号引用 Markdown、授权说明与核验记录。</p>
        <ul>
          <li v-for="{ work, policy } in rows" :key="work.id">
            <label>
              <input type="checkbox" v-model="selected" :value="work.id"
                :disabled="busy || !policy.allowed || (selected.length >= 9 && !selected.includes(work.id))" />
              {{ work.title }} {{ work.aigc ? '· AI 生成' : '' }} · {{ work.author }}
            </label>
            <p><strong>{{ policy.name }}</strong> · {{ policy.note }}</p>
            <button type="button" @click="copy(work.id)">复制作品链接</button>
          </li>
        </ul>
        <button v-if="rows.some(r => r.policy.allowed)" class="btn btn--primary" :disabled="busy || !selected.length" @click="create">
          {{ busy ? '正在核验许可并打包…' : `下载 ZIP（${selected.length} 件）` }}
        </button>
      </template>
    </div>
  </n-modal>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { NModal, useMessage } from 'naive-ui'
import { scenes, citationPolicy, createCitationPack, type Scenario } from '../../share/citationPack'
import type { ShareTarget } from '../../share/templates'
import { buildCleanCanonicalUrl, downloadBlob } from '../../share/links'
import { trackShare } from '../../share/attribution'

const props = defineProps<{ target: ShareTarget }>()
const emit = defineEmits<{ close: [] }>()
const scene = ref<Scenario | ''>('')
const confirmed = ref(false)
const selected = ref<string[]>([])
const busy = ref(false)
const message = useMessage()
const abort = new AbortController()
onBeforeUnmount(() => abort.abort())

const rows = computed(() => props.target.works.map(work => ({
  work, policy: citationPolicy(work.license, scene.value || 'commercial', confirmed.value),
})))
watch(scene, () => { confirmed.value = false })
watch([scene, confirmed], () => {
  selected.value = rows.value.filter(r => r.policy.allowed).slice(0, 9).map(r => r.work.id)
})

async function copy(id: string) {
  const url = buildCleanCanonicalUrl('photo', id)
  try {
    await navigator.clipboard.writeText(url)
    trackShare('copy_ok', 'photo')
    message.success('已复制永久链接')
  } catch { message.info(url) }
}

async function create() {
  if (!scene.value || busy.value) return
  busy.value = true
  try {
    const works = props.target.works.filter(w => selected.value.includes(w.id))
    const blob = await createCitationPack(works, scene.value, confirmed.value, abort.signal)
    abort.signal.throwIfAborted()
    downloadBlob(blob, '视觉百花-引用包.zip')
    trackShare('pack_ready', props.target.kind)
  } catch (err) {
    if (!abort.signal.aborted) message.error((err as Error).message || '打包失败，请重试')
  } finally { busy.value = false }
}
</script>

<style scoped>
.pack { display: grid; gap: 14px; max-height: 72dvh; overflow-y: auto; overflow-wrap: anywhere; }
select { padding: 9px; border-radius: 9px; border: 1px solid #e9c8d3; margin-left: 8px; }
ul { list-style: none; padding: 0; margin: 0; max-height: 41dvh; overflow: auto; }
li { padding-block: 12px; border-top: 1px solid #efd9e1; }
label { font-weight: 600; }
input { accent-color: #b92f5c; }
p { margin: 6px 0; font-size: 13px; color: var(--muted, #785867); }
li button { color: #b92f5c; background: none; border: 0; cursor: pointer; }
</style>
