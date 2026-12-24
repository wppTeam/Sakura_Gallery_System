<template>
  <section v-if="colors.length" class="palette-kit" aria-label="配色灵感板">
    <div class="pk-head">
      <h3 class="pk-title">配色灵感板</h3>
      <div class="pk-actions">
        <button type="button" class="pk-btn" @click="copyCssVars">复制 CSS</button>
        <button type="button" class="pk-btn" @click="copyPptScheme">复制 PPT 配色</button>
      </div>
    </div>
    <div class="pk-swatches" role="list">
      <button
        v-for="hex in colors"
        :key="hex"
        type="button"
        class="pk-swatch"
        role="listitem"
        :title="`点击复制 ${hex.toUpperCase()}`"
        @click="copyHex(hex)"
      >
        <span class="pk-chip" :style="{ backgroundColor: hex }" />
        <span class="pk-hex">{{ hex.toUpperCase() }}</span>
      </button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { useMessage } from 'naive-ui'

const props = defineProps<{
  colors: string[]
  workTitle?: string
}>()

const message = useMessage()

async function writeText(text: string, okText: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success(okText)
  } catch {
    message.warning('当前浏览器不支持自动复制，请手动选择')
  }
}

function copyHex(hex: string) {
  void writeText(hex.toUpperCase(), `已复制色值 ${hex.toUpperCase()}`)
}

function copyCssVars() {
  const lines = props.colors.map((hex, i) => `  --palette-${i + 1}: ${hex.toUpperCase()};`)
  const css = `:root {\n  /* ${props.workTitle || '视觉百花'} 灵感色卡 */\n${lines.join('\n')}\n}`
  void writeText(css, '已复制 CSS 变量配色')
}

function copyPptScheme() {
  const roles = ['主色调', '辅助色', '强调色', '浅底/平衡色', '深字/对比色']
  const text = [
    `【${props.workTitle || '校园灵感'} PPT 配色方案】`,
    ...props.colors.map((hex, i) => `${roles[i] || `色值 ${i + 1}`}: ${hex.toUpperCase()}`),
  ].join('\n')
  void writeText(text, '已复制 PPT 配色说明')
}
</script>

<style scoped>
.palette-kit {
  padding: 13px 12px;
  border-radius: var(--r-card, 16px);
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
}

.pk-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.pk-title {
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  color: var(--ink, #4a2b35);
}

.pk-actions {
  display: inline-flex;
  gap: 6px;
}

.pk-btn {
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid var(--line, #f3dde5);
  background: var(--sakura-mist, #fff7fa);
  color: var(--sakura-deep, #c93a63);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.18s ease, color 0.18s ease;
}

.pk-btn:hover {
  background: var(--sakura-deep, #c93a63);
  color: #fff;
}

.pk-swatches {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 5px;
}

.pk-swatch {
  display: flex;
  flex-direction: column;
  align-items: center;
  min-width: 0;
  gap: 4px;
  padding: 5px 1px;
  border-radius: 10px;
  border: 1px solid transparent;
  background: transparent;
  cursor: pointer;
  transition: transform 0.16s ease, border-color 0.16s ease;
}

.pk-swatch:hover {
  transform: translateY(-2px);
  border-color: var(--line, #f3dde5);
}

.pk-chip {
  width: 100%;
  height: 30px;
  border-radius: 7px;
  box-shadow: inset 0 0 0 1px rgba(74, 43, 53, 0.12);
}

.pk-hex {
  max-width: 100%;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 10px;
  letter-spacing: -0.02em;
  white-space: nowrap;
  color: var(--muted, #63474f);
}
</style>
