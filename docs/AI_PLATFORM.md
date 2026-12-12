# AI 能力说明：审核链路与 Agent 检索

本文档描述视觉百花 Sakura Gallery 的 AI 能力实现：**图片审核**与 **Agent 驱动的图片检索**。
内容与代码同步维护，涉及文件、契约、配置、成本与降级行为。所有 AI 调用统一走
`backend/app/services/ai_client.py`，任何模块不要自己拼 HTTP 请求。

> 合规红线见 `AGENTS.md` §5：AIGC 显式/隐式标识、隐私白名单、肖像权。本文档只讲实现，
> 不放松那些约束。

---

## 1. 总体结构

```
选图 ──> /photos/preflight（小图 + DeepSeek 一次读图，短期保存建议）
                          │ 作者逐图确认/修改
上传请求 ──> photos.upload ──(BackgroundTasks/Celery)──> moderation_worker.run_moderation
                                                              │
                                                              ├─ moderation_rules（原图，0 成本）
                                                              ├─ 复用匹配的预审，或 DeepSeek 快筛
                                                              ├─ deepseek-v4.1-flash 复核（仅 L2/低置信）
                                                              └─ 写 moderation_reviews + ai_usage_events

搜索请求 ──> /api/v1/search?mode=agent ──> agent_search.service.run_agent_search
                                              ├─ planner：deepseek 解析意图（1 次）
                                              ├─ retriever：lexical_search 一条 SQL（必选）+ facets + 可选向量
                                              ├─ explainer：deepseek 生成说明（预算内才调）
                                              └─ 写 agent_search_traces + ai_usage_events
```

- 模型渠道：OpenAI 兼容中转站（`backend/.env` 的 `OPENAI_COMPATIBLE_BASE_URL`），
  文本与视觉默认均为 `deepseek-v4.1-flash-1017`，Qwen 仅作视觉故障备用。
- 重依赖纪律：`torch`/`sentence-transformers`/`pymilvus` 只允许函数内延迟 import；
  默认安装集合（`requirements-base.txt` + `requirements-ai.txt`）不含它们。
  无向量依赖时检索与审核都必须正常降级，不得启动失败。

## 2. 共享原语 `services/ai_client.py`

```python
async def chat_json(db, *, operation, user, system=None, model=None,
                    image_base64=None, image_mime="image/jpeg",
                    max_tokens=1200, temperature=0.1, timeout=None,
                    ref_type=None, ref_id=None, fallback_models=None) -> AIJSONResult
```

- `db` 可为 `None`（此时跳过渠道表查找、预算校验与用量落库，供脚本自检用）。
- 模型选择：显式 `model` > `MODERATION_*_MODEL`/`AGENT_SEARCH_MODEL` 等调用方传入 >
  `AI_VISION_MODEL`（有图）/`AI_TEXT_MODEL`（纯文本）。
- 渠道优先级：数据库 `ai_provider_configs`（启用项）> `.env` 的 `AI_PROVIDER` 配置。
- 预算：`MODERATION_DAILY_CALL_BUDGET` / `UPLOAD_PREFLIGHT_DAILY_CALL_BUDGET` /
  `AGENT_SEARCH_DAILY_CALL_BUDGET`，`0` 表示不限。
  一轮部署建议先设 `1000` 左右，作为渠道扣费失控的熔断（默认值 0，仅因当前用户拍板「无限流」）。
- 重试：超时、429、5xx 重试 `max_retries+1` 次，指数退避上限 4s；4xx 立即失败。
  支持有界跨 provider failover（默认最多 3 个，共享 `AI_FAILOVER_TIMEOUT`）；DB 固定模型渠道
  与请求模型不兼容时跳过，`model_id="*"` 表示多模型网关；4xx/响应信封错误不切，
  当前渠道 JSON 修复仍失败后可继续下一兼容渠道。
  所有事件记录实际 provider/model/source，错误正文与模型隐私输出不落用量错误字段。
- JSON 容错：解析失败自动追加「只输出 JSON」再要一次；空内容/截断时 `max_tokens` 翻倍（上限 8192）。
- 用量：每次调用写一条 `ai_usage_events`（operation/provider/model/tokens/cost/latency/success），
  随调用方事务提交，失败不影响主流程。**不记录 prompt、图片与密钥。**
