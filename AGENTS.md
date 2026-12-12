# 视觉百花 Sakura Gallery — 开发指南

> 北化学生自建的**开源创作资源共享平台**。前身是内部校园媒体资产管理系统（视觉北化 / Visual BUCT），
> 现重定位为面向学生自助发布的开放平台。
>
> **本文件不含任何凭据。** 服务器地址、SSH 账号、sudo 口令、数据库与对象存储密钥一律不写入仓库。
> 运维凭据存本地未跟踪文件或密码管理器；旧版 AGENTS.md 曾明文记录这些，已在本次重写中移除。

---

## 1. 定位与内容类型

不是图库，是**创作资源共享站**。三类内容共用一套发布、检索、互动与授权机制：

| kind | 说明 | 第一版优先级 |
|------|------|-------------|
| `photo` | 校园摄影作品 | **主** |
| `aigc` | AI 生成图像 | **主** |
| `template` | PPT 等模板素材 | 次（做，但排在后面） |

设计取向：**樱花粉柔色系 + 二次元**。结构综合 Unsplash 的影像优先与真实宽高比瀑布流。
详见 [`design/DIRECTION.md`](design/DIRECTION.md)。

## 2. 架构

```
前端 Vue 3 + Vite + TS + Naive UI + Tailwind 4（构建产物由 nginx 静态托管）
   │
   └── Nginx ── FastAPI (uvicorn --workers 2) ── PostgreSQL
                    │                            │
                    ├── S3 / R2 / MinIO          └── Alembic 迁移
                    │   （媒体走预签名 307 跳转，不经 Python 转发字节）
                    ├── Redis / Celery（可选，默认 BackgroundTasks）
                    ├── Milvus + bge-small-zh（可选，语义检索增强，2c4g 不装）
                    └── AI 渠道（审核 VLM / 打标 / 查询改写 / 生图）
```

生产编排见 [`deploy/docker-compose.prod.yml`](deploy/docker-compose.prod.yml)（postgres + backend + nginx，
无 Redis/Celery/Milvus/MinIO 服务），逐步上机说明见 [`docs/DEPLOY_2C4G.md`](docs/DEPLOY_2C4G.md)。

**公共端重建，admin 后台保留。** `views/admin/*` 与 `TaggingWorkspace.vue` 沿用 Naive UI 不动。

## 3. 数据模型约定

**统一 `works` 基表 + `kind` 判别 + 分类型元数据表。** 不要往 photo 表硬塞其他类型的字段。

```
works         id, kind, title, uploader_id, license, status, tier,
              visibility, aigc_label, views/likes/downloads, published_at
photo_meta    work_id, exif(脱敏), camera, width/height, captured_at,
              place, season, bloom, variants, blurhash, aspect_ratio
aigc_meta     work_id, model, provider, prompt, prompt_public, params,
              seed, source_work_id, label_written
template_meta work_id, file_key, format, slides, ratio, fonts[],
              font_risk, previews[], file_size
```

- 计数用原子 UPDATE，不要读改写
- 分页硬上限 `limit = min(limit, 100)`，默认 20
- 索引：`works(kind, status, published_at)`、`works(uploader_id)`、likes/comments/follows 外键

## 4. 发布与审核：三级 + Agent

**三级发布**（这是"比旧版自由度高"的落地形式）：

| 级 | 含义 | 处理 |
|----|------|------|
| **L0** | 原创摄影、合规 AIGC、字体风险已标注的模板 | **免审即发**，直接进最新流 |
| **L1** | 进首页精选 / 八景专辑 / 搜索加权 | 需人工或社区评审 |
| **L2** | 涉可识别人物、疑似侵权或深伪 | **强制前审** |

用户自助建专辑、自定义标签、装修个人主页**不需要管理员批准**。

**Agent 审核链路（已落地，`backend/app/services/moderation*.py`）**：

1. **规则前置**（不花模型钱，`moderation_rules.py`）：文件类型/体积/可解码/最小边、
   GPS 存在性、AIGC 软件元数据探测、EXIF 编辑器痕迹、16×16 dHash 查重
   （回看最近 200 张，汉明距离阈值 `MODERATION_DUPLICATE_HAMMING`）。
   命中 block 直接判 L2（如 `exif_gps_present`），不再调用模型。
2. **快筛 VLM**：默认 `deepseek-v4.1-flash-1017`（Qwen 仅作故障备用），输出结构化 JSON：
   `title / description / has_identifiable_person / likely_aigc / sensitive / copyright_risk /
   suggested_tier / reason / confidence / caption / tags / facets`。
   推理型快筛的 `MODERATION_PREFILTER_MAX_TOKENS` 默认 3072，避免思考过程吃光可见 JSON。
3. **复核推理**：`deepseek-v4.1-flash-1017`，**只处理 L2 或置信度
   < `MODERATION_ESCALATION_CONFIDENCE` 的样本**。推理型，
   `MODERATION_ESCALATION_MAX_TOKENS=3072`（给小会被思维链吃光而截断）。
4. **自动放行**：L0 且置信度 ≥ `MODERATION_AUTO_APPROVE_CONFIDENCE` 时自动 approved；其余进人工队列。
5. **永不阻塞上传**：任何异常都降级为 `review.status=failed`、photo 保持 pending，绝不让上传 500。
6. **队列持久化（durable queue）**：入队先写 `moderation_reviews(status=queued)` 再尽力立即执行，
   进程重启/崩溃不丢任务；API 进程内嵌 worker（`MODERATION_WORKER_EMBEDDED`）每
   `MODERATION_WORKER_POLL_SECONDS` 秒领取 queued 记录，PG 用 `FOR UPDATE SKIP LOCKED`
   保证多 uvicorn worker 不重复领取；`running` 超过 `MODERATION_WORKER_STALE_SECONDS`
   视为崩溃自动回收重跑。手动推进：`POST /moderation/drain`。
7. **审核即打标（auto_tagging）**：同一次快筛调用顺带输出 `caption / tags / facets`，
   直接落成 `photo_tags` 与 `photo_classifications`（`MODERATION_AUTO_TAGGING` 开关，
   最多 `AUTO_TAGGING_MAX_TAGS` 个标签）。facets 只接受 taxonomy 里 active + selectable
   的节点名（提示词已附分类目录），解析不到安静跳过；打标失败只记 warning，绝不影响
   审核结论。实现见 `backend/app/services/auto_tagging.py`，存量回填用
   `scripts/backfill_auto_tags.py`（`--dry-run/--limit/--force`）。

**选图即预审（2026-12-10 落地）**：投稿页为每张图生成内存/浏览器小预览，调用
`POST /api/v1/photos/preflight`（登录、用户+IP 限流、每 worker 并发上限、独立日预算），
一次 DeepSeek 读图同时返回标题、描述、标签、合法分类与风险建议；前端逐图展示并可编辑，
AI 只补空字段，AIGC 声明与肖像/换脸同意绝不自动勾选。预审失败可手工填写或跳过，不阻塞投稿。
预审图不落盘、不公开；`upload_preflights` 仅保存 24h 结构化建议、dHash 与用量。
正式 `POST /photos/upload` 可带 `preflight_id` 和确认后的 tags，后端校验本人/有效期/未消费，
并比较正式图 dHash（阈值 `UPLOAD_PREFLIGHT_DHASH_THRESHOLD`）；匹配则由审核 worker 复用结论，
不再重复调用 VLM，不匹配/缺失则正常快筛。正式图仍执行完整规则层；作者已有分类不被打标覆盖。
上传后不再创建重复的旧 `AIAnalysisTask`（历史任务端点保留），`processing_status` 由审核链路维护。
前端预览使用可释放的 object URL；每张预审都有独立取消控制器与代次，移除/跳过/清空/卸载会取消旧任务，
卸载同时清空未传附件，返回时不留空白预览；跳过预审后可重新发起。
旧 Promise 不得覆盖新状态。预审按张独立：completed/failed/skipped 均可提交，queued/running 只阻塞当前图片，
先完成的可先上传，不必等整批完成；批量覆盖需用户确认。高级 taxonomy 默认折叠，保留已填数量。
预览并发 ≤2，不用完整 Data URL 保存 20 张大图。
迁移 `a1b2c3d4e5f7`，实现 `app/services/upload_preflight.py`。

审核 API（`/api/v1/admin`，admin+auditor）：`GET /moderation/queue`、`GET /moderation/{photo_id}`、
`POST /moderation/{photo_id}/run`、`POST /moderation/{photo_id}/decision`（approve/reject/hold，写 AuditLog + Notification）、
`POST /moderation/batch-decision`（批量终判，逐条独立提交并返回每条 ok/error）、
`POST /moderation/batch-rerun`（仅失败且 pending 的最新记录，明确 ids 或 status=failed，单次 ≤100，逐条入队并写审计）、
`GET /moderation/stats`、`POST /moderation/drain`（运维手动消费队列）。所有模型调用统一走 `backend/app/services/ai_client.py` 的 `chat_json()`
（渠道解析、预算闸门、重试、JSON 修复、用量与成本落 `ai_usage_events`）。
AI 成本观测（admin）：`GET /api/v1/admin/ai/usage?days=7` 聚合 `ai_usage_events`
（总量/按日/按 operation/按 model 的 calls·tokens·USD + 最近事件），用于核对单价与失败率；
实现 `backend/app/api/v1/endpoints/admin_ai.py`。

