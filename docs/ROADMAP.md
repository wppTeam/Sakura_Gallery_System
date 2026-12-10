# 视觉百花 Sakura Gallery — 分期时间表

> 制定 2026-11-23。开发指南与约定见 [`AGENTS.md`](../AGENTS.md)，设计方向见 [`design/DIRECTION.md`](../design/DIRECTION.md)。
>
> 范围决策：三类内容全做，**摄影与 AIGC 为主，模板排后**；三级发布 + Agent 审核一步到位；
> 字体不硬拦只标风险；品牌资产四件全做，透明 PNG 即可不要求 SVG。
>
> **状态校准（2026-12-10）**：下列勾选以代码与生产实证为准，里程碑日期是原计划而非交付承诺。
> M1–M5 的核心能力已提前交付，但不等于每个子项都完成；`works` 基表、模板专区和开源发布收尾仍待做。

---

## 总览

| 里程碑 | 日期 | 主题 | 依赖 |
|--------|------|------|------|
| **M0** | 11/24 – 11/30 | 地基：数据模型 + 资产管线 + 隐私修复 | — |
| **M1** | 12/01 – 12/07 | 品牌资产 + 公共端骨架 + 探索页 | M0 |
| **M2** | 12/08 – 12/14 | AIGC 专区（含法定标识链路） | M0 |
| **M3** | 12/15 – 12/21 | Agent 审核（规则 + 快筛 + 复核） | M0, M2 |
| **M4** | 12/22 – 12/28 | 检索与 Agent 搜索 | M0, M2 |
| **M5** | 12/29 – 01/04 | 详情页 + 摄影师主页 + 社区互动 | M1, M3 |
| **M6** | 01/05 – 01/11 | 模板专区 | M0, M3 |
| **M7** | 01/12 – 01/18 | 开源发布 v1.0 | 全部 |

**关键路径**：M0 → M1 → M5。资产管线不先做完，真瀑布流没有素材可排。
**可并行**：M2 与 M1；M4 与 M3。

---

## M0 · 地基（11/24 – 11/30）

先把地基改对，否则后面全是返工。

- [ ] **works 基表 + kind 判别 + 三张元数据表** Alembic 迁移；存量 photos 数据平移，保留旧 id
- [x] **隐私修复**：公开响应使用白名单 schema，剔除学号 / 真实姓名 / 完整 EXIF
- [x] **废除强制裁切**：`image_processing.py` 保留原始宽高比，只缩长边、不放大
- [x] **多尺寸变体**：长边 320/640/1080/1600/2400，WebP + JPEG 兜底，20px LQIP
- [x] **GPS 剥离**：入库即去除，公开变体不含定位
- [x] **回填脚本** `scripts/backfill_variants.py --dry-run`，幂等补齐文件与元信息
- [x] **图片交付改道**：hybrid 热媒体 FileResponse 长缓存，冷原图 307 预签名跳转
- [x] `Cache-Control: immutable` + ETag
- [x] 删除存储层硬编码 SSH + `mc pipe` 写入兜底
- [x] 分页硬上限、配置 TTL 缓存、PG 连接池参数

**验收**：迁移可 upgrade/downgrade；同一张 16:9 全景在列表与详情均完整不裁切；
未登录请求 `/photos/public` 的响应里 grep 不到学号与 exif_data；回填 dry-run 报告出体积估算。

---

## M1 · 品牌与公共端骨架（12/01 – 12/07）

- [x] **品牌四件**（品牌设计师）：组合标、单独图形标、北化创作者徽章、OG 分享图
- [x] 图形标导出多尺寸 PNG：32 / 48 / 180 / 192 / 512 + favicon
- [x] 四季插画、专区封面、空态插画、默认头像与专辑封面资产
- [x] **token 落进 frontend/src**：CSS-first `@theme`、Naive `themeOverrides`，亮色默认
- [x] **应用壳**：真导航 + 桌面搜索 + 移动抽屉 + 用户菜单
- [x] **探索页真瀑布流**：真实 aspect_ratio + srcset + LQIP + 骨架屏
- [x] 首页去掉摄影大赛硬编码
- [x] **删死代码**：旧 `Gallery.vue`、旧 `SearchView.vue`、`UniformGrid.vue`
- [x] 接 `vue-tsc`（`npm run build` 已同时检查 TS 与 `.vue`）
- [ ] 接 eslint、prettier（统一 lint/format 仍待补）
- [x] 接通全局错误提示（`App.vue` 的 `ErrorHandlerBridge` 已接入 Naive UI message）
- [x] 修复路由 default-deny 的公开页与 catch-all 边界问题