- 图片编码：`encode_image_base64(path, max_edge=1024, quality=85)`，等比缩小、EXIF 方向纠正、
  **绝不裁切**（Pillow 在函数内 import）。

## 3. 图片审核链路

### 3.1 三层处理

| 层 | 实现 | 成本 | 说明 |
|----|------|------|------|
| 规则前置 | `services/moderation_rules.py` | 0 | 文件存在/体积/格式/可解码/最小长边/极端宽高比；EXIF GPS block；隐私字段 warn；AIGC 软件指纹；16×16 dhash 近重复（回看最近 200 张，汉明距离阈值 `MODERATION_DUPLICATE_HAMMING=5`） |
| 快筛 VLM | `moderation._run_prefilter` | 默认 deepseek-v4.1-flash-1017，Qwen 备用 | 长边 1024 JPEG → 结构化 JSON：`title / description / has_identifiable_person / likely_aigc / sensitive_content / copyright_risk / watermark / text_in_image / suggested_tier(L0/L1/L2) / confidence / reason / caption / tags / facets`；`MODERATION_PREFILTER_MAX_TOKENS=3072` |
| 复核推理 | `moderation._run_escalation` | deepseek-v4.1-flash，仅 L2 或 `confidence<0.6` | 输出 `final_tier / decision(approve/reject/hold) / risk_points / needs_human / reason`；`max_tokens≥3072`，否则思维链吃掉可见输出 |

规则命中 `block`（当前为 EXIF GPS）时**直接** tier=L2、status=completed，不花模型钱。

### 3.2 状态与自动放行

- `ModerationReview.status`：`queued → running → completed|failed`；`tier` 为最终档位。
- **durable queue**：`enqueue_moderation()` 先把 queued 行 commit 到 `moderation_reviews`，
  再尽力用 BackgroundTasks 立即跑（低延迟快路径）。API 进程内嵌 worker 每
  `MODERATION_WORKER_POLL_SECONDS=5s` 秒领取一批（`MODERATION_WORKER_BATCH=3`），
  PG 上 `SELECT … FOR UPDATE SKIP LOCKED` 保证多进程不重复领取；
  `running` 超过 `MODERATION_WORKER_STALE_SECONDS=900` 自动回收为 queued 重跑。
  因此进程重启、部署滚动更新都不会丢待审任务，也不需要 Redis/Celery 常驻服务。
- 自动放行条件：规则无 block + 合并后 tier=L0 + 快筛置信度 ≥ `MODERATION_AUTO_APPROVE_CONFIDENCE=0.8`
  + `MODERATION_AUTO_APPROVE_L0=True` → `photo.status=approved` 并写 `published_at`。
- 其余情况 photo 保持 `pending` 并进入人工队列；`final_decision` 由人工 `approve|reject|hold` 写入。
- 任何 AI 异常：review.status=failed、tier 至少 L1、photo 保持 pending，**绝不把异常抛回上传请求**。

### 3.3 管理端 API（前缀 `/api/v1/admin/moderation`）