架构、配置项与降级矩阵见 [`docs/AI_PLATFORM.md`](docs/AI_PLATFORM.md)。

**策展专题（collections，已落地）**：`collections` + `collection_photos` 两张表
（`backend/app/models/collection.py`）。`kind` 区分三类策展：

- `editorial`（编辑策展）：年度相册、校园四季、手机摄影等，用 `scripts/seed_collections.py` 种。
- `editorial`（自动策展）：**光的一日**按 `captured_at` 归入 晨/昼/暮/夜、**樱色光谱**
  按作品主色归入 樱粉/金/绿/蓝/墨（`app/services/spectrum.py`，采样缩略图 64×64 的 HSV）。
  两者都由 `scripts/seed_curation.py` 幂等生成，不需要人工选图。
  **成员自动归档（审核链路内）**：`backend/app/services/curation.py` —— 作品过审
  （人工终判 `_apply_decision` 与快筛自动放行两条路径）、被驳回或被举报下架时，
  自动加入/移出「光的一日」「樱色光谱」的对应专题；只动 `light-*` / `spectrum-*`
  两个前缀，不碰人工 editorial 与作者手账，成员追加到末尾不重排既有顺序。
  存量校正用 `scripts/sync_curation_membership.py [--dry-run]`（幂等，可反复跑，
  容器内 `docker exec -w /app -e PYTHONPATH=/app` 执行）；专题文案/顺序以
  `seed_curation.py` 为准，标题与引言单源在 `curation.py`（seed 直接 import）。
- `user`（作者手账）：用户自建专辑，**不需要管理员批准**（落 AGENTS.md §4 的「自助」原则）。
  CRUD 接口：`POST /api/v1/collections`、`GET /mine`、`GET /{id}/manage`、`PATCH /{id}`、
  `PUT /{id}/photos`（整体替换并保序）、`DELETE /{id}`；只能收录自己的 approved 作品，
  一次 ≤100 件、每人 ≤50 个专辑。
- **AI 策展助手**（`POST /api/v1/collections/assistant`，需登录）：作者写一句话主题
  （≤200 字），模型只从**本人 approved 且非 sensitive** 的作品里挑 3–24 张、按观展节奏
  排序，返回标题/副标题/简介/每张的挑选理由（`picks[].reason`），**只出提案、不落库**，
  前端在编辑页确认后才调 `POST /collections` 创建。候选上限 60 张；不超过 60 时保持最新优先，
  超过时先按主题做标题/标签/search_document 词法召回，再以 dHash 去近重复、限制单一校区/时段占比；
  词法异常回退最新作品，不额外增加模型调用。
  目录行格式 `P01 | 标题 | 季节·时段·校区 | 标签 | 画面描述`，模型用编号引用；不认识的
  编号/重复编号会被丢弃。实现 `backend/app/services/curation_assistant.py`，
  每次调用约 3.7k prompt + 0.5–1.6k completion tokens（≈$0.001）、6–10 秒；
  推理型模型必须给足 `max_tokens`（当前 8192，给小了可见输出会被思维链吃光）。
  限流 5 次/分钟/IP；AI 不可用返回 503、没有可策展作品返回 400。

### AI 创作台（站内 AI 生图）

作者写一句提示词 → 后台调百炼直连异步接口（`qwen-image-3.0-pro`，单张约 50–60s）
生成草稿图 → 作者预览满意后，走**普通上传接口**（`aigc_declared=true` + prompt/model）
发布为待审 AIGC 作品。审核、显式角标、隐式标识、变体全部复用既有链路，
创作台本身**不直接创建作品**。

- 接口（前缀 `/api/v1`，均需登录）：
  `GET /aigc/config`（开关、尺寸档位、基础每日额度）、`GET /aigc/quota`（我的额度余量）、
  `POST /aigc/generations`（202 + 后台任务，3 次/分钟）、`GET /aigc/generations`（我的记录 + 额度）、
  `GET /aigc/generations/{id}`（前端轮询状态）、`POST /aigc/prompt-polish`
  （登录 + 5 次/分钟，只返回可编辑润色提案，不扣生图额度）、`GET /aigc/generations/{id}/image`
  （草稿图，仅本人/管理员）、`DELETE /aigc/generations/{id}`。
- 草稿图只落本地 `uploads/generated/`，不进作品表、不对外公开；
- **额度模型（2026-11-26）**：每日基础 `AIGC_IMAGE_DAILY_LIMIT`（默认 **3**，东八区日切，
  失败不计）+ **管理员赠送池**（`aigc_quota_grants` 台账，终身有效不随日重置）。
  管理员不限额度。扣减顺序 daily → bonus；`aigc_generations.quota_source`
  （daily/bonus/unlimited）记录来源。**赠送剩余 = 赠送总量 − 非 failed 的 bonus 生成数**，
  不存可变余额列，因此失败无需退款、撤销赠送只减总量。实现 `app/services/aigc_quota.py`。
- **后台生图管理**（admin，`/api/v1/admin/aigc/*`，前端 `/admin/aigc`）：
  `overview`（量/成功率/成本/按日/活跃作者/赠送汇总）、`generations`（状态/来源/作者/关键词筛选 + 分页）、
  `grants` 台账、`GET users/{id}/quota`、`POST users/{id}/grants`（赠送，写审计 + 站内通知）、
  `DELETE grants/{id}`（撤销）。
- 开关 `AIGC_GENERATION_ENABLED`，未配 `DASHSCOPE_API_KEY` 时接口返回 503；
- 用量记 `ai_usage_events(operation="aigc.generate")`，按张成本用
  `AIGC_IMAGE_PRICE_USD` 估算（默认 0，按实际渠道价填写）；
- 生成图大小上限 `AIGC_IMAGE_MAX_BYTES`（默认 20MB），尺寸档位
  `AIGC_IMAGE_SIZES`（方图 1328*1328 / 横图 1664*928 / 竖图 928*1664，百炼用 `*` 分隔）；
- 成功草稿默认保留 7 天、失败草稿 3 天（`AIGC_DRAFT_*_RETENTION_DAYS`，0=不清理），
  由同一生图 worker 按 `AIGC_DRAFT_CLEANUP_INTERVAL_SECONDS` 节流清理；只允许删除严格匹配
  `generated/<记录 id>.<png|jpeg|webp>` 的文件，绝不触碰已发布作品；
- 公共 AIGC 浏览：`/aigc` + `GET /api/v1/photos/public?kind=aigc`，只含 approved 非敏感作品，
  公开提示词仍受 `prompt_public` 白名单约束；
- **任务持久化恢复（2026-12-10）**：提交渠道任务后立即保存 `provider_task_id`；内嵌 worker
  通过条件 UPDATE 原子领取 queued，启动时接管已有渠道 ID 的 running 任务，只轮询原任务不重复提交；
  无渠道 ID 的中断任务为避免重复计费会失败关闭；终态条件更新确保并发恢复只记一次用量。
- 迁移 `a7b8c9d0e1f2`（表 `aigc_generations`）、`d5e6f7a8b9c0`（赠送台账 + quota_source）。

公开接口：`GET /api/v1/collections/public`（只返回至少 1 张公开作品的专题）、
`GET /api/v1/collections/{slug}`（含 `owner{username,display_name}`）、
`GET /api/v1/collections/spectrum`（五色卡 + 封面）、
`GET /api/v1/collections/light?per_period=4`（今日之光：固定返回 晨/昼/暮/夜 四个时段，
每段最多 `per_period` 张公开作品，空时段 `photos=[]` 且标题回退「{label} · 整理中」，
供首页 hero 按访问时刻选段；时段定义单源在 `app/services/light_of_day.py`，
`scripts/seed_curation.py` 也用同一套 `period_for_hour()` 分桶）、
`GET /api/v1/photos/{photo_id}/collections`（详情页「收录于」）。
约定：专题只展示 `status=approved` 且非 `sensitive` 的作品；`photo_count` 与实际可见条目一致；
封面**不裁切**（前端 `object-fit: contain`）；专题内顺序用 `position` 显式维护；
用户专辑的公开身份只用 `username/display_name`，绝不带学号/真实姓名。

## 5. 合规约定（不可省）

