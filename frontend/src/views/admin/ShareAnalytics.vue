<template>
  <section class="analytics">
    <header>
      <h1>分享渠道归因</h1>
      <n-space>
        <n-radio-group v-model:value="days" size="small">
          <n-radio-button v-for="d in [7, 14, 30, 90]" :key="d" :value="d">近 {{ d }} 天</n-radio-button>
        </n-radio-group>
        <n-button size="small" secondary :loading="loading" @click="load">刷新</n-button>
      </n-space>
    </header>
    <n-alert type="info" :bordered="false">
      仅按日匿名汇总有限的渠道类别，不采集个人 IP、账号或 UA。转化率按事件次数计算，同一次落地可能产生多次操作。
    </n-alert>
    <n-skeleton v-if="loading" height="180px" />
    <n-alert v-else-if="failed" type="error">
      渠道数据加载失败，请稍后重试。
      <template #action><n-button size="small" @click="load">重试</n-button></template>
    </n-alert>
    <template v-else-if="data">
      <div class="totals">
        <n-card v-for="metric in metrics" :key="metric.key" size="small">
          <n-statistic :label="metric.title">
            <span :style="{ color: metric.color }">{{ data.totals[metric.key].toLocaleString('zh-CN') }}</span>
          </n-statistic>
          <small v-if="metric.key === 'export' || metric.key === 'challenge_submit'">
            落地 → {{ metric.key === 'export' ? '导出' : '投稿' }}
            {{ conversionRate(data.totals[metric.key], data.totals.landing) }}
          </small>
        </n-card>
      </div>
      <n-card title="渠道对比" size="small">
        <n-empty v-if="!groups.length" description="本时段尚无渠道记录" />
        <template v-else>
          <n-space>
            <span v-for="metric in metrics" :key="metric.key" class="legend">
              <i :style="{ backgroundColor: metric.color }" />{{ metric.title }}
            </span>
          </n-space>
          <div v-for="row in groups" :key="row.source" class="chart">
            <strong>{{ row.source }}</strong>
            <div>
              <div v-for="metric in metrics" :key="metric.key" class="bar">
                <svg width="100%" height="9" aria-hidden="true">
                  <rect height="9" rx="3" :width="row[metric.key] / maximum * 100 + '%'" :fill="metric.color" />
                </svg>
                <span><span class="sr-only">{{ metric.title }}</span>{{ row[metric.key].toLocaleString('zh-CN') }}</span>
              </div>
            </div>
          </div>
        </template>
      </n-card>
      <n-card title="渠道明细" size="small">
        <n-data-table :columns="columns" :data="data.items" :pagination="{ pageSize: 15 }" :scroll-x="800" size="small" />
      </n-card>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { DataTableColumns } from 'naive-ui'
import { fetchShareAnalytics } from '../../api/shareAnalytics'
import { conversionRate, groupBySource, metrics, type ShareDays, type ShareRow } from '../../utils/shareAnalytics'

const days = ref<ShareDays>(7)
const loading = ref(false)
const failed = ref(false)
const data = ref<Awaited<ReturnType<typeof fetchShareAnalytics>>>()
const groups = computed(() => groupBySource(data.value?.items ?? []))
const maximum = computed(() => Math.max(1, ...groups.value.flatMap(row => metrics.map(m => row[m.key]))))
const columns: DataTableColumns<ShareRow> = [
  { title: '来源', key: 'source' },
  { title: '媒介', key: 'medium' },
  { title: '活动', key: 'campaign' },
  { title: '落地', key: 'landing', sorter: (a, b) => a.landing - b.landing, defaultSortOrder: 'descend' },
  { title: '复制', key: 'copy' },
  { title: '导出', key: 'export', sorter: (a, b) => a.export - b.export },
  { title: '征集投稿', key: 'challenge_submit' },
]

let sequence = 0
async function load() {
  const current = ++sequence
  loading.value = true
  failed.value = false
  try {
    const result = await fetchShareAnalytics(days.value)
    if (current === sequence) data.value = result
  } catch {
    if (current === sequence) failed.value = true
  } finally {
    if (current === sequence) loading.value = false
  }
}
watch(days, load, { immediate: true })
</script>

<style scoped>
.analytics { max-width: 1440px; margin: auto; display: flex; flex-direction: column; gap: 16px; }
header { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
h1 { font-size: 24px; font-weight: 700; }
.totals { display: grid; gap: 12px; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); }
.legend, small { font-size: 12px; color: var(--muted); }
.legend i { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 6px; }
.chart { display: grid; grid-template-columns: minmax(72px, 18%) minmax(0, 1fr); align-items: center; gap: 16px; padding: 12px 0; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
.bar { display: grid; grid-template-columns: minmax(0, 1fr) 6em; align-items: center; font-variant-numeric: tabular-nums; text-align: right; font-size: 12px; }
</style>