鉴权：`get_current_auditor_user`（admin 或 auditor；普通用户 403、匿名 401）。

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/queue?status=&tier=&limit=&offset=` | 每 photo 取最新 review（窗口函数），`limit≤100` |
| GET | `/{photo_id}` | 完整 review（rules/prefilter/escalation/用量） |
| POST | `/{photo_id}/run` | 重跑审核，202，返回 review |
| POST | `/{photo_id}/decision` | body `{decision: approve\|reject\|hold, reason?, final_tier?}`；写 AuditLog + Notification；重复决策 409；hold 保持 pending |
| GET | `/stats?days=` | 各 tier/status 数量、平均延迟、token、成本、当日调用与预算 |
| POST | `/drain?limit=` | 手动消费一批 queued 记录（运维排障；平时内嵌 worker 自动轮询） |

队列契约（前端使用）：

```jsonc
{
  "items": [{
    "id": "...", "photo_id": "...", "status": "completed", "tier": "L2",
    "suggested_tier": "L2", "final_decision": null,
    "rules": {"hits": [{"code": "exif_gps_present", "severity": "block", "detail": "..."}]},
    "prefilter": {"has_identifiable_person": true, "confidence": 0.85, "reason": "..."},
    "escalation": {"decision": "hold", "needs_human": true, "reason": "..."},
    "provider": "openai_compatible", "model_id": "deepseek-v4.1-flash-1017",
    "latency_ms": 7151, "prompt_tokens": 2322, "completion_tokens": 560, "cost_usd": 0.00064,
    "photo": {
      "id": "...", "title": "...", "status": "pending",
      "thumb_url": "/api/v1/photos/{id}/image/thumbnail",
      "uploader": {"username": "jackwpp", "display_name": "王海翔"},
      "width": 2924, "height": 4444
    }
  }],
  "total": 1, "limit": 20, "offset": 0
}
```

- `uploader` 只含 `username`/`display_name`（公开身份），**永不返回学号与真实姓名**。
- 缩略图端点对 `pending` 照片要求鉴权，`<img>` 需自行拼 `?access_token=`（前端 `getPhotoUrl` 已处理）。
- 状态徽章：L0 免审直发 / L1 精选需评审 / L2 强制前审（涉可识别人物、疑似侵权或深伪）。

### 3.4 实测（本地中转站，2026-11-23）

| 样本 | 结果 | 耗时 | 用量 | 成本 |
|------|------|------|------|------|
| clean 图（无 EXIF 问题） | 快筛 L1、confidence 0.85，不触发复核 | 4.04s | 1431 + 123 tok | $0.000374 |
| 带 GPS 图 | 规则 block → L2 completed，0 次模型调用 | <0.1s | 0 | $0 |
| 多人可辨图（seed 演示） | 快筛 L2 人像 → 复核 hold/needs_human | 7.15s（含复核） | 2322 + 560 tok | $0.00064 |

结论：大多数 L0/L1 样本 1 次视觉调用（约 4s）；只对 L2/低置信付第二次推理调用。
1000 张混合样本按 15% 走复核估算约 **2.1 元**（快筛 1.4 元 + 复核 0.6 元，估算值）。

### 3.5 审核即打标（auto_tagging，2026-11-24）

审核快筛的提示词里同时要求模型输出三个打标字段，**同一次视觉调用**顺带完成
「标签 + 分类 + 一句话描述」，不额外花钱：

| 字段 | 落库位置 | 说明 |
|------|----------|------|
| `tags` | `tags` + `photo_tags` | 3–6 个中文名词，去重/去噪（摄影、照片等黑名单），已有别名复用 |
| `facets` | `photo_classifications` | 只允许 taxonomy 中 active + selectable 的节点名（季节/校区/题材/植物/自然现象/景观/楼宇/表现手法） |
| `caption` | `photos.exif_data["_ai_caption"]` | 一句话客观描述，供详情页/检索摘要 |

要点：

- 提示词注入**分类目录**（`build_taxonomy_catalog()` 从 DB 生成，进程内缓存 10 分钟），
  模型只从平台既有词表里选，避免自造词；
- 落库带幂等：重复审核同一张图不会重复加标签，只有新建关联才加 `tags.usage_count`；
- 审核记录里的 `rules.auto_tagging` 摘要：`tags`/`facets` 是**调用后作品上实际生效**的
  标签与分类，`applied` 表示「作品当前已带有 AI 标签/分类」，`applied_now` 表示「本次是否
  新增写入」，`added_tags`/`added_facets` 是本次新增部分（幂等重跑时 `applied=true`、
  `applied_now=false`，管理端据此显示「已写入作品」而不是「本次无新增」）；
- 打标失败只记 warning，审核结论照常返回；
- 开关 `MODERATION_AUTO_TAGGING`（默认 true），标签上限 `AUTO_TAGGING_MAX_TAGS`（默认 6）；
- 存量作品回填：`cd backend && .venv/bin/python ../scripts/backfill_auto_tags.py --dry-run`
  （每次调用约 2k tokens / $0.0006，63 张约 ¥0.03）。

### 3.6 选图预审与上传复用（2026-12-10）

- `POST /api/v1/photos/preflight` 需登录，接收前端生成的长边 ≤1024 JPEG 小图；
  服务端重新校验/转码，图片只在内存处理，不公开、不落盘。一次 DeepSeek 调用返回
  标题、描述、标签、分类和风险建议。用户/IP 限流、进程并发上限和独立日预算均可配置。
- `upload_preflights` 保存用户、dHash、结构化结果、模型用量、24h 过期时间和最终 photo_id；
  过期记录在下一次预审时清理。AI 失败返回 `status=failed`，前端允许手工填写、重试或跳过。
- 原图限制为单张 20MB、每批 20 张；预审仅上传前端压缩的小图。前端用 object URL 预览，
  移除/清空/卸载时释放，bitmap 用完关闭；最多同时解码 2 张预审图，不把大图转成 Data URL 常驻。
- 每张预审可独立取消，代次校验防止旧请求覆盖重试结果；completed/failed/skipped 均可手工确认后提交，
  queued/running 只等待当前图片，先完成的可以先正式上传。失败或跳过绝不绕过正式审核。
- `POST /photos/upload` 新增可选 `preflight_id` 与 `tags`（JSON 数组）。后端校验预审属于本人、
  未完成消费且未过期，并要求正式图 dHash 与预审图的汉明距离 ≤
  `UPLOAD_PREFLIGHT_DHASH_THRESHOLD=5`；满足才复用，否则正常调用快筛。
- 复用只是省去第二次 VLM：原图文件/EXIF/GPS/AIGC/查重规则仍完整执行。作者确认后的
  标题、描述、tags 与已有分类优先，审核打标不覆盖作者输入。审核记录 `rules.preflight`
  保存复用证据；AI 用量只在预审时记一次。
- 新上传不再重复创建旧 `AIAnalysisTask`；历史任务与管理端仍保留。`processing_status`
  由审核链路写为 `processing/completed/failed`，无 AI 时为 `manual`。

## 4. Agent 驱动检索

### 4.1 流程（`services/agent_search/`）

1. **planner**：`chat_json(operation="agent_search.plan")` 把自然语言解析成
   `{keywords, filters{season,category,campus,...}, semantic_query, needs_clarification,
   clarify_question, expected_facets}`；失败回退为关键词直检（heuristic）。
2. **retriever**：`lexical_search` 一条 SQL 完成过滤+打分+分页（PG：`tsvector ts_rank_cd`
   + `pg_trgm similarity` + `ILIKE` + 结构化过滤；SQLite 降级为 `LIKE`），另加 facet 聚合。
   向量检索使用百炼 `multimodal-embedding-v1` + `photo_embeddings`（PG bytea）+ numpy 余弦；
   候选只含 approved 非敏感作品，词法/向量按加权 RRF 融合。配置或调用异常时只保留词法结果，
   fast 模式不调用远程 embedding。
3. **explainer**：有结果且 `AGENT_SEARCH_EXPLAIN=true` 时生成 1–3 句中文说明；
   `AGENT_SEARCH_LATENCY_BUDGET_MS=3000` 预算内才调用，否则用确定性兜底文案，
   step 标 `skipped:latency_budget`。
4. **trace**：`AGENT_SEARCH_TRACE_ENABLED=true` 时落 `agent_search_traces`
   （query/intent/facets/steps/result_count/clarify/explanation/用量），供排障。
5. 全程 try/except 降级到纯词法 `fast`，**绝不 500**。

### 4.2 API（前缀 `/api/v1/search`）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/search?q=&mode=agent\|fast&limit=&offset=&season=&category=&campus=&tag=` | 默认 agent；`AGENT_SEARCH_ENABLED=false` 时强制 fast；limit≤100；兼容旧字段 |
| GET | `/search/facets?q=&season=&campus=&category=&tag=` | 命中集合的 season/category/campus/tag 计数 |
| GET | `/search/suggest?q=&limit=` | 标签/标题/taxonomy 补全（`pg_trgm`，limit≤10） |
| GET | `/search/traces/{trace_id}` | 检索轨迹，仅管理员 |