- **AIGC 标识是法定要求**（《人工智能生成合成内容标识办法》，2025-09-01 施行）：
  ① 上传强制声明 ② 展示显式角标 + 详情说明 ③ **下载文件写入隐式标识（XMP/EXIF）**
  ④ 图生图换脸类额外限制。四件都要做，不是加个 tag。
  **现状（四件已落地）**：
  ① `POST /photos/upload` 的 `aigc_declared` 为必填 Form，缺失 400；声明 true 时记录
    `aigc_meta`（model/provider/prompt/prompt_public/source_work_id/face_swap/consent_confirmed/declared_at）。
  ② `photos.is_aigc` / `aigc_label`（"AI 生成"）/ `aigc_meta` / `label_written` 四列（迁移
    `b1c2d3e4f5a6_add_aigc_labeling.py`）；公开响应出 `is_aigc`/`kind`/`aigc_label`/`aigc_meta`
    （prompt 仅在 `prompt_public=true` 时出），前端投稿/详情/卡片/审核页接线。
  ③ `GET /photos/{id}/download` 对 `is_aigc` 作品在**返回字节**里写 XMP 隐式标识
    （`backend/app/services/aigc_labeling.py`：JPEG APP1 / PNG iTXt，按文件头嗅探真实格式，
    不修改库内原图），响应头 `X-AIGC-Label: AIGC`、`X-AIGC-Implicit-Label: xmp`，并回写
    `label_written=true`；JPEG / PNG / **WebP（RIFF `XMP ` chunk）** 均支持写入，GIF 暂不支持（降级 `unsupported-format`）。
  ④ 图生图（`aigc_source_work_id`）与换脸（`aigc_face_swap`）未传 `consent_confirmed=true` 时上传 400；
    审核策略 `_apply_aigc_declaration_policy` 把声明 AIGC 的作品 tier 抬到 ≥L1，图生图/换脸强制 L2，
    且 AIGC 作品不参与自动放行（`_can_auto_approve` 要求 `not photo.is_aigc`）。
- **个人信息白名单**（已在 `backend/app/api/v1/endpoints/photos.py` 落地）：公开响应**不得**包含
  `uploader_student_id`、真实姓名、完整 `exif_data`。学号永不公开，公开身份用 `username` / `display_name`
  （`users.username` 唯一、`users.display_name`，见 `f0a1b2c3d4e5` 迁移）。
  `serialize_photo`（公开）与 `serialize_photo_admin`（鉴权）已拆分；公开 EXIF 走 `_PUBLIC_EXIF_KEYS`
  白名单（27 项）+ `_sanitize_public_exif`；GPS 在入库时由 `sanitize_exif` 剥离。
  `/photos/my-submissions` 等 owner/admin 端点保留管理端信息。
- **字体授权**：非商用**不豁免**著作权，分发行为本身即需授权。策略是
  **抽清单 + 标风险等级 + 详情页明示，不硬拦不拒收**，把判断交给下载者。
  推荐开源免费商用字体：思源系列、霞鹜系列、站酷系列。
- **肖像权**：涉可识别人物需被摄者同意，走 L2。

### 注册准入（开关 / 邀请码 / 欢迎与审批通知，2026-11-25 落地）

> **当前线上口径（2026-11-25 起）**：生产 `.env.prod` 已显式设置
> `REGISTRATION_ENABLED=true`、`REGISTRATION_INVITE_CODE=`（空）、
> `REQUIRE_REGISTRATION_APPROVAL=false`，即**完全开放注册 + 邮箱验证**；
> 邀请码 / 审批开关保留，作为后续控流手段。

注册不再只有「默认开放」一种形态，站点可以按阶段收放：

- 开关：`REGISTRATION_ENABLED=false` 时 `POST /api/v1/auth/register` 返回 403
  「本站暂未开放注册」，前端注册页显示关闭提示；
- 邀请码：`REGISTRATION_INVITE_CODE` 非空时注册必须携带 `invite_code`，
  缺失或不匹配返回 403「邀请码不正确，请向管理员获取」（校园内测 / 限量放号用）；
- 注册审批：`REQUIRE_REGISTRATION_APPROVAL=true` 时新用户 `is_active=false`，
  管理员在「用户管理」放行后收到站内通知「账号已通过审批」；
- 注册成功写一条站内欢迎通知（`type="system"`），并在未开启审批时由前端直接登录，
  少一次「刚设的密码再输一遍」；
- 公开配置：`GET /api/v1/auth/registration-config` 返回
  `{enabled, invite_required, email_verification_required, approval_required}`，
  前端据此决定展示邀请码 / 关闭提示，避免把环境变量硬编码进前端；
- 实现：`backend/app/api/v1/endpoints/auth.py`（register / registration-config）、
  `backend/app/schemas/user.py::RegistrationConfig`、前端 `RegisterView.vue` 与
  `api/auth.ts::fetchRegistrationConfig`。

### 账号与数据（自助注销，2026-11-25 落地）

隐私政策承诺「账号可随时申请注销、注销后删除账号与内容」，此前只有管理员停用账号，
现在补上作者自助注销：

- `DELETE /api/v1/user/account`（需登录，`10/hour/IP`），body `{password, confirm}`，
  `confirm` 必须为「注销」两个字，密码用于二次确认身份；
- 单事务删除：名下全部作品 + 原图/缩略图/压缩图/响应式变体/脱敏图/AI 创作台草稿图、
  自建专辑、收藏、通知、邮箱验证码；作品子表（标签/分类/收藏/审核记录/申诉/专辑成员）
  由数据库 `ON DELETE CASCADE` 清理；
- 建表时留下的 `NO ACTION` 外键必须先显式解耦再删（生产实测踩到）：
  `photo_tags` / `photo_classifications` / `ai_analysis_tasks` / `tagging_task_items` /
  `task_photos` 指向作品的关联直接删除；指向本人的引用解除关联；打标任务创作者为本人时
  连条目删除、仅执行人时改派给其他管理/审核账号；旧任务清单（`tasks`）与授权记录
  `created_by` 同步处理；
- 派生文件走 `storage.delete_many()`：S3/COS 模式用 `DeleteObjects` 每批 1000 个 key，
  避免一次注销产生数百次对象存储往返（大号注销仍可能耗时数十秒，前端给了 60s 超时）；
- 审计日志 `user.self_delete` 保留（`user_id` 外键 `ON DELETE SET NULL`，内容脱敏），
  举报记录同样保留以便追溯；
- 站点最后一位管理员不能注销自己（409），避免站点失去管理入口；
- 实现：`app/services/account_deletion.py`（事务与统计）、`app/services/photo_assets.py`
  （统一的派生文件清理，作品删除端点与账号注销共用）；前端入口在「个人中心 → 账号与安全」。

### 站内通知中心（公共端，2026-11-25 落地）

审核结果、复核进度、权限变更通过 `notifications` 表落库（`services/notification.py::notify_user`），
公共端现在有完整入口，不再只有 admin 布局里的旧铃铛：

- 铃铛：`components/common/NotificationBell.vue`（公共端 header 与 admin 布局共用）——未读数 badge、
  popover 最近 6 条、类型标签（作品过审/驳回、复核通过/未通过、权限、系统）、点击先 `PUT read`
  再按 `related_id` 深链到 `/photo/{id}`、「全部已读」、60s 轮询未读数，未登录静默。
- 通知中心页：`/notifications`（需登录，PublicLayout 子路由），全部/未读 tab、全部标为已读、
  分页加载更多、空态/骨架/错误重试、绝对+相对时间；390 单列。
- 类型映射与时间格式化单源在 `utils/notification.ts`（`notificationMeta` / `notificationPath` /
  `relativeTime`），`related_id` 目前均为作品 id。
- 后端接口：`GET /api/v1/user/notifications`（`skip/limit/unread_only`，响应含 `total` 与
  `unread_count`）、`GET /unread-count`、`PUT /{id}/read`、`PUT /read-all`；`unread_only=true` 时
  `total` 是过滤后的数量，前端需另记全量总数（已处理）。

### 内容举报与「通知—删除」（2026-11-25 落地）

公开站点必须有侵权投诉渠道（《信息网络传播权保护条例》/《民法典》第 1195 条），实现：

- **匿名可投诉**：`POST /api/v1/reports`，body `{target_type: photo|collection, target_id, reason_code, reason_text(≥5 字), contact?}`；
  reason_code ∈ `copyright / portrait / illegal / misinformation / spam / other`；限流 10 次/小时/IP；
  同一 IP 对同一对象 24h 内重复提交返回 429。
- **管理端受理**：`GET /api/v1/admin/reports`（待处理优先）、`GET /api/v1/admin/reports/stats`、
  `POST /api/v1/admin/reports/{id}/resolve`（`decision: accept|reject`，accept 可选 `action: takedown`）。
  accept + takedown 对作品置 `photos.status = rejected` 并站内通知上传者；对专题置 `status = draft`。
  所有受理写 `audit_logs`（`report.accept` / `report.reject`）。已处理过再提交 → 409。
- **前端**：作品详情页「举报 / 侵权投诉」入口（服务条款 `/terms`、隐私政策 `/privacy` 页脚可达）；
  管理后台 `/admin/reports` 举报处理页。
- 约定：举报记录只存投诉文本与联系方式，不存证据文件；公开响应不返回投诉人联系方式（仅管理端可见）。

### 审核复核（申诉）通道（2026-11-25 落地）

被驳回的作品，作者有**一次**申诉机会，形成「驳回 → 申诉 → 人工复核 → 回到审核队列 / 维持驳回」闭环：

- **作者提交**：`POST /api/v1/photos/{photo_id}/appeal`，body `{reason: 10–2000 字}`；
  仅作者本人（403）、仅 `status=rejected` 的作品（400）、同一作品只允许一条 `pending`
  申请（PG 部分唯一索引 + 代码 409）、限流 5 次/小时/IP。
  `GET /api/v1/photos/{photo_id}/appeal` 返回最近一条申请（没有则 `null`），作者本人或 admin/auditor 可读。
