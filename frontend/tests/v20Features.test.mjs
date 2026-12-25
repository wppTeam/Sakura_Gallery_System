import test from 'node:test'
import assert from 'node:assert/strict'
import { notificationMeta, notificationPath } from '../src/utils/notification.ts'
import { detectSeasonMonthConflict, readCaptureMonth } from '../src/utils/uploadPreflight.ts'
import { normalizeLandmarks } from '../src/utils/landmarks.ts'
import { normalizeShareAnalytics, conversionRate, groupBySource } from '../src/utils/shareAnalytics.ts'
import { safeApprovalBlocker } from '../src/utils/safeApproval.ts'
import { searchFallbackMessage } from '../src/utils/searchExperience.ts'

test('通知标签与深链覆盖旧版、社区、成长及缺少关联 ID 的情况', () => {
  const labels = {
    photo_approved: '作品过审', photo_rejected: '作品驳回', photo_appeal_accepted: '复核通过',
    photo_appeal_rejected: '复核未通过', permission_granted: '权限授予', system: '系统通知',
    photo_liked: '收到点赞', photo_commented: '作品评论', comment_replied: '评论回复',
    user_followed: '新增关注', photo_remixed: 'AI 二创', first_publish_reward: '首作奖励',
    buct_verified: '北化认证',
  }
  const id = '小李/a?#'
  const encoded = encodeURIComponent(id)
  for (const [type, label] of Object.entries(labels)) {
    const meta = notificationMeta(type)
    assert.equal(meta.label, label)
    assert.ok(meta.icon && meta.tone)
    const target = type === 'buct_verified' ? '/profile' : type === 'user_followed' ? '/u/' + encoded : '/photo/' + encoded
    assert.equal(notificationPath(id, type), target)
    assert.equal(notificationPath(null, type), type === 'buct_verified' ? '/profile' : null)
  }
  assert.equal(notificationPath(id), '/photo/' + encoded)
  assert.equal(notificationPath(''), null)
  assert.equal(notificationMeta('new_type').label, '通知')
})

test('月份跨季按拍摄当地时间判断，覆盖 12 个月与中英文分类', () => {
  const expected = ['冬季','冬季','春季','春季','春季','夏季','夏季','夏季','秋季','秋季','秋季','冬季']
  for (const [i, season] of expected.entries()) {
    const month = i + 1
    assert.equal(detectSeasonMonthConflict(month, season), null)
    const other = season === '春季' ? '夏季' : '春季'
    const conflict = detectSeasonMonthConflict('2026-' + String(month).padStart(2, '0') + '-01T00:01:00+08:00', other)
    assert.equal(conflict.month, month)
    assert.equal(conflict.expectedSeason, season)
    assert.equal(conflict.currentSeason, other)
    assert.ok(conflict.message.includes(season))
  }
  assert.equal(detectSeasonMonthConflict('03', 'Spring'), null)
  assert.equal(detectSeasonMonthConflict('2024:02:29 12:13:01', '夏天').expectedSeason, '冬季')
  assert.equal(detectSeasonMonthConflict(9, '秋'), null)
  for (const invalid of [0, 13, -1, 2.5, NaN, Infinity, '', 'bad', '2025-02-29', '2025-00-01', null, undefined]) {
    assert.equal(detectSeasonMonthConflict(invalid, 'summer'), null)
  }
  for (const invalid of ['', null, undefined, '雨季']) assert.equal(detectSeasonMonthConflict(5, invalid), null)
})

test('本地只取 JPEG DateTimeOriginal，截断的 EXIF 不阻塞上传', async () => {
  const tiff = Buffer.alloc(64)
  tiff.write('II')
  tiff.writeUInt16LE(42, 2)
  tiff.writeUInt32LE(8, 4)
  tiff.writeUInt16LE(1, 8)
  tiff.writeUInt16LE(0x8769, 10)
  tiff.writeUInt32LE(26, 18)
  tiff.writeUInt16LE(1, 26)
  tiff.writeUInt16LE(0x9003, 28)
  tiff.writeUInt16LE(2, 30)
  tiff.writeUInt32LE(20, 32)
  tiff.writeUInt32LE(44, 36)
  tiff.write('2025:09:23 08:00:00', 44)
  const jpeg = new Blob([Buffer.from([255,216,255,225,0,72]), 'Exif\0\0', tiff])
  assert.equal(await readCaptureMonth(jpeg), 9)
  assert.equal(await readCaptureMonth(jpeg.slice(0, 35)), null)
  tiff.writeUInt32LE(26, 4)
  assert.equal(await readCaptureMonth(new Blob([jpeg.slice(0, 12), tiff])), 9)
  assert.equal(await readCaptureMonth(new Blob()), null)
})