`/search` 返回要点：`results[]`（photo_id/id/kind/score/tags/classifications/matched_fields/
match_reason/title/author/thumb_url/width/height/aspect_ratio/season/category/campus/is_aigc/
blurhash/created_at/published_at）、`total`、`query_time_ms`、`search_mode`、
`fallback_reason`、`index_version`、`explanation`、`steps[]`、`intent`、`facets`、
`clarify`/`clarify_options`、`trace_id`。

### 4.3 实测（PG 63 张 / approved 57，本地 uvicorn）

- `mode=fast`：端到端 **21–50ms**（query_time_ms 17–49ms），`index_version="pg_trgm+tsvector"`。
- `mode=agent`（"校园里春季开的花"）：HTTP 200，端到端 **2.2s**；
  planner ≈1.96s、lexical ≈96ms、facets ≈29ms、vector skipped、explainer 因预算跳过。
- 未做延迟预算时 agent 约 5.0s（planner 2.0s + explainer 2.85s 串行）；
  如需要 LLM 说明可调大 `AGENT_SEARCH_LATENCY_BUDGET_MS`，代价约 +3s。
- 数据集无「樱花」tag 时返回 0 + 澄清建议（suggest 给出 taxonomy 樱花/樱花苑），属预期行为。

## 5. 数据表