- **管理端受理**：`GET /api/v1/admin/appeals`（待处理优先）、`GET /api/v1/admin/appeals/stats`、
  `POST /api/v1/admin/appeals/{id}/resolve`（`decision: accept|reject`，`note` 会展示给作者）。
  `accept` → 作品 `status = pending` 并 `enqueue_moderation(force=True)` 重新进审核队列，
  作者收 `photo_appeal_accepted` 通知；`reject` → 保持 rejected，作者收 `photo_appeal_rejected`。
  受理写 `audit_logs`（`appeal.accept` / `appeal.reject`）；重复受理 409。
- 实现：`backend/app/models/appeal.py`、`backend/app/api/v1/endpoints/appeals.py`（管理端）、
  `backend/app/api/v1/endpoints/photos.py`（作者端点）、迁移 `b8c9d0e1f2a3`；
  前端：详情页作者视角的驳回横幅 + 申诉弹窗，后台 `/admin/appeals` 复核处理页。
- **缩略图鉴权**：被驳回作品的 `/image/thumbnail` 对匿名 404（只有作者/admin 可看），
  `<img>` 无法带 `Authorization`，后台列表必须用 `fetch` + token 拉 blob 直出
  （`frontend/src/api/admin_appeals.ts::fetchAdminThumbUrl`），不要直接把 `thumb_url` 塞进 `<img>`。

### 作者工作台「我的投稿」（2026-11-25 落地）

公共端 `/my-submissions` 从旧 Naive UI 表格重做为作者工作台，配套两个后端改动：

- **概览计数**：`GET /api/v1/photos/my-submissions/stats`（需登录）一次返回
  `{total, pending, approved, rejected, pending_appeal}`。实现是一次 `GROUP BY status` +
  一次待受理申诉 `COUNT`（`endpoints/photos.py::my_submissions_stats`），避免前端为 4 张统计卡拉 4 次列表。
- **删除清理**：`DELETE /api/v1/photos/{photo_id}` 现在调用 `_delete_photo_assets()`，清理
  `original_path / thumb_path / processed_path / compressed_path / redacted_path / redacted_thumb_path`
  以及 `variants/{photo_id}_{size}.{webp,jpg}`（按 `exif_data["_variants"]` 档位，缺元信息时按
  `VARIANT_LONG_EDGES` 320/640/1080/1600/2400 兜底）。旧实现只删前三项，压缩图、响应式变体和脱敏图
  会变成孤儿文件——2c4g 机器上必须避免。审计日志记录清理文件数。
- 列表仍复用 `GET /my-submissions`（skip/limit/status/season/category/campus/search），
  作品详情、编辑、申诉、通知等入口在页面内跳转。

### 后台管理一屏与全局搜索（2026-11-26 落地）

- **仪表盘重做**：`GET /api/v1/admin/overview`（admin+auditor）一次返回待办
  （待审作品 / 待人工复核 / 待处理举报 / 待处理申诉）+ 作品 / 用户 / 生图 / AI 成本概览 +
  热门作品 Top10。`recent_logins` 仅 admin 可见；auditor 不再看到「—」。
  图表仍走 `GET /stats/dashboard`。前端待办卡可点击直达对应处理页。
- **真实全局搜索**：`GET /api/v1/admin/search?q=`（admin+auditor）分组返回用户 / 作品 / 专题；
  auditor 的用户结果不含学号与邮箱。顶栏搜索框支持 ↑↓ / Enter / Esc，用户命中直达
  `/admin/users?focus={id}` 打开详情抽屉。
- **用户详情抽屉**：`GET /api/v1/admin/users/{id}/detail` 聚合资料 + 作品分布 + 最近作品 +
  生图额度 + 申诉/举报 + 最近审计；用户管理行头像/名字可点开，`?focus=` 深链同样打开。
- **AI 生图管理页** `/admin/aigc`：见 §4「后台生图管理」。

### 个人主页装修（2026-11-26 落地）

- **自助公开身份**：`PUT /api/v1/user/profile` 扩展 `username / display_name / bio`
  （username 唯一校验 + 字符白名单 `[A-Za-z0-9_-]{3,32}`）；头像 `POST /user/avatar`
  （multipart，≤5MB，居中裁方缩 512 WebP，落本地 `uploads/avatars/`，与 AI 草稿同口径）、
  `DELETE /user/avatar`、公开读取 `GET /user/avatar/{user_id}`（长缓存 1h）。
  迁移 `e6f7a8b9c0d1`（users.bio / avatar_path）。
- **公开创作者页** `/u/{username}`：hero 展示头像与简介；作品支持季节 / 光线 / 排序筛选
  （`GET /creators/{username}` 与 `/works` 接受 `season / period / sort=newest|oldest|popular`，
  季节走 taxonomy 分类，与探索页同口径）；「分享主页」复制链接；加载时写 OG meta。
- **个人中心** `/profile` 工作台化：概览 chips 增加待审与「今日可生图」；新增「公开主页」卡
  （换头像 / 移除 / 编辑资料 / 查看公开主页），编辑弹窗改 username / 昵称 / 简介。
  公开页仍只暴露 username / display_name / bio / 头像，绝不带学号与真实姓名。

### 人像隐私分级（2026-11-24 落地）

- `photos.privacy_level`：`normal` | `sensitive`。审核快筛/复核命中
  `has_identifiable_person`，或旧版 `category == "Portrait"`，即标为 `sensitive`。
- **三级展示（2026-11-27 补白名单级）**：
  ① 匿名：sensitive 详情/媒体一律 404，列表/检索/专题默认排除；
  ② 普通登录用户：显式 `include_sensitive=true` 且达到 `portrait_visibility`
    要求（默认需登录）才纳入，且**只给脱敏图**；
  ③ **白名单用户**（`users.sensitive_access`，管理员在用户管理详情抽屉授予，
    `PUT /admin/users/{id}/sensitive-access`，写审计 + 站内通知）：
    公开列表与创作者页**默认纳入** sensitive 作品且看**原图**（不脱敏）。
  判定单源 `privacy.should_redact_for_viewer` / `has_sensitive_access`。
  作者本人与 admin/auditor 始终看原图。检索/以图搜图/相似/聚类仍只取非敏感作品。
- 脱敏图：强高斯模糊（半径≈短边 6%）+ 14× 像素化，只缩不裁，落
  `uploads/redacted/{id}_redacted.jpg`（1600）与 `_redacted_thumb.jpg`（640）。
- 原图、原图下载仅作者本人、admin/auditor 与白名单用户可用。
- 实现：`backend/app/services/privacy.py`（标记/生成/判定）、
  `backend/app/services/moderation.py`（审核命中自动标记）、
  `scripts/backfill_portrait_privacy.py`（存量回填）。
- 脱敏失败不阻断审核，但公共端在缺脱敏图时拒绝返回该作品（宁可不展示）；列表 SQL 同步
  排除缺脱敏图的 sensitive，序列化与媒体端点均不得回退原图/原变体。
- 管理员可在照片库执行 `POST /api/v1/photos/{id}/privacy`（`level + reason`，写审计），
  将作品可逆地转为 sensitive 或恢复 normal；转 sensitive 保留 approved、生成脱敏图并同步自动策展。
- NAS 公开批次复扫用 `scripts/rescreen_portraits.py`：先生成可断点续跑报告，再 `--apply`
  只将报告中的明确人像转为 sensitive；应用阶段不重复调用模型。
- **人像纳入上传口径（2026-11-27）**：归档批量上传不再预筛剔除人像，
  人像作品正常入库 → 审核自动标 sensitive → 默认隐藏，白名单用户可见原图。

### 认证、邮箱验证与登录安全（2026-11 落地）

- **登录方式**：学号 / 邮箱 / `username` + 密码；另支持**邮箱验证码免密登录**
  （`POST /auth/login-with-code`，`ALLOW_PASSWORDLESS_EMAIL_LOGIN`）。
- **邮箱验证码**：`email_verification_codes` 表只存 HMAC 哈希（不存明文），
  6 位数字、10 分钟有效、60 秒冷却、每小时 10 次上限、最多 5 次尝试；
  用途 `register / login / reset_password / verify_email`。
  发信通道 `EMAIL_PROVIDER=console|smtp|resend`（实现 `backend/app/services/email.py`），
  生产用 Resend/SMTP；**未配置发信通道时 `REQUIRE_EMAIL_VERIFICATION` 必须为 false**，
  否则注册会被 503 拦住（有意 fail-closed）。
- **注册**：`REQUIRE_EMAIL_VERIFICATION=true` 或显式传 `email_code` 时必须校验邮箱验证码，
  通过后置 `email_verified=true`。
- **找回密码**：`/auth/password/forgot` 对未注册账号返回同样提示（防账号枚举）；
  `/auth/password/reset` 成功后 `token_version++`（旧 token 全部失效）并清空登录锁定。
- **登录安全**：连续失败 `LOGIN_MAX_FAILED_ATTEMPTS` 次锁定 `LOGIN_LOCK_MINUTES` 分钟；
  敏感端点用 slowapi 限流（email-code 5/min、register 5/min、login 10/min），429 带 `Retry-After`。
- **管理端**：`GET /admin/users` 支持 `search/role/is_active/email_verified/sort`；
  `GET /admin/users/stats` 返回用户概览（含 `recent_logins`）；
  `POST /admin/users/{id}/verify-email` 手动标记邮箱已验证（写审计日志）。
