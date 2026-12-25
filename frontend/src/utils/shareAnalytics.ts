export type ShareDays = 7 | 14 | 30 | 90
export const metrics = [
  { key: 'landing', title: '渠道落地', color: '#c93a63' },
  { key: 'copy', title: '链接复制', color: '#8367bd' },
  { key: 'export', title: '海报与引用包导出', color: '#358296' },
  { key: 'challenge_submit', title: '征集投稿', color: '#b46c23' },
] as const

type Metric = typeof metrics[number]['key']
type Counts = Record<Metric, number>
export type ShareRow = Counts & { source: string; medium: string; campaign: string }

function counts(raw: Partial<Counts> | null | undefined): Counts {
  const result = { landing: 0, copy: 0, export: 0, challenge_submit: 0 }
  for (const { key } of metrics) {
    const value = raw?.[key]
    if (typeof value === 'number' && Number.isSafeInteger(value) && value >= 0) result[key] = value
  }
  return result
}

function label(value: unknown) {
  return typeof value === 'string' && value.trim() ? value.trim() : '未标注'
}

export function normalizeShareAnalytics(raw: unknown, days: ShareDays) {
  const data = raw as { totals?: Counts; items?: ShareRow[] } | null
  const items = (Array.isArray(data?.items) ? data.items : [])
    .filter(row => row && metrics.some(({ key }) => typeof row[key] === 'number'))
    .map(row => ({
      source: label(row.source), medium: label(row.medium), campaign: label(row.campaign),
      ...counts(row),
    }))
  return { days, totals: counts(data?.totals), items }
}

export function groupBySource(items: ShareRow[]) {
  const groups = new Map<string, Counts>()
  for (const row of items) {
    const group = groups.get(row.source) ?? counts(null)
    for (const { key } of metrics) group[key] += row[key]
    groups.set(row.source, group)
  }
  return Array.from(groups, ([source, values]) => ({ source, ...values }))
    .sort((a, b) => b.landing - a.landing || b.export - a.export)
}

export function conversionRate(events: number, landings: number) {
  return landings > 0 ? (100 * events / landings).toFixed(1) + '%' : '—'
}