| 表 | 用途 | 关键字段 |
|----|------|----------|
| `moderation_reviews` | 每张照片的审核记录（可多次） | photo_id, status, tier, suggested_tier, rules/prefilter/escalation(JSON), final_decision, final_tier, reviewer_id, provider, model_id, latency_ms, tokens, cost_usd, error |
| `upload_preflights` | 投稿小图预审与复用凭证 | user_id, photo_id, status, dhash, result(JSON), model/用量, expires_at, consumed_at |
| `ai_usage_events` | 所有 AI 调用的用量与成本 | operation, provider, model_id, source, ref_type/ref_id, prompt/completion/total_tokens, cost_usd, latency_ms, success, error |
| `agent_search_traces` | Agent 检索轨迹 | trace_id(unique), query, intent/facets/steps(JSON), result_count, clarify, explanation, model_id, latency_ms, total_tokens, cost_usd, error |

### 5.1 成本与用量观测

`GET /api/v1/admin/ai/usage?days=7&recent_limit=20`（仅 admin）直接对 `ai_usage_events`
做聚合，返回 `totals`（calls/success/failed/tokens/cost_usd/avg_latency_ms）、
`by_day`、`by_operation`、`by_model` 三个分布与 `recent` 最近事件。

用途：核对 `AI_MODEL_PRICES` 与实际单价是否一致（`cost_usd / total_tokens`）、
发现某条链路（快筛 vs 复核 vs 检索规划）成本异常、观察失败率与时延。
实现 `backend/app/api/v1/endpoints/admin_ai.py`，测试 `backend/tests/test_admin_ai_usage.py`。

迁移：`d8e9f0a1b2c3`（三表 + PG `pg_trgm` + photos.search_tokens/search_vector + GIN 索引）、
`e9f0a1b2c3d4`（`sakura_search_tokens()` 函数 + `photos` BEFORE INSERT/UPDATE 触发器，
自动维护 `search_tokens`，中文按汉字二元组分词）、`f0a1b2c3d4e5`（users 增加
username/display_name 公开身份列）。

## 6. 配置项（`backend/.env` / `core/config.py`）