- **禁止**：验证码明文存库、响应里回显验证码（`dev_code` 仅 `DEBUG=true` 且
  `EMAIL_ENABLED=false` 时返回，生产不出现）、发信密钥写进仓库或日志。

## 6. 图像与资产管线

**原图只读、保留原始构图，禁止裁切。**
已在 `backend/app/services/image_processing.py` 落地：删除强制 3:2 / 2:3 中心裁切，
改为等比缩放且**不放大**（只缩长边），`process_uploaded_image` 保留旧签名兼容旧调用方。

- 变体长边 `320 / 640 / 1080 / 1600 / 2400`，WebP 主用 + JPEG 兜底
  （`generate_variants()`；只取 ≤ 原图长边，绝不放大）
- `create_thumbnail` 长边 640 JPEG、`create_compressed` 长边 1600 JPEG
- LQIP：20px WebP data-URI 存 `photo.exif_data["_lqip"]`（颜色 `_lqip_color`），
  API 以 `lqip` / `lqip_color` 字段返回，内部键不进公开 EXIF
- `sanitize_exif` 白名单只保留相机/镜头/拍摄时间/曝光/ISO/焦距/朝向
- **上传即生成变体**（`UPLOAD_GENERATE_VARIANTS=true` 默认开）：`process_uploaded_image(variants_dir=...)`
  产出 `variants/{uuid}_{size}.webp|.jpg`，storage 三后端同名落盘/上传；档位宽高存
  `exif_data["_variants"]`（内部键），公开响应出 `variants` 字典：
  `{"640": {"webp": "/api/v1/photos/{id}/image/variant/640?format=webp", "jpeg": "...", "width", "height"}}`
- 媒体端点：`/api/v1/photos/{id}/image/{original|thumbnail|compressed}` 与
  `/image/variant/{size}?format=webp|jpeg`；缺档或老作品无 meta 时按
  thumbnail → compressed → original 兜底（不返回 404，前端不断链）
- 存量作品用 `scripts/backfill_variants.py`（幂等，可 `--dry-run`）补齐文件与 `_variants` 元信息
- **混合存储 hybrid（2026-12-08 备案后落地）**：`STORAGE_BACKEND=hybrid` →
  `HybridStorageBackend` 按 key 首段路由：`originals/` → COS（307 预签名 / 下载临时拷贝），
  热前缀（thumbnails/compressed/variants/redacted/generated/旧 uploads/）→ 服务器本地
  `FileResponse`。省 COS 流量费（热媒体占 99% 请求）；原图 20G 留 COS 冷存（磁盘装不下）。
  热媒体可由 originals 经 backfill 脚本再生 → 异地备份只需 PG dump + originals（COS backups/）。
  **备份脚本必须同时识别 s3/hybrid**：两种模式都跳过 uploads 日打包并自动上传 PG dump；
  服务器侧 `deploy/backup.sh` 改后必须同步。2026-12-10 已修复该判断，删除两份误生成的
  3.8G 本地热媒体包，源站磁盘从 96% 降至 84%（可用约 10G），最新 COS dump 哈希校验一致。
  迁移脚本 `scripts/migrate_cos_to_local.py`（容器内 root 跑；**COS head/list 的 Size/ETag
  实测与 GET 实际字节不一致**，完整性以 GET 自洽长度 + 抽样双 GET sha256 为准）。
- 图片交付：hybrid/local 模式 `FileResponse`（immutable + ETag/304）；s3/hybrid 冷原图
  **307 预签名跳转**，由对象存储直出带宽（不占服务器套餐带宽）
- S3 上传必须显式写对象元数据 `Content-Type`（boto3 不会按扩展名猜）与
  `Cache-Control: public, max-age=31536000, immutable`（`storage._s3_extra_args()`）；
  改存储相关代码后用 `scripts/verify_s3.py` 对着 MinIO 复跑（见 docs/DEPLOY_2C4G.md §6.5）
- 云端对象存储（腾讯 COS / 阿里 OSS）必须设 `S3_ADDRESSING_STYLE=virtual`：默认 `auto`
  走 path-style，COS 会 `PathStyleDomainForbidden`、预签名 URL 403；本机 MinIO 保持 `auto`。
- **公开响应内联对象存储直链（2026-11-26）**：列表/详情/检索/导航等公开 JSON 里的
  `variants.*.webp|jpeg`、`thumb_url`、`compressed_url` 在 S3 模式（COS/R2/OSS）下直接给
  **预签名绝对 URL**（`storage.direct_media_url()`，TTL `S3_PRESIGN_EXPIRE_SECONDS`，默认 600s；
  `@lru_cache` 复用 boto3 client），浏览器因此直连对象存储，省掉「同源 API → 307 → 对象存储」
  的一次隧道往返（公网单张图 1–3 秒的主要来源）。本地模式自动回退同源相对路径，测试与本地开发
  行为不变。**刻意不内联 `original_url`**：原图只保留在鉴权媒体端点（下载端点还要写 AIGC 隐式
  标识），公开 JSON 不提供可直存的高清原图直链。前端 `getImageUrl()` 对绝对/`data:`/`blob:`
  URL 原样放行，不能二次拼接 API base。预签名 URL 写进了 nginx 30s 微缓存，因此 TTL 必须远
  大于缓存时长（600s ≫ 30s）。
  线上实测（COS）：媒体端点 307 预签名 → 虚拟主机域 → 200；AIGC 下载仍写 XMP。
- 在线预览响应头 `Cache-Control: public, max-age=31536000, immutable` + ETag/Last-Modified
  （`LocalStorageBackend.build_media_response`）；下载语义改 `private, must-revalidate`
- 上传时的 Pillow 变体生成与 S3 写入都在 `run_in_threadpool` 里执行，不占事件循环
- **发版缓存安全（2026-11-26 坍塌复盘，2026-12-08 口径更新）**：历史教训——边缘缓存旧 shell
  会引用新构建里已下线的 hashed JS，表现为「标题出来、整页白屏」。当前无 CF 代理：
  SPA 壳与 hashed 静态由**阿里云边缘 nginx** 直出（`index.html` no-cache、`/assets/` immutable），
  **发版必须把新 dist 同步到阿里云**（`tar czf - -C frontend dist | ssh wpp-server
  'tar xzf - -C /www/wwwroot/buct-sakura --strip-components=1'`），否则边缘旧壳配新后端错位。
  兜底：`frontend/index.html` 内置不依赖构建工具的自愈脚本——脚本 404 / 动态 import 失败 /
  8 秒后 `#app` 仍为空时，带随机 `_r` 参数强刷一次（sessionStorage 60s 限流防循环）；
  `frontend/src/api/index.ts` 对幂等 GET 的网络层失败（无 response）静默重试一次。
  发版后必须跑 `python3 scripts/post_deploy_check.py`（校验线上 shell 引用的静态资源与
  本地 `frontend/dist` 一致 + 公开 API 200；`--purge` 已 no-op），任何失败退出码非 0。
- **部署链路（2026-12-10 启用手动 CD）**：GitHub Actions `deploy` 仅由 `workflow_dispatch`
  手动触发（`gh workflow run deploy --ref master`），不在每次 push 时自动发生产。
  工作流以 `provenance:false sbom:false` 构建并推送两镜像到 ACR 个人版 sakurabuct →
  腾讯 `scripts/ci_deploy.sh`（`TAG/ACR_USER/ACR_PASS` 环境变量）pull + tag latest + compose up →
  dist 同步阿里云边缘 → post_deploy_check。本机构建 → `docker push` → ssh 跑 ci_deploy.sh
  的链路保留作应急；回滚 = 重跑 ci_deploy.sh 传旧 tag 并同步对应版本的 dist。
  旧 scp tar 流与 `deploy/deploy-from-local.sh` 废弃。镜像构建限时 20 分钟；registry 登录最多
  重试 3 次（凭据仅走 Secrets），仍失败立即停止，不得用旧 latest 冒充本次发布成功。
  `ci_deploy.sh` 以同一 stdin 流传递脚本与 `ACR_PASS`；优先复用服务器有效的 registry 认证，
  认证失败时才使用非空 Secret，避免失效 Secret 覆盖可用登录。拉取目标 tag 后校验运行中
  backend/nginx 的镜像 ID 与目标一致，避免“工作流成功但实际仍是旧容器”。
  deploy 限时 15 分钟、check 限时 5 分钟；SSH 设置连接与保活超时，边缘 tar 限时 600 秒。