test('LandmarksView 去重并保留封面，最多四张，空数据和坏字段安全降级', () => {
  const photo = id => ({ id })
  const convert = row => ({ ...row, thumbUrl: '/thumb/' + row.id })
  for (const raw of [null, {}, { items: {} }, { items: [null, {}] }]) {
    assert.deepEqual(normalizeLandmarks(raw, convert), { items: [], totalPhotos: 0 })
  }
  const place = {
    key: 'lake', name: '镜湖', accent: 'url(bad)', tint: '#fff', photo_count: 16,
    cover_photo: photo('a'), photos: [null, photo('a'), { id: 'ai', aigc: true }, ...['b','c','d','e'].map(photo)],
  }
  const data = normalizeLandmarks({ items: [place, place] }, convert)
  assert.equal(data.totalPhotos, 16)
  assert.equal(data.items.length, 1)
  const item = data.items[0]
  assert.deepEqual(item.photos.map(p => p.thumbUrl), ['/thumb/a', '/thumb/b', '/thumb/c', '/thumb/d'])
  assert.equal(item.query, '镜湖')
  assert.equal(item.tint, '#fff')
  assert.match(item.accent, /^#/)
  const empty = normalizeLandmarks({ items: [{ key: 'x', name: '校园', photos: null }], total_photos: 10 }, convert)
  assert.equal(empty.totalPhotos, 10)
  assert.deepEqual(empty.items[0].photos, [])
})

test('ShareAnalytics 按来源汇总，保留明细并处理零分母、异常计数', () => {
  const data = normalizeShareAnalytics({
    totals: { landing: 20, copy: NaN, export: 3, challenge_submit: -1 },
    items: [{ source: 'wx', landing: 12, export: 1 }, { source: 'wx', landing: 5, export: 2 },
      { landing: 3 }, null, {}],
  }, 14)
  assert.deepEqual(data.totals, { landing: 20, copy: 0, export: 3, challenge_submit: 0 })
  assert.equal(data.items.length, 3)
  const groups = groupBySource(data.items)
  assert.equal(groups[0].landing, 17)
  assert.equal(groups[0].export, 3)
  assert.equal(groups[1].source, '未标注')
  assert.equal(conversionRate(3, 20), '15.0%')
  assert.equal(conversionRate(1, 0), '—')
  assert.deepEqual(normalizeShareAnalytics(null, 7).items, [])
})

test('批量放行仅允许已完成、无告警的普通 L0 实拍，缺少必要证据时跳过', () => {
  const photo = { status: 'pending', privacyLevel: 'normal', isAigc: false }
  const rules = { checked: true, blocked: false, hits: [{ severity: 'info' }] }
  const row = { photoId: 'a', photo, rules, tier: 'L0', suggestedTier: 'L0', safeL0: true, status: 'completed' }
  assert.equal(safeApprovalBlocker(row), null)
  for (const change of [
    { suggestedTier: 'L1' }, { safeL0: false }, { safeL0: undefined },
    { tier: 'L1' }, { tier: 'L2' }, { status: 'failed' }, { finalDecision: 'hold' }, { rules: null },
    { rules: { ...rules, blocked: true } }, { rules: { ...rules, hits: [{ severity: 'warn' }] } },
    { rules: { ...rules, maxSeverity: 'block' } }, { rules: { ...rules, aigcDeclaration: { declared: true } } },
    { photo: { ...photo, status: 'approved' } }, { photo: { ...photo, privacyLevel: 'sensitive' } },
    { photo: { ...photo, isRedacted: true } }, { photo: { ...photo, isAigc: true } },
    { photo: { ...photo, isAigc: null } }, { prefilter: { likelyAigc: true } },
    { prefilter: { hasIdentifiablePerson: true } }, { escalation: { needsHuman: true } },
  ]) assert.ok(safeApprovalBlocker({ ...row, ...change }))
})

test('检索超时与工具回退提供专用提示', () => {
  assert.match(searchFallbackMessage('explainer_failed'), /不影响检索结果/)
  assert.match(searchFallbackMessage('timeout'), /深度检索耗时较长/)
  assert.match(searchFallbackMessage('tool_agent_timeout'), /深度检索耗时较长/)
  assert.match(searchFallbackMessage('tool_agent_fallback'), /切回快速检索/)
})