```ini
# 渠道
AI_PROVIDER=openai_compatible
OPENAI_COMPATIBLE_BASE_URL=http://<relay>/v1
OPENAI_COMPATIBLE_API_KEY=<key>
AI_VISION_MODEL=deepseek-v4.1-flash-1017
AI_TEXT_MODEL=deepseek-v4.1-flash-1017
AI_TIMEOUT=60
AI_MAX_RETRIES=2

# 审核
MODERATION_ENABLED=true
MODERATION_AUTO_APPROVE_L0=true          # L0 高置信免审
MODERATION_AUTO_APPROVE_CONFIDENCE=0.8
MODERATION_ESCALATION_CONFIDENCE=0.6     # 低于该置信度才复核
MODERATION_DAILY_CALL_BUDGET=0           # 0=不限；建议线上设上限做熔断
MODERATION_DUPLICATE_HAMMING=5
MODERATION_AUTO_TAGGING=true            # 审核即打标（同一次快筛输出标签/分类）
AUTO_TAGGING_MAX_TAGS=6
UPLOAD_PREFLIGHT_CONCURRENCY=2
UPLOAD_PREFLIGHT_TTL_SECONDS=86400
UPLOAD_PREFLIGHT_USER_LIMIT=30            # 每用户每 10 分钟
UPLOAD_PREFLIGHT_DAILY_CALL_BUDGET=0      # 0=不限，线上可设熔断
UPLOAD_PREFLIGHT_DHASH_THRESHOLD=5

# 检索
AGENT_SEARCH_ENABLED=true
AGENT_SEARCH_MODEL=                      # 空=AI_TEXT_MODEL
AGENT_SEARCH_EXPLAIN=true
AGENT_SEARCH_LATENCY_BUDGET_MS=3000
AGENT_SEARCH_TRACE_ENABLED=true
AGENT_SEARCH_DAILY_CALL_BUDGET=0
```

完整清单见 `backend/.env.example`。旧 Ollama 兼容项保留但不再推荐。

## 7. 降级矩阵

| 故障 | 审核行为 | 检索行为 |
|------|----------|----------|
| 渠道超时/5xx | 重试后失败 → review.failed，photo 保持 pending 进人工 | 降级 fast 词法检索，`fallback_reason` 说明 |
| 429/限流 | 同上，不阻塞上传 | 同上 |
| JSON 解析失败 | 当前渠道自动重试一次；仍失败可在总时限内切备用渠道，最终失败按 failed 处理 | planner 同样走有界备用渠道，最终回退 heuristic |
| 超预算 | 抛 `AIBudgetExceeded`，按 failed 进人工 | 跳过 planner/explainer，走 fast |
| 无 torch/pymilvus | 无影响 | vector step `skipped:no_vector_dep` |
| 数据库异常 | worker 内捕获，不抛出到请求 | 返回 503/空结果，不 500 泄漏栈 |

## 8. 本地验证

```bash
cd backend
.venv/bin/alembic upgrade head                 # 仅 PostgreSQL；全新 SQLite 由应用启动自动建表
.venv/bin/python scripts/check_ai.py          # 渠道自检：文本 + 视觉各一次
.venv/bin/python -m pytest -q                 # 全量测试
.venv/bin/uvicorn app.main:app --port 8001    # 真机
curl 'http://127.0.0.1:8001/api/v1/search?q=花&mode=fast&limit=2'
# 审核队列（需 admin/auditor 登录 token）
curl -H "Authorization: Bearer $TOKEN" \
  'http://127.0.0.1:8001/api/v1/admin/moderation/queue?limit=5'
```

后台执行：入队即落库（durable queue），随后 BackgroundTasks 快路径立即跑，
API 进程内嵌 worker 每 5s 兜底轮询。**不需要** Redis/Celery 或独立 worker 容器；
2c4g 上多 uvicorn worker 由 PG `FOR UPDATE SKIP LOCKED` 保证不重复领取。

**durable queue 重启恢复实测（2026-11-23，真实 PG）**：

1. 停掉 8001；
2. 直接向 `moderation_reviews` 插入一条 `status='queued'` 的记录（模拟崩溃前已入队、快路径丢失）；
3. 重启 uvicorn → worker 日志出现 `SELECT … FOR UPDATE SKIP LOCKED`，约 6s 后该记录
   `status=completed`，真实走完 qwen3-vl-plus 快筛（2860ms / 1483+111 tokens / $0.000364），
   并在 `ai_usage_events` 落一行；
4. `POST /api/v1/admin/moderation/drain?limit=2`（auditor token）返回 `{"ok":true,"processed":0}`
   —— 队列已被 worker 自动清空，符合预期。

验证方法：`docker exec sakura-dev-pg psql -U sakura -d sakura_gallery -c "select id,status,tier,latency_ms from moderation_reviews order by created_at desc limit 5"`