- 模板走 S3 直传 + 预签名下载；预览由 LibreOffice headless 异步渲染
- **备案后分层架构（2026-12-08 落地，京ICP备2026044958号）**：apex/www DNS-only A →
  **阿里云边缘机 47.122.108.88**（`ssh wpp-server`，root；备案接入商=阿里云故 443 不被 SNI 拦截；
  腾讯云 443 对非本云接入备案域名按 SNI 注入 RST，实测无解，故边缘放阿里云）。
  边缘 = 宝塔 nginx vhost（`deploy/aliyun-edge-vhost.conf`）：TLS + SPA 静态（/www/wwwroot/buct-sakura）
  + `/api/` 反代 **腾讯 host vhost https://152.136.121.153:26143**（`deploy/host-vhost-buct-sakura.conf`，
  全站内网边缘口；腾讯 443 保留监听待接入备案）。宝塔 http 级 `proxy_cache` 会被继承，故 `/api/`
  必须显式 `proxy_cache off`（隐私分级媒体绝不能在边缘缓存）；改敏感级别后还需清理既有缓存对象。重活（PG/backend/热媒体）留腾讯 4G。
  证书 acme.sh DNS-01 在腾讯签/续期，reloadcmd 中继 scp+reload 到阿里云（腾讯→阿里 root ssh 已授权）。
  真实 IP 链：阿里边缘覆写 `CF-Connecting-IP=$remote_addr`；腾讯 vhost 用 map 仅信任阿里 IP
  传来的该头（其它来源用本层 remote_addr 防伪造）；docker nginx `set_real_ip_from 172.26.0.1`
  （桥接网关）+ `http2 on`（宝塔上游会发 h2）。**CF Tunnel 已于 2026-12-09 观察期满回收**
  （容器删除、compose cloudflared 段移除、宽信任 172.16/12 收窄）；临时入口 upload DNS / IP:26180 早前已回收。
  首页页脚居中悬挂备案号并链接 beian.miit.gov.cn（`SiteFooter.vue` `.foot-beian`）。
  改 compose/nginx 后**记得同步服务器上的 deploy 文件**（镜像只带 nginx.conf，compose 在服务器侧）；
  前端 dist 更新需 tar 管道同步到阿里云边缘（无 rsync）。
  DNS 切换/回滚：`scripts/dns_direct_cutover.py --apply|--rollback`（`CUTOVER_IP` 环境变量指定目标）。

## 7. 检索

**已落地（默认零重依赖）**：

- 索引：PG `pg_trgm` + `tsvector('simple')`；中文用应用层**汉字二元组**
  （PG 函数 `sakura_search_tokens()` + trigger 维护 `photos.search_tokens`，
  生成列 `search_vector` 自动重算），不需要 jieba / torch
- `backend/app/services/lexical_search.py`：一条 CTE SQL 完成打分 + 过滤 + 分页
  （`ts_rank_cd` + `similarity` + ILIKE + 结构化加权），facet 一条聚合 SQL；
  测试用 SQLite 时降级 LIKE
- **Agent 搜索**（`backend/app/services/agent_search/`）：planner（1 次 `chat_json`）→ 意图/关键词/facet →
  词法必选 + facet 必选 + 向量可选；向量走 `embedding_client.embed_text()` + `photo_embeddings`
  + numpy 余弦，词法/向量按 0.7/0.3 的加权 RRF（k=60）融合，候选仅 approved 非 sensitive，
  最多 2 万条；fast 模式不调用远程 embedding。预算
  `AGENT_SEARCH_LATENCY_BUDGET_MS=3000`，超预算跳过 LLM 解释、用确定性中文兜底；
  任何异常降级 fast 模式、不 500；trace 落 `agent_search_traces`
- API：`GET /api/v1/search?q=&mode=agent|fast`、`/search/facets`、`/search/suggest`、
  `/search/traces/{trace_id}`（仅 admin）
- 实测：fast 端到端 21–50ms；agent「校园里春季开的花」2.2s（planner ≈2.0s，解释常被预算跳过）
- **多轮追问（history 上下文）**：`GET /api/v1/search` 支持重复参数
  `history=上一轮提问`（最多 3 条、每条 ≤200 字，按时间顺序）。planner 的 user 消息
  会带上「对话上下文」，模型只在当前问题是省略式追问（如「那黄昏呢」「还有春天的吗」）时
  借上文补全 keywords/filters，新话题忽略上文；模型不可用时规则兜底
  `heuristic_intent(query, history)` 仅对「那/还有/再/换成…」或句末「呢/吗」的追问合并
  上一轮关键词，并识别时段口语（「黄昏」→ `period=dusk`）。前端在连续搜索时携带，
  并对用户显示「结合上文 · 清除」；上下文不落库（trace 里只记 `history` 条数）
- **按光找图（`period` 过滤）**：`/search` 与 `/photos/public` 都接受
  `period=dawn|noon|dusk|night`（也接受 晨/昼/暮/夜、清晨、黄昏、傍晚、夜晚 等口语）；
  小时区间与「光的一日」策展共用 `backend/app/services/light_of_day.py` 的
  `PERIOD_HOUR_RANGES`（夜跨零点按 `>=19 或 <5`），SQL 用 PG `EXTRACT(HOUR …)`、
  SQLite `strftime('%H')`；planner 的 filters 白名单含 `period`，用户说「黄昏的校园」
  会自动落成 `period=dusk`，无需前端额外传参
- **画面笔记与检索语料（`search_document`）**：审核快筛写入
  `photos.exif_data["_ai_caption"]`；公开详情 `PhotoResponse.ai_caption` 返回（≤300 字），
  人像脱敏视角不返回。`photos.search_document` = AI 画面描述 + 自由标签，由
  `app/services/search_index.py` 维护、DB trigger 并入 `search_tokens`；词法检索
  PG（ILIKE/trgm/tsvector）与 SQLite 降级路径都会匹配它。打标后 / `POST/DELETE
  /photos/{id}/tags` 后自动刷新；存量回填 `scripts/backfill_search_documents.py`
  （幂等，`--dry-run/--limit`）。命中时 `matched_fields` 含 `caption`、
  `match_reason` 含「画面描述匹配」。公开热门关键词
  `GET /api/v1/tags/public/popular?limit=12` 只统计 approved 且非 sensitive 作品，
  不复用 `Tag.usage_count`。迁移 `c9d0e1f2a3b4`。
- **视觉相似**（`backend/app/services/visual_similarity.py`）：上传时对缩略图算 16×16 dhash
  写入 `exif_data["_dhash"]`，与光谱色卡 / 构图比例 / 标签 / 季节 / 校区加权（缺 dhash 的老图按可用
  信号归一化权重）；候选集只含已发布且非敏感作品，Python 内打分（`MAX_CANDIDATES=800`），
  近重复（汉明 ≤3）不推荐；`GET /api/v1/photos/{id}/similar?limit=` 返回 `similarity + reasons`
  供前端「视觉相似」区展示。存量回填：`scripts/backfill_visual_signatures.py`
- **以图搜图**（`POST /api/v1/search/visual`，multipart `file`）：**优先多模态向量余弦**
  （查询图缩 640 → 百炼 embedding → 与库内向量点积 top-k，理由「画面内容语义相似」），
  API 不可用 / 未配置时降级 dhash + 光谱签名打分（零 AI 成本）。探针图只在内存处理
  （`backend/app/services/visual_probe.py`），不落盘、不写库；返回与文本检索同构的
  `results[]`，前端复用结果卡片；近重复（汉明 ≤3）不返回；
  限 8MB / 4000 万像素 / JPEG·PNG·WebP，公开端点按 IP 10 次/分钟限流（slowapi）
- **视觉向量化（2026-11-27 落地）**：百炼 `multimodal-embedding-v1`（1024 维，图文同空间，
  **原生 DashScope API**，多模态不支持 OpenAI 兼容模式；图片 base64 data URI 输入，≤3MB/张，
  RPM 120，约 ¥0.0008/张）。`embedding_client.py` 统一原语（L2 归一化、用量落
  `ai_usage_events`、失败返回 None 可降级、`EMBEDDING_DAILY_CALL_BUDGET` 熔断）。
  向量存 `photo_embeddings`（bytea float32，`model` 列区分模型，换模型必须全量回填），
  检索 `vector_search.py` numpy 暴力余弦（≤2 万条 <10ms，**不上 pgvector/ANN**：官方
  pgvector 镜像是 Debian 基，从 alpine 换镜像有 musl→glibc 排序规则风险，需 REINDEX 全站）。
  上传后 BackgroundTasks 异步补向量（`photo_embedding.py`，失败不阻塞上传）；
  存量回填 `scripts/backfill_embeddings.py`（幂等，`--dry-run/--limit/--force`，
  容器内 `docker exec -i -e SAKURA_BACKEND_DIR=/app ... python - < 脚本` 执行）。
  查询侧与库内统一 640 缩略图输入口径。`/photos/{id}/similar` 同样优先向量路径。