**验收现状**：公共端已在 1440/390 验收，`vue-tsc` 与 `npm run build` 通过，全局错误处理与公开路由已修复；
eslint / prettier 尚未统一接入，因此 M1 是「核心页面与类型门禁已交付」，不是全部工程治理项关闭。

---

## M2 · AIGC 专区（12/08 – 12/14）

**法定标识四件套必须齐，缺一不可放行。**

- [x] AIGC 生成信息落地：model / provider / prompt / prompt_public / params / seed / source_work_id
      （当前存于 `photos.aigc_meta`，统一 `aigc_meta` 分表仍随 M0 重构）
- [x] **上传强制声明**：`aigc_declared` 必填，声明后记录生成信息与声明时间
- [x] **显式标识**：列表角标 + 详情页说明区，文案明确「AI 生成」
- [x] **隐式标识**：JPEG / PNG / WebP 下载写入 XMP，`label_written` 落库
- [x] 图生图 / 换脸类额外限制与 L2 强制前审
- [x] AIGC 上传流：模型与参数可选公开，提示词可分享
- [ ] kind facet 接入统一检索与筛选（待 M0 跨类型模型后完整落地）
- [x] AIGC 专区页：`/aigc` 真实作品瀑布流，展示模型与公开提示词，支持复制提示词/进入创作台；统一跨类型 facet 与分组仍随 M0 完善

**验收**：投一张 AIGC → 列表有角标 → 详情有说明 → 下载文件用 exiftool 能读到标识；
未声明的 AIGC 无法进 aigc kind。

---

## M3 · Agent 审核（12/15 – 12/21）

三层，模型与延迟已实测（见 AGENTS.md §10）。

- [x] **规则前置层（摄影/AIGC）**：GPS 存在性、感知哈希查重、AIGC 元数据探测、类型与体积校验
- [ ] PPTX `fontTable` 字体清单抽取（归 M6 模板管线，尚未实现）
- [x] **快筛**：`qwen3-vl-plus`，输出结构化 JSON 判定 + suggested_tier
- [x] **复核**：`deepseek-v4.1-flash`，`max_tokens` 给足，**仅 L2 或低置信样本**
- [x] 持久化队列 + 内嵌 worker；失败降级、崩溃回收、耗时/token/成本入库
- [x] **人工队列 UI**：展示 agent 判定、依据、原图与规则命中项，人做终判
- [x] 三级发布判定落库：符合条件的 L0 自动放行、L1 评审、L2 前审阻塞
- [x] 审计日志埋点复用现有 `AuditLog`
- [x] 成本护栏：日预算 + 异常/超预算降级，不阻塞上传

**验收**：L0 样本全自动放行且耗时 < 5s；L2 样本进人工队列并带 agent 意见；
断网或超预算时系统降级不崩；审核结论可追溯到模型版本与规则命中。

---

## M4 · 检索与 Agent 搜索（12/22 – 12/28）

- [x] **pg_trgm + tsvector** 摄影全文索引，应用层汉字二元组，无 Milvus 硬依赖
- [ ] AIGC 提示词、模板文本与跨 kind 统一索引（待 M0/M6）
- [x] Milvus 降为可选增强；生产向量检索使用 PG bytea + numpy 余弦
- [x] **Agent 搜索**：意图分解 → facet/词法/向量检索 → 结果解释 → 多轮追问；异常降级 fast
- [x] 搜索建议 typeahead、结构化 facet、拍摄时段筛选
- [ ] 搜索结果按 kind 分组与跨类型视觉区分（当前 AIGC 有角标，跨类型分组待 M0）

**验收**：无 Milvus 环境下中文搜索可用；「找昌平下雪的照片」能命中 kind=photo + 校区 + 雪；
「适合答辩的模板」能命中 kind=template + 用途 facet。

---

## M5 · 详情页与社区（12/29 – 01/04）

- [x] **作品详情页**：缩放/手势/键盘、作者、授权与引用、参数、视觉相似、上一张/下一张
- [x] **创作者主页** `/u/{username}`：公开资料、头像/简介、作品流与公开专辑
- [ ] 关注与认证徽章完整链路（公开身份已隔离学号/真名）
- [x] User 改造：`student_id` nullable，username/display_name/avatar/bio；公开身份不用学号
- [x] 开放注册 + 邮箱验证；邀请码/审批开关保留作控流
- [ ] 北化认证（校园邮箱或学号人工核）
- [ ] Like / Comment / Follow
- [x] Collection / Report（用户专辑、收藏、侵权举报与受理下架）
- [x] 审核、复核、权限与系统通知中心
- [ ] 点赞/评论/关注/收录等社区通知扩展
- [x] 我的作品改为作者工作台 + 状态统计与筛选
- [x] 专题详情与策展序列浏览（独立八景专页的信息架构仍可继续增强）