**上传链路（durable enqueue）实测**：`POST /api/v1/photos/upload`（900×600 JPEG）返回 201 后，
`moderation_reviews` 立即可见 `queued`；约 2s 变 `running`、4s 变 `completed|L0`
（qwen3-vl-plus 2620ms / $0.000342），photo 随之自动 `approved`——说明「先落库、再快路径 / worker 兜底」
在真实上传路径上生效。

## 9. 已知限制与后续

1. **AIGC 法定标识（已落地，M2 完成）**：上传 `aigc_declared` 必填（缺失 400）、
   `photos.is_aigc/aigc_label/aigc_meta/label_written` 四列（迁移 `b1c2d3e4f5a6`）、
   公开响应出 `is_aigc/kind/aigc_label/aigc_meta`、下载副本写 XMP 隐式标识并回写 `label_written`。
   已知边界：GIF 暂不支持写入（降级 `X-AIGC-Implicit-Label: unsupported-format`）；JPEG / PNG / WebP 均支持；
   客户端声明的 MIME 与真实字节不一致时按文件头嗅探（PNG 上传标 .jpg 也能正确写 iTXt）。
2. 规则层目前不自动通知上传者「GPS 已剥离/请移除 EXIF」，只在审核结果里提示。
3. 公开照片响应暂无 `uploader` 对象（详情页作者用 `author` 字段）；公开身份列已就绪，
   后续在列表/详情序列化中补 `uploader:{username,display_name}`（注意 N+1，建议 join）。
4. 向量检索使用百炼多模态向量 + PG bytea + numpy；作品量 >2 万条再评估 pgvector HNSW
   （见 `docs/research/2026-11-23-agentic-image-search.md`）。
5. 前端审核队列的批量通过、Agent 意见与人工终判分层已交付（`frontend/src/views/admin/PhotoReview.vue`），
   批量通过暂只对 L0 高置信度样本开放；更细的操作体验仍可继续打磨。
6. **审核队列重试边界**：worker 领取后按 `MODERATION_RETRY` 重试，仍失败则 `status=failed`、
   photo 保持 pending 等人工，不会无限重试烧钱；AI 渠道完全不可用时照片会停在待人工队列
   （前端展示 AI 失败原因），恢复渠道后可在管理端逐张 `POST /{photo_id}/run` 重跑。
   手动清积压用 `POST /moderation/drain`；若长期关闭内嵌 worker（`MODERATION_WORKER_EMBEDDED=false`），
   必须自备消费进程，否则 queued 记录会一直堆积（不会丢，但不会自动前进）。

## 10. 2c4g 性能与部署约束

AI 链路不得破坏小机器假设（详细部署见 [`docs/DEPLOY_2C4G.md`](DEPLOY_2C4G.md)）：

- **审核后台执行、不阻塞上传**：上传端点只做一次 `enqueue_moderation()`；AI 调用走异步 httpx，
  规则层的 Pillow 解码 + dHash 用 `asyncio.to_thread` 丢线程池；客户端断开/渠道超时都只降级，不抛回上传。
- **检索有延迟预算**：`AGENT_SEARCH_LATENCY_BUDGET_MS=3000`，评分/解释超预算就跳过 LLM 解释、
  用确定性中文兜底；任何 AI 异常降级 `mode=fast` 纯 SQL 检索，绝不 500。
- **渠道单点熔断**：`MODERATION_DAILY_CALL_BUDGET` / `AGENT_SEARCH_DAILY_CALL_BUDGET`
  按 operation 前缀做日调用闸门（0 = 不限），渠道抖动时先保上传与浏览可用。
- **没有额外常驻服务**：不引入 Redis/Celery/Milvus/torch 作为必装依赖；
  审核 worker 与 uvicorn 同进程（可换独立 worker），检索只依赖 PG `pg_trgm` + `tsvector`。
- **成本可见**：每次调用写 `ai_usage_events`，管理端 `GET /api/v1/admin/moderation/stats`
  可看各 tier 数量、平均延迟、tokens 与 USD 成本。

## 11. AIGC 法定标识链路（M2）

法规：《人工智能生成合成内容标识办法》（2025-09-01 施行）。四件套对应实现：

| 义务 | 实现位置 | 关键行为 |
|------|----------|----------|
| ① 上传强制声明 | `backend/app/api/v1/endpoints/photos.py` upload 端点 | `aigc_declared` 必填 Form（缺失 400）；true 时记录 `aigc_meta`；false 却传 AI 字段 → 400 |
| ② 显式角标 + 详情说明 | `photo` 四列 + `_public_aigc_meta()` + 前端 `components/detail/*`、`PhotoCard.vue` | 公开响应 `is_aigc/kind/aigc_label/aigc_meta`；`prompt` 仅 `prompt_public=true` 时公开 |
| ③ 下载文件隐式标识 | `backend/app/services/aigc_labeling.py` + `_aigc_download_response()` | JPEG APP1 XMP / PNG iTXt，按文件头嗅探格式；不改库内原图；头 `X-AIGC-Label`/`X-AIGC-Implicit-Label` |
| ④ 图生图/换脸限制 | upload 校验 + `moderation._apply_aigc_declaration_policy()` | 无 `consent_confirmed=true` → 400；声明 AIGC 抬到 ≥L1，img2img/换脸 → L2；AIGC 不自动放行 |

XMP 字段（自定义命名空间 `https://sakura.buct.edu.cn/ns/aigc/1.0/`）：
`xmp:Label`=「AI 生成」、`xmpMM:DocumentID=sakura:work:{id}`、`dc:creator`（display_name/username/author）、
`sakura:IsAIGC/WorkID/LabeledAt/Model/Provider/Prompt(可选)/SourceWorkID(可选)/FaceSwap(可选)`。

真实链路实测（2026-11-23，本机 8001 + 百炼 qwen-image-3.0-pro 生成样张）：

- 生成 → 声明上传（`aigc_declared=true`、model/provider/prompt_public=true）→ 201，`is_aigc=true`、`aigc_label=AI 生成`；
- 审核：规则 + 快筛 qwen3-vl-plus 3.33s / $0.000366，`rules.aigc_declaration` 证据完整，tier=L1；
- 人工 approve 后公开详情返回 `is_aigc/kind/aigc_label/aigc_meta`，私有 prompt 不外泄；
- 下载：`Content-Type: image/png`（按嗅探纠正）、`X-AIGC-Implicit-Label: xmp`、
  `Content-Disposition: attachment`，字节内含完整 XMP，`label_written=true` 已回写。
- 单元/集成测试：`backend/tests/test_aigc_labeling.py` 16 passed；全量 `pytest -q` 120 passed。

检索侧同步：`GET /api/v1/search` 的结果项也带 `is_aigc` / `aigc_label` / `kind`（`aigc`），
Agent 检索卡片能直接显示「AI 生成」角标；`lexical_search.SearchHit` 与两种方言 SQL 均已带上该列。

已知限制：GIF 暂不支持隐式写入（下载时头标 `unsupported-format`，文件原样）；JPEG / PNG / WebP 均支持（WebP 写 RIFF `XMP ` chunk）；
XMP 写入在下载时进行（同一作品重复下载会重新写），未缓存带标识的副本（后续可加派生文件缓存）。

## 12. 创作台可靠性与公共浏览（2026-12-10）

- 提交百炼任务后立即持久化 `provider_task_id`；内嵌 worker 原子领取 queued，启动时接管已有
  渠道 ID 的 running 任务，只查询原任务，不重复提交；终态条件更新保证并发恢复只记一次用量。
- `POST /aigc/prompt-polish` 提供登录限流的提示词润色，返回可编辑结果与保留要点，不扣生图额度。
- 成功/失败草稿分别按 `AIGC_DRAFT_SUCCESS_RETENTION_DAYS=7` /
  `AIGC_DRAFT_FAILED_RETENTION_DAYS=3` 清理；严格限制 `generated/<记录 id>` 路径，不触碰已发布作品。
- `/aigc` 与 `GET /photos/public?kind=aigc` 提供公共作品浏览；只含 approved 非敏感作品，
  提示词仅在 `prompt_public=true` 时返回。