- **聚类策展（2026-11-27 落地）**：`scripts/cluster_photos.py` 离线 numpy KMeans
  （kmeans++，k 自动 = clamp(n//20, 4, 24)，只聚 approved 非敏感有向量作品），结果整表替换
  `photo_clusters`。后台 `/admin/clusters`（admin）：簇卡片（规模/典型封面/高频标签）→
  簇内浏览 → **agent 提案**（`POST /admin/clusters/{id}/proposal`，复用 curation_assistant
  目录行/解析，5 次/分钟，只出提案不落库）→ 确认后 `POST .../create-collection` 创建
  `kind=editorial` 专题（**默认 draft**，可勾选直接发布）。实现 `admin_clusters.py`。
- **后台照片库管理页（2026-11-27 落地）**：`/admin/photos`（auditor+）统一作品视图：
  缩略图网格 + 状态/季节/搜索/标签筛选 + 多选批量通过/驳回（**走 moderation batch-decision
  终判路径**，带通知与策展同步；不要用 `/photos/batch-approve`——那条不发通知不同步策展）
  + 批量删除（admin，输入「删除」二次确认）+ 详情抽屉（标题/标签编辑、脱敏 EXIF、重跑 AI）。
  缩略图走 `fetchAdminPhotoThumbUrl(photo.id)`（按 ID 请求鉴权媒体接口，fetch+token blob，被驳回/敏感图匿名 404）。
- **创作者主页（公开）**：`GET /api/v1/creators/{username}` 一次返回「资料 + 第一页作品 + 作者作品集」，
  `GET /api/v1/creators/{username}/works?limit&offset` 供「加载更多」；触点是作品详情页作者名
  （公开序列化新增 `uploader_username`，学号与真实姓名仍恒为 null）。计数只统计已通过且非人像敏感
  的作品；作品集只含作者本人 `kind=user`、已发布、公开且至少一张公开作品的专辑；未知或停用账号 404。
  匿名只读，nginx 30s 微缓存。实现 `backend/app/api/v1/endpoints/creators.py`。
  名录 `GET /api/v1/creators?sort=works|views&limit&offset` 返回有公开作品的启用账号（聚合计数 +
  每位 ≤3 张最新封面），`/creators` 页与首页「发现创作者」共用；sitemap 收录 `/u/{username}`。
- **详情页导航（上一张 / 下一张）**：`GET /api/v1/photos/{id}/neighbors?context=latest|collection:<slug>`
  返回当前作品所处的序列（`latest` 按 `coalesce(published_at, created_at)` 倒序；`collection:<slug>`
  按 `collection_photos.position`），以及 `position/total`、前后邻居 id 与一个含当前作品的紧凑窗口
  （`items[]` 只带 id/标题/宽高/AIGC 角标/LQIP 色/thumbnail URL，避免胶片条传完整 EXIF）。候选只含已发布
  且非人像敏感作品；专题不存在或作品不在专题内时自动退回最新流；目标不可访问时 404。实现
  `backend/app/services/photo_navigation.py`（latest 用 keyset 四条小 SQL，不把全站 id 拉进内存）。
  前端：`frontend/src/layouts/PublicLayout.vue` 对 `route.name === 'PhotoDetail'` 使用固定 `key`，
  翻页时复用同一个组件实例（`PhotoDetailView.load(true)` 保留当前帧与邻居序列，等新详情到达后原地替换），
  因此灯箱在 ←/→ 切换作品时不关闭、不重挂载；其它路由仍按 `route.path` 重挂载以保留页面转场。
  频道页（collection）进入作品时补 `?from=collection:<slug>`，详情页翻页沿用同一序列。
- **Milvus / pgvector 本轮不做**（2c4g 装不下 Milvus standalone ≥8GB）；规模上来后加 pgvector + `text-embedding-v4` 回填

## 8. 设计系统

```
底 #fff6f9   卡面 #ffffff   墨 #4a2b35   次级 #63474f
主色 #c93a63（按钮/链接，4.9:1）   标题粉 #e8628c（大字，3.2:1）
四季淡底 春#ffd7e4 夏#d4f0e4 秋#ffdfd6 冬#d6e8f7（深墨字 9.5–10.3:1）
季相强调 春#e36089 夏#3b9c80 秋#b5703c 冬#5692c8
```

- 标题字 **站酷庆科黄油体**，正文 Noto Sans SC
- 圆角：卡 20px / 照片 16px / 控件全圆角；柔影 `0 6px 24px rgba(201,58,99,.10)`
- **CJK 行宽用 `em` 不用 `ch`**（`ch` 在中文下约半个汉字宽，会拆断词）
- 整块色域只承载大字，正文一律深墨
- 资产目录：`design/assets/{art,photo,ref}`，插画统一 WebP
- 品牌资产：`design/brand/` —— 顶栏用 `logo-combo-zh.png`（纯中文，h≥20 可读），
  深色底用 `logo-combo-reverse.png`，favicon 16/32/48 用实心简化版、大尺寸用细节版
- **标题字必须自托管**：`design/fonts/zcool/`（92 分片）。CDN 会静默回退；
  且 CSS 的 `url()` 相对 CSS 文件自身解析，路径写错会 404 而无报错
- **可访问性契约（改公共端组件别破坏）**：
  · 键盘焦点 `:focus-visible` 3px 轮廓（`styles/base.css`），Skip link 指向 `#main`；
  · 触屏（`@media (pointer: coarse)`）可点元素 ≥44×44，桌面 fine pointer 可保留紧凑尺寸；
  · 灯箱/抽屉/对话框：Esc 关闭、Tab 焦点陷阱、打开时聚焦容器、关闭后焦点归还触发元素；
  · 图片 alt 用「标题 · 作者」（装饰性缩略图才允许空 alt），表单 label 与控件 `for/id` 关联；
  · `prefers-reduced-motion: reduce` 下停花瓣与位移动画，图片渐显 420ms，骨架与卡片同比例防 CLS。

## 9. 本地开发

```bash
# 后端（uv + Python 3.12，与生产镜像一致）
cd backend && uv venv --python 3.12 .venv
uv pip install --python .venv -r requirements-dev.txt
# macOS/Linux: source .venv/bin/activate；Windows Git Bash: source .venv/Scripts/activate
uvicorn app.main:app --reload --port 8000
# 本地 SQLite 首次启动自动 create_all；不要对全新 SQLite 跑历史 Alembic 全量迁移。
# PostgreSQL / 生产仍用 alembic upgrade head。
# 可选：requirements-vector.txt（Milvus/bge，默认不装）、requirements-worker.txt（Celery/Redis，默认不用）

# 前端
cd frontend && npm ci && npm run dev
# 生产构建验收（dist + /api 代理到 8001，用来验证拆包/按需引入后的真实产物）
cd frontend && npm run build && npm run preview

# 测试（tests/conftest.py 自动切临时 SQLite，不碰本地 PG）
cd backend && pytest -q

# AI 渠道自检（文本 + 视觉各一次，打印模型/延迟/token/成本）
backend/.venv/bin/python scripts/check_ai.py

# 种子演示数据（幂等；读 NAS/本地清单，口令写 backend/.seed-demo-credentials.json，0600 且不入库）
backend/.venv/bin/python scripts/seed_demo.py --limit 63

# NAS 归档批量上传生产（scan→select→screen→upload 四阶段，状态落 .tmp/nas_upload/state.json）
# screen 用快筛 VLM 标记人像并生成标题；upload 走正式接口（审核/打标/向量化自动）
# 工作站网络注意：httpx 需强制 IPv4（local_address="0.0.0.0"）；CF 大图上行会卡死，
# 用 SSH 隧道直连源站（nginx 18080 或 backend 容器 IP:8000 绕过 25m body 限制）
backend/.venv/bin/python scripts/upload_nas_selection.py scan

# 视觉截图（CDP；截图必须 fromSurface=True，否则淡入 / Ken Burns 这类合成层会缺层）
# headless 自带 --screenshot 也会丢图片层；动画 hero 可先 emulate prefers-reduced-motion 再截
backend/.venv/bin/python scripts/shot.py <url> <out.png> --width 1440 --full --wait 3
```

依赖已分层：`requirements-base.txt` / `-ai.txt` / `-vector.txt` / `-worker.txt` / `-dev.txt`，
外部贡献者不会被强制安装 torch。2026-12-10 最终本地验证：后端 459 passed，前端 vue-tsc、生产构建与搜索可执行测试通过。一键起用 `deploy/docker-compose.prod.yml`；
调研背景见 [`docs/research/2026-11-23-small-vps-deploy.md`](docs/research/2026-11-23-small-vps-deploy.md)。

**2c4g 性能约定（改代码时别破坏）**

- 前端：Naive UI 由 `unplugin-vue-components` + `NaiveUiResolver` 按需引入，
  **不要**在 `main.ts` 里 `app.use(naive)` 全量注册；vite 已把 echarts / naive 运行时 /
  vue 运行时拆成独立 vendor chunk（首屏 gzip 由 ~454KB 降到 ~227KB）。
- 后端：任何 Pillow 解码 / 变体生成 / boto3 上传这类阻塞调用都必须
  `await run_in_threadpool(...)` 或 `asyncio.to_thread(...)`，不要在 async 端点里裸跑。
- 数据库：连接池参数走 `DB_POOL_SIZE` / `DB_POOL_MAX_OVERFLOW` / `DB_POOL_RECYCLE`，
  `uvicorn --workers 2` 时真实连接数 = workers ×（pool_size + max_overflow）。
- 媒体：图片走长缓存 + 预签名跳转，不要新增加「Python 读文件再流式返回」的接口。
- 上传：图片处理受 `UPLOAD_PROCESS_CONCURRENCY`（每 worker 默认 1）信号量约束；
  24MP 单张峰值 RSS ≈ +190MB，`processing_result` 返回后由 `malloc_trim` 归还内存。
  不要去掉信号量或改成无界并发，否则 4G 机器上会被 cgroup OOM kill。
- nginx：`/api/v1/photos/public` 列表（30s）、`/api/v1/photos/public/{id}` 详情（30s）、
  `/api/v1/search`（10s）、`/api/v1/collections`（30s）有匿名只读微缓存，响应带
  `X-Cache-Status`；带 `Authorization` 的请求 `BYPASS`，**不要**把私有鉴权接口加进缓存。
  新增缓存点必须用 `^~` 前缀（`^~ /api/` 会跳过正则 location）。
- 容量基线（cgroup 2 vCPU 模拟，见 `docs/DEPLOY_2C4G.md` §14）：
  混合读 49 req/s（无缓存）→ 301 req/s（开微缓存）；3 张 24MP 并发上传峰值 472MB。
- 插画/装饰大图用响应式小图：`frontend/public/art/*-sm.webp`（900–960px 长边、quality 78，
  体积约为原图 35–45%），模板里 `src` 用 `-sm`、`srcset` 保留原图供大屏 2x 场景。
- 匿名只读接口默认加 nginx 30s 微缓存（`/api/v1/photos/public`、`/photos/public/{id}`、
  `/search`、`/collections`、`/creators`、`/tags/public/popular`、`/photos/{id}/neighbors|similar`），
  响应带 `X-Cache-Status`；带 `Authorization` 一律 BYPASS。
- 性能实测（2026-11-26，公网经 Cloudflare Tunnel）：图片请求从「API 307 往返 2–3s/张」变为
  「COS 预签名直连 ≈0.3s/张」，首页 `apiRedirectImg` 归零；列表 JSON 因签名 URL 每 24 张多约
  17KB gzip，属可接受交换。
- **边缘缓存（历史：Cloudflare Cache Rules 2026-11-26；2026-12-08 起 CF 不再代理，规则失效）**：
  当前缓存口径 = 腾讯 docker nginx 匿名只读 30s 微缓存（见上条）+ 阿里云边缘静态
  （`/assets/` immutable 一年、`index.html` no-cache）。媒体靠浏览器 immutable + ETag 304，
  原图 307 COS 直出。**不要再配置/依赖 CF 边缘缓存或 purge**（`purge_cloudflare_cache.py` 已删）。
  历史配置与验证记录见 `docs/DEPLOY_2C4G.md` §15.9（已标注被 §18 取代）。

## 10. AI 渠道（实测结论，不含 key）

**图像生成 — 阿里云百炼直连**

```
POST https://dashscope.aliyuncs.com/api/v1/services/aigc/image-generation/generation
Header: X-DashScope-Async: enable
Body: {"model":"qwen-image-3.0-pro",
       "input":{"messages":[{"role":"user","content":[{"text":"..."}]}]},
       "parameters":{"size":"1664*928","n":1,"prompt_extend":true}}
→ output.task_id；轮询 GET /api/v1/tasks/{id}
→ 结果在 output.choices[0].message.content[0].image（字段名是 image，不是 url）
```
尺寸用 `*` 不用 `x`；单张约 53s。
`compatible-mode/v1/images/generations` 是 404，`text2image/image-synthesis` 是 400，别走错。

**NewAPI 代理渠道**：`z-image-turbo`(3.8s) 与 `qwen-image-2.0`(6.4s) 可用；
`*-pro` 与 `wan2.7-*` 全部 **502 且恰好 10.0s**，是代理上游 10 秒超时，不是模型问题。
慢模型一律走百炼直连异步接口。

**审核 VLM**：`qwen3-vl-plus` 两渠道均可用；`deepseek-v4.1-flash` 经实测**确认可读图**。

**审核 / Search-Agent 渠道（当前实现）**

- 渠道默认走 OpenAI 兼容中转（`OPENAI_COMPATIBLE_BASE_URL`，见 `backend/.env.example`，凭据不入库）；
  渠道不可用时由 `ai_client` 走 env fallback，可换本地 magpie 代理
- `AI_VISION_MODEL=deepseek-v4.1-flash-1017`；`AI_TEXT_MODEL=deepseek-v4.1-flash-1017`
  （视觉故障备用为 `qwen3-vl-plus`，生图与 embedding 不随此默认值变化）
- 统一原语 `backend/app/services/ai_client.py::chat_json()`：渠道解析（DB provider 优先 → env fallback）、
  预算闸门、超时/429/5xx 重试、JSON 解析失败自动重试一次、用量与成本写 `ai_usage_events`；
  支持有界跨 provider failover（默认最多 3 个、共享 `AI_FAILOVER_TIMEOUT` 总时限），固定模型渠道
  不兼容时跳过，`model_id="*"` 表示多模型网关；4xx/响应信封错误不切渠道，JSON 修复失败后
  可继续下一兼容渠道，异常与用量字段脱敏。后台渠道测试执行极短真实推理，不再只查 `/models`。
- 成本：`AI_MODEL_PRICES`（USD / 1M tokens，前缀匹配）。实测单张审核：快筛 ≈$0.00037、复核 ≈$0.00067；
  63 张种子图里 7 条 L2 审核合计 ≈$0.0047。官方报价 2.1 元/千张（快筛单层）
- **渠道是单点**：代理曾出现 `*-pro` / `wan2.7-*` 全部 502 且恰好 10.0s（上游 10s 超时）。
  因此审核必须异步、超时降级人工、并用 `MODERATION_DAILY_CALL_BUDGET` / `AGENT_SEARCH_DAILY_CALL_BUDGET`
  做日调用熔断（0 = 不限，当前开发期不限）。

## 11. 禁止事项

- 凭据、服务器 IP、SSH 账号、sudo 口令写入仓库任何文件
- 公开响应暴露学号、真实姓名、完整 EXIF、GPS
- 在图片 sitemap 里放会过期的预签名 URL（用稳定的媒体端点）
- 裁切用户原图构图
- AIGC 作品不带显式与隐式标识就放行
- 把 Milvus / torch 变成必装依赖
- 用 `{**model.__dict__}` 构造公开响应
- 生产备份只留在与站点同一块磁盘上（必须异地对象存储；恢复演练见 `docs/DEPLOY_2C4G.md` §17）
- 巡检/告警静默失败（监控必须能发出异常与恢复通知）
- 在 async 端点/后台任务里直接执行 Pillow、boto3、同步文件 IO 等阻塞调用
- 在 `main.ts` 里 `app.use(naive)` 全量注册组件（会打爆首屏体积）

## 12. v1.2–v1.4 已落地功能概要（2026-12-13）

- **v1.2 开源共享底座 + 传播三件套 + 轻社区**（迁移 `1200a1b2c3d4`）：
  - 开源授权协议（`CC0` / `CC-BY-4.0` / `CC-BY-SA-4.0` / `BUCT-NC` / `ARR`）、原子 `downloads` 计数、5 色 `palette_colors`（存量回填 `backend/scripts/backfill_palette_colors.py`）、北化校园邮箱认证徽章（`POST /api/v1/user/buct-verify/{send-code,confirm}`）。
  - 传播工具箱：前端 Canvas 明信片/壁纸/相框工坊（`FrameStudioModal.vue`）、5 色配色工具包（`PaletteKitCard.vue`）、开源随机一图 API（`GET /api/v1/open/random?format=json|redirect|svg` + `/open-api` 交互页）。
  - 轻社区：公开点赞（`/photos/{id}/like`）、评论与回复（`/photos/{id}/comments`）、创作者关注（`/creators/{username}/follow`）、详情页快捷收入专辑（`POST /collections/{id}/photos/{photo_id}`）。
- **v1.3 视觉原生 AI Agent**（迁移 `1300e5f6a7b8`）：
  - 真 Function Calling / Tool-Use 视觉检索 Agent（`ai_client.chat_with_tools` + `agent_search/tool_agent.py` + `POST /api/v1/search/agent/stream` SSE 流式进度、支持 `#1..#12` 多轮指代与图+文混合搜；`VECTOR_MIN_SCORE=0.22` 去噪）。
  - 看图策展与视觉审核闭环：策展助手自动拼接 `P01..P24` 编号缩略图 Contact Sheet 喂给 VLM 并支持多轮微调（`feedback` + `previous_photo_ids`）；二阶段审核复核 `_run_escalation` 传入图片；`GET /api/v1/admin/moderation/stats` 返回 AI vs 人工一致率/误杀/漏判统计。
  - 按需 AI 摄影小助教（`GET/POST /api/v1/photos/{id}/critique`）：Pillow 影调直方图 + EXIF + VLM 结构化点评与后期调色参考，缓存于 `photo_critiques` 表。
- **v1.4 校园二创 Remix 与主题征集**：
  - 校园实景 AI Remix（`POST /api/v1/aigc/remix` + `POST /api/v1/aigc/generations/{id}/publish` 服务端直发草稿免二次上传 + `GET /api/v1/photos/{id}/lineage` 双向血缘谱系）：仅对允许二创且非敏感作品开放，自动继承 `CC-BY-SA-4.0` 并保留 AIGC 显/隐式标识。
  - 主题征集与社区 L1 评审（`/challenges` + `/challenges/:slug` + `POST /api/v1/admin/challenges/{slug}/promote/{photo_id}`）：复用 `collections(kind='challenge')`，社区点赞榜单排序，管理员一键晋升优胜作品进 `featured-picks` 精选集并通知作者。

## 13. 路线图

分期时间表与验收标准见 [`docs/ROADMAP.md`](docs/ROADMAP.md)。