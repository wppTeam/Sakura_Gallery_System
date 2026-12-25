<div align="center">

<img src="design/brand/og-share.png" alt="视觉百花 Sakura Gallery · 北化学生自己的开源创作资源共享平台" width="100%">

# 视觉百花 · Sakura Gallery v2.0 正式开源版

**北化学生自己的开源创作资源共享平台。**

校园的一年，由十二番花信与八处景名索引。<br>
从校园摄影到 AI 二创，保留原始构图，让每次分享带上作者和许可。

<br>

![Vue 3](https://img.shields.io/badge/Vue-3.5-42b883?style=flat-square&logo=vuedotjs&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Python_3.12-009688?style=flat-square&logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-production-336791?style=flat-square&logo=postgresql&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-c93a63?style=flat-square)
![Live](https://img.shields.io/badge/live-buct--sakura.cn-e8628c?style=flat-square)

<br>

[线上站点](https://buct-sakura.cn) · [本地演示](#demo) · [高校适配](#campus) · [开放 API](#open-api) · [技术架构](#技术架构) · [路线图](docs/ROADMAP.md) · [贡献指南](CONTRIBUTING.md)

<a href="https://buct-sakura.cn/open-api">
  <img src="https://buct-sakura.cn/api/v1/open/random?format=svg&amp;cadence=daily" alt="北化每日一图 · 点击查看开放 API" width="620">
</a>

</div>

**Sakura Gallery** is a student-run, open-source platform at Beijing University of Chemical Technology. Publish campus photography and labeled AI art, explore eight campus views, and share work with its attribution and license. Run the [local demo](#demo) with Docker Compose. It generates twelve original illustrations on your machine and needs no cloud account or API key.

<a id="demo"></a>
## 5 分钟零凭据本地演示

安装 Docker（支持 BuildKit）和 Compose v2，在仓库根目录运行一条命令。首次构建需要联网下载基础镜像、字体和依赖，耗时取决于网络与机器性能。

```bash
docker compose -f deploy/docker-compose.demo.yml up --build
```

等 Nginx 启动后打开 **[http://127.0.0.1:8080](http://127.0.0.1:8080)**。无需登录。可用 [就绪检查](http://127.0.0.1:8080/health/ready) 确认数据库与存储状态。

1. 在[探索页](http://127.0.0.1:8080/explore)对比横幅、竖幅和方图，也可以打开[北化八景](http://127.0.0.1:8080/landmarks)，按地标浏览演示插画，点击「AI 重绘此景」预选创作台地标。演示环境关闭了实际生图。
2. 打开[樱色光谱](http://127.0.0.1:8080/spectrum)，从「樱粉」到「墨」选一幅作品，查看五色板，进入分享工坊制作海报。
3. 浏览[演示作者](http://127.0.0.1:8080/u/demo_campus)、[主题征集](http://127.0.0.1:8080/challenges)和[每日一图 JSON](http://127.0.0.1:8080/api/v1/open/random?cadence=daily)。

[演示编排](deploy/docker-compose.demo.yml) 自动启动 PostgreSQL 16，执行 Alembic 迁移和 [seed_demo.py](backend/scripts/seed_demo.py)，再启动 FastAPI 与 Nginx。Pillow 仅用几何图形和渐变绘制 12 幅四季插画，无外部图片或真人肖像。作品以 `CC-BY-4.0` 署名「花信绘社」发布，进入两个编辑专题、一个征集和按时段、色彩自动生成的专题。`demo_campus` 仅用于展示署名，无预设登录口令。

**演示配置仅限本机。** 仅向回环地址开放 8080，媒体保存在本地卷，关闭模型、自动审核和邮件。请勿将其公开部署或导入真实数据。生产环境请使用[独立生产编排与部署指南](docs/DEPLOY_2C4G.md)。

```bash
# 可选，在另一个终端检查计划或重复执行，已有作品不会重复插入
docker compose -f deploy/docker-compose.demo.yml exec backend python scripts/seed_demo.py --dry-run
docker compose -f deploy/docker-compose.demo.yml exec backend python scripts/seed_demo.py --apply

# 停止并保留数据库和媒体。仅在确认要删除演示数据时追加 -v
docker compose -f deploy/docker-compose.demo.yml down
```

## v2.0 核心能力

| 想做什么 | 从哪里开始 |
|---|---|
| 按时间和地点浏览 | 首页校园精选、北化八景、十二番花信与四季筛选。瀑布流按原始比例排版，灯箱跨作品翻页，保留完整构图。 |
| 发布和管理作品 | 选图预审可编辑标题、标签与分类。个人主页、专辑、点赞、评论、关注、收藏、通知、举报和申诉贯通作者工作台。 |
| 检索和策展 | 中文全文检索、以图搜图、色板和画幅筛选。可选 AI Agent 通过 SSE 展示工具调用，支持图文混搜、多轮追问与结果编号指代。AI 策展助手从作者自己的公开作品中提出编排建议。 |
| 创作和二创 | AI 创作台提供校园地标、画风、季节光影配方与草稿预览。Remix 使用允许改编的作品，保留原作关联和相同方式共享许可。作品详情提供配色与可选 AI 摄影建议。 |
| 分享与引用 | **分享工坊 2.0** 在浏览器制作海报，服务端为公开作品与专题渲染动态 OG 卡片。**小编引用包 ZIP** 在导出前复核可见性和许可，可打包 1–9 件作品，包含 JPEG、署名、公众号 Markdown、授权说明和清单。 |
| 管理社区 | 主题征集、热度榜和精选推荐，后台提供审核队列、申诉与举报处理、权限管理、AI 成本和分享统计。 |

<a id="open-api"></a>
## 开源每日一图 API

[开放 API 页面](https://buct-sakura.cn/open-api) 提供匿名调用示例。`GET /api/v1/open/random` 默认在已通过审核、非敏感且采用开放许可的作品中选图。用 `cadence=daily` 取得每日一图，省略则随机。支持 `season`、`period`、`aspect`、`palette` 筛选以及 `format=json|svg|redirect`。

```bash
curl 'http://127.0.0.1:8080/api/v1/open/random?cadence=daily&format=json'
```

将下面的卡片嵌入 README，或参考[博客图墙](examples/blog-wall/index.html)和 [Chrome MV3 新标签页](examples/new-tab/README.md)。再发布时请保留作者、来源、许可与适用的 AI 标识。

```markdown
[![北化每日一图](https://buct-sakura.cn/api/v1/open/random?cadence=daily&format=svg)](https://buct-sakura.cn/open-api)
```

<a id="campus"></a>
## 高校零代码自定义配置

复制 [campus.default.json](backend/app/config/campus.default.json) 为本校 JSON，修改站点名称、学校、校区列表、`campus_email_domains`、地标、花信和画风配方。后端按顶层键覆盖默认值，数组需提供完整列表。静态品牌图片、八景分类和演示数据仍使用北化素材。

本地启动后端前设置 `CAMPUS_CONFIG_PATH` 为文件绝对路径。使用 Compose 时，将自定义文件放到 `deploy/campus.json`，在 `deploy/campus.override.yml` 写入以下配置。

```yaml
services:
  backend:
    environment:
      CAMPUS_CONFIG_PATH: /app/campus.json
    volumes:
      - ./campus.json:/app/campus.json:ro
```

```bash
docker compose -f deploy/docker-compose.demo.yml -f deploy/campus.override.yml up --build
```

重启后检查 [校园配置](http://127.0.0.1:8080/api/v1/open/campus-config)。文件缺失或 JSON 无效时会回退默认值。配置会公开展示，请勿写入凭据。

## 为什么是「视觉百花」

平台用花期、地点和季节组织作品，灵感来自北化校园。

- **宿舍以花命名**：樱花苑、玉兰苑、紫竹苑、杏坛苑
- **一春十二番花信**：迎春、玉兰、杏、连翘、桃、樱花、二月兰、郁金香、海棠、紫花地丁、牡丹、芍药
- **景观名录里有北化八景**：化彩三台、馆声凫影、镜湖书柳、小荷听书、花海晴光、平湖跃金、花海聆淙、烟雨玉屏
- **一年有四季色域**：春粉、夏绿、秋橘、冬蓝，整块色域只承载大字，正文一律深墨

所以探索页的顶端是「此刻」——按节气算出现在是什么季节、下一番花信何时开；
照片按**原始宽高比**排进瀑布流，不裁切、不拉伸；
每张作品都带着作者署名与授权协议。校园的时间与地点，就是平台的信息架构。

## 产品一览

> 以下为公共端设计原型 [`design/index.html`](design/index.html) 的真实截图（浏览器直接打开即可交互，纯静态）。
> 原型中的照片为 Wikimedia Commons 开放授权占位素材，接入真实投稿后替换。

<img src="docs/assets/readme/explore-1440.webp" alt="探索页：此刻节气、十二番花信、真实比例瀑布流" width="100%">

<p align="center"><sub><b>探索页</b> · 「此刻」按节气定位 · 十二番花信做浏览轴 · 按真实宽高比排瀑布流</sub></p>

| 四季色域 | 北化八景 |
|:---:|:---:|
| <img src="docs/assets/readme/seasons-1440.webp" alt="四季页：春的樱花色域与花信索引" width="100%"> | <img src="docs/assets/readme/views-1440.webp" alt="八景页：北化八景策展轴与投稿入口" width="100%"> |
| 春 / 夏 / 秋 / 冬 四套淡色域，一季一索引 | 八景取自真实景观名录，每景可由学生持续投稿 |

<p align="center">
<img src="docs/assets/readme/explore-390.webp" width="300" alt="手机端探索页">
<br>
<sub><b>390px 手机端</b> · 同一套信息架构重排 · 桌面 / 平板 / 手机三宽度门禁实测 0 FAIL / 0 WARN</sub>
</p>

## 发布、审核与授权

- **三级发布**。低风险 L0 原创摄影满足置信度要求可自动放行，L1 推荐位需评审，涉及可识别人物、侵权风险或换脸的 L2 作品强制前审。声明 AIGC 的作品至少进入 L1，不自动放行。
- **AI 审核与打标**。规则先查格式、GPS、感知哈希与生成痕迹，视觉模型快筛同时给出标签和分类。高风险或低置信度样本进入推理复核。审核队列持久化，PostgreSQL 用 `FOR UPDATE SKIP LOCKED` 领取任务。模型故障时作品保持待审，交由人工处理。详见 [AI 平台](docs/AI_PLATFORM.md)。
- **AIGC 法定标识链路**。投稿强制声明，卡片和详情显式标注「AI 生成」。下载 JPEG、PNG、WebP 时在返回文件中写入隐式 XMP 标识，保留库内原图。GIF 暂不支持写入。图生图和换脸另需确认授权。
- **隐私与构图**。公开身份使用用户名与署名，公开 EXIF 采用白名单，剥离 GPS。敏感人像默认从匿名浏览与分享中排除。响应式变体长边最高 2400px，WebP 与 JPEG 均保留原比例。

## 技术架构

```mermaid
flowchart TB
    U[浏览器 / 手机] --> N[Nginx 反向代理]

    subgraph APP[应用]
        FE[Vue 3 公共端]
        AD[admin 后台 · Naive UI]
        API[FastAPI · /api/v1]
    end

    N --> FE
    N --> AD
    N --> API

    API --> DB[(PostgreSQL)]
    API --> S3[(本地 / S3 / 混合存储)]
    API -.可选.-> R[(Redis + Celery)]
    API -.可选.-> V[(Milvus + bge-small-zh-v1.5)]
    API -.可选.-> AI[AI 渠道<br/>VLM 审核 · 打标 · 查询改写 · 生图]
```

| 层 | 选型与职责 |
|---|---|
| 前端 | Vue 3.5 + Vite 7 + TypeScript + Naive UI + Tailwind 4；admin 后台沿用 Naive UI |
| 后端 | FastAPI + SQLAlchemy 2 + Alembic 迁移；RBAC、审计日志、通知、收藏已具备 |
| 数据 | PostgreSQL（生产），本地开发默认 SQLite；`pg_trgm` + `tsvector` 做跨类型全文检索 |
| 资产 | 本地 / S3 / hybrid 三种存储；生产由原图 COS 冷存 + 热媒体源站本地交付组成；图片变体预生成，热媒体 FileResponse 长缓存，冷原图预签名 307 跳转 |
| 可选增强 | Redis + Celery（默认 BackgroundTasks）；Milvus 语义检索缺失时优雅降级 |
| AI | 统一原语 `backend/app/services/ai_client.py::chat_json()`（渠道解析 / 预算闸门 / 重试 / JSON 修复 / 用量落库）；审核模型按渠道配置；生图走百炼异步 |
| 交付 | `deploy/docker-compose.prod.yml` 一键起（PostgreSQL + uvicorn --workers 2 + nginx）；面向 2c4g 单机，逐步上机文档见 [`docs/DEPLOY_2C4G.md`](docs/DEPLOY_2C4G.md) |

## 本地开发

<details>
<summary>Python 3.12、SQLite 与 Node 22 分开运行</summary>

### 后端

```bash
cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv -r requirements-dev.txt

# 激活环境（三选一）
source .venv/bin/activate          # macOS / Linux
source .venv/Scripts/activate      # Windows Git Bash
# .venv\Scripts\Activate.ps1       # Windows PowerShell

uvicorn app.main:app --reload --port 8000
```

本地默认使用 SQLite，首次启动会自动建表，无需先装 PostgreSQL。**全新 SQLite 库不要执行历史
`alembic upgrade head`**：早期迁移含 PostgreSQL 专用约束操作；Alembic 全量迁移用于 PostgreSQL
和生产环境。需要管理员时设置 `ADMIN_EMAIL`，从 `backend/` 运行 `python ../scripts/create_admin.py`，只在本地保存生成的登录信息。

### 前端

```bash
cd frontend
npm ci
npm run dev
```

- 前端 http://localhost:5173
- API 文档 http://localhost:8000/docs
- 新版公共端设计原型：直接用浏览器打开 [`design/index.html`](design/index.html)（纯静态，无需构建）

> 新版公共端已落进 `frontend/src`（首页 / 探索页 / 详情页 / Agent 检索页 / 审核队列），
> `design/` 中的原型保留作设计参照；admin 后台沿用 Naive UI 不动。
> 生产构建用 `npm run build` 后 `npm run preview` 验证（预览端口 5175，`/api` 反代到 8001）。

### 配置

复制 `backend/.env.example` 为 `backend/.env`；生产部署复制 `deploy/.env.prod.example` 为 `deploy/.env.prod`（`chmod 600`，绝不入库）。
**真实凭据不提交仓库**，脚本通过环境变量读取：

| 变量 | 用途 |
|---|---|
| `SECRET_KEY` | JWT 签名（生产必须自定义，否则拒绝启动） |
| `DATABASE_URL` | 数据库连接（本地默认 SQLite） |
| `S3_ENDPOINT` / `S3_BUCKET` / `S3_ACCESS_KEY` / `S3_SECRET_KEY` | 对象存储 |
| `SITE_BASE_URL` | 公开分享、OG 卡片与站点地图的完整地址 |

### 测试

```bash
(cd backend && .venv/bin/python -m pytest -q)
(cd frontend && npm run test:v20 && npm run build)
```

更多部署细节见 [`DEPLOY.md`](DEPLOY.md)，接口清单见 [`docs/API.md`](docs/API.md)，
线上排障见 [`docs/SOP.md`](docs/SOP.md)。

</details>

## 版本与路线图

**2026-12-25 · v2.0 正式上线**。摄影与 AIGC 当前由 `photos` 表承载。M6 PPT 校园模板专区和统一 `works` 基表规划至 **v2.1**。查看[已交付里程碑与后续验收计划](docs/ROADMAP.md)。

## 设计系统

樱花粉柔色系 + 二次元取向。全部对比度为脚本实测，非目测。

```text
底 #fff6f9   卡面 #ffffff   墨 #4a2b35   次级 #63474f
主色 #c93a63（按钮 / 链接，4.9:1）   标题粉 #e8628c（大字 3.2:1）
四季淡底 春 #ffd7e4  夏 #d4f0e4  秋 #ffdfd6  冬 #d6e8f7（深墨字 9.5–10.3:1）
季相强调 春 #e36089  夏 #3b9c80  秋 #b5703c  冬 #5692c8
```

- 标题字 **站酷庆科黄油体**（自托管，92 个 unicode-range 分片），正文 Noto Sans SC
- 圆角：卡 20px / 照片 16px / 控件全圆角；柔影 `0 6px 24px rgba(201,58,99,.10)`
- **CJK 行宽用 `em` 不用 `ch`**（`ch` 在中文下约半个汉字宽，会拆断词）
- 品牌资产在 [`design/brand/`](design/brand/)：组合标、纯中文版、反色版、图形标、
  「北化创作者」认证徽章、1200×630 社交分享图、favicon 全套（16/32/48 用实心简化版）

完整色板、字体与踩坑记录见 [`design/DIRECTION.md`](design/DIRECTION.md)。

## 安全与贡献

请阅读[贡献指南](CONTRIBUTING.md)和[开发约定](AGENTS.md)。发现安全问题请按[安全策略](SECURITY.md)私下报告。早期版本曾含敏感配置，使用过旧副本的部署者应轮换相关凭据。不要在仓库、Issue、截图或日志中公开连接信息和个人数据。

## 许可证

本项目源代码基于 **[MIT License](LICENSE)** 开源发布。
平台托管与展示的摄影、插画与 AI 生成作品版权归各自创作者所有，遵循作品页面标注的 Creative Commons（`CC0` / `CC-BY-4.0` / `CC-BY-SA-4.0`）或校园非商用授权协议；原型占位素材署名见 [`design/assets/credits.json`](design/assets/credits.json)。

## 第三方素材

`design/assets/photo/` 中的摄影作品来自 Wikimedia Commons，依各自 CC 协议使用，
作者与协议见 `design/assets/credits.json` 与原型页脚署名。
这些照片仅供原型占位。

`design/assets/art/` 的插画为 AI 生成（阿里云百炼 `qwen-image-3.0-pro`），页面明确标注，不冒充摄影作品。
首屏主视觉为项目自制。字体：站酷庆科黄油体与 Noto Sans SC，依 SIL Open Font License 使用。

<div align="center">
<br>
<sub>视觉百花 · 为每一届入学的人，留下上一届看到的校园。</sub>
</div>