**验收**：浏览 → 投稿 → 互动闭环可走通；公开主页 grep 不到学号；
被拒作品能看到原因并重投。

---

## M6 · 模板专区（01/05 – 01/11）

- [ ] `template_meta` + S3 直传 + 预签名下载
- [ ] **LibreOffice headless** 容器内异步渲染 pptx → 预览图
- [ ] **字体清单解析** + 风险等级标注 + 详情页明示（**不硬拦不拒收**）
- [ ] 模板 facet：用途（答辩/组会/招新/课程汇报）、风格、比例、页数
- [ ] 首批示例模板：用开源字体（思源/霞鹜/站酷）生成一批，避免空架子
- [ ] 下载计数与授权提示

**验收**：投一个 pptx → 自动出预览 → 字体清单与风险等级可见 → 可下载；
含商业字体的模板不被拒收但风险明示。

---

## M7 · 开源发布 v1.0（01/12 – 01/18）

**发布前必过项，不可跳。**

- [ ] **凭据轮换**：旧 AGENTS.md 曾明文记录服务器 IP / SSH 账号 / sudo 口令 / SECRET_KEY /
      PG 与 MinIO 密钥，且仓库已公开。先确认这些是否在线上栈复用；复用则按泄露处置
- [ ] `SECRET_KEY` 轮换需先重加密 `ai_provider_configs`（Fernet 由 SECRET_KEY 派生），
      长期拆成 `DATA_ENCRYPTION_KEY` / `SECRET_KEY` 双密钥
- [ ] **git 历史清洗**：`git filter-repo` 移除凭据文件；三个公开副本都要处理
      （源头 `JackWPP/BUCT_Media_System`、fork `wppTeam/Sakura_Gallery_System`、
      第三方 fork 不在控制内）；断开 fork 关系；force-push 前通知协作者
- [ ] 装 `gitleaks` pre-commit + 开 GitHub Secret Scanning 与 Push Protection
- [ ] **LICENSE**（待定：代码 AGPL-3.0 或 MIT；照片依作者所选协议）
- [x] 依赖分层 base / ai / vector / worker / dev；Docker Compose 一键起
- [ ] CI：lint + vue-tsc + pytest + build（`ci.yml` 已覆盖 pytest、真实 PG 空库迁移、vue-tsc、搜索测试与前端 build；eslint/prettier 和自动 CD 待补）
- [ ] README 中英双语、CONTRIBUTING、SECURITY.md、Issue/PR 模板（README 已有英文摘要，其余待补）
- [ ] 机构耦合配置化：taxonomy 种子、AI 提示词里的校名与楼宇词表抽成可替换文件
- [ ] 示例种子数据（不含北化真实学生肖像）

**验收**：全新环境 `docker compose up` 可访问；仓库 grep 不到任何凭据；
CI 全绿；README 能让陌生人在 5 分钟内跑起来。

---

## 风险与降级

| 风险 | 影响 | 应对 |
|------|------|------|
| 8 周到 v1.0 偏激进 | 延期 |  slipping 时先砍 M6 模板专区，保 M0–M5 的摄影 + AIGC 闭环 |
| 审核人力只有项目所有者 | L2 积压 | Agent 快筛 + 规则前置把 L2 压到最小；必要时 temporarily 关闭 L2 类投稿 |
| 模板首批无内容 | 专区空架子 | M6 自带开源字体示例模板生成 |
| AI 渠道限流或超时 | 审核/生图阻塞 | 双渠道互备；慢模型走百炼异步；超预算降级纯规则 |
| 第三方 fork 无法清除凭据 | 泄露不可回收 | 以轮换为唯一有效补救，清洗只是卫生 |
| 变体回填耗时与存储膨胀 | 磁盘带宽 | 分批后台跑，dry-run 先估体积，旧变体延迟清理 |
| 共享源站磁盘与备份膨胀 | PG/整站写盘失败 | hybrid 不重复打包热媒体；每日 PG 异地备份；监控磁盘，清理其他项目镜像需单独盘点 |

## 待定

- LICENSE 选型（AGPL-3.0 vs MIT）
- 「视觉百花」与英文「Sakura Gallery」意象是否需要统一
- 首批模板来源（自制 / 同学投稿 / 代码生成示例）