# 视觉百花 Sakura Gallery — 2c4g 单机生产部署指南

> 适用机型：**2 vCPU / 4 GB 内存 / 40 GB+ 磁盘** 的单台公网 Linux 服务器（Ubuntu 22.04/24.04、Debian 12 均可）。
> 目标：`docker compose up -d --build` 一条命令拉起「PostgreSQL 16 + FastAPI 后端 + nginx 前端」，
> 不依赖 MinIO / Redis / Celery / Milvus，实测运行态 1.0–1.3 GB、峰值 1.6–2.2 GB（§14），swap 兜底。
>
> **本文件与 deploy/ 下所有模板均不含任何真实凭据、服务器 IP 或密钥。**
> 真实值只写在 `deploy/.env.prod`（已被 `deploy/.gitignore` 忽略，权限 600）。
>
> **阅读顺序（2026-12-10 更新）**：§1–§14 是通用 Compose 部署与验证；§15–§17 含带日期的历史实测；
> 当前线上分层架构、hybrid 存储与 ACR 发版以 **§18 + 根 `HANDOFF.md`** 为准。
> Cloudflare Tunnel / CF 缓存段落仅作历史参考，不要据此执行 purge 或重建 tunnel。

---

## 1. 方案总览

```
                     公网 80/443
                         │
      ┌──────────────────┴───────────────────┐
      │ 宿主机（可选）：Caddy / certbot 终止 TLS │
      └──────────────────┬───────────────────┘
                         │ HTTP（127.0.0.1:8080 或 :80）
┌────────────────────────┴─────────────────────────────┐
│ docker compose 项目 sakura-gallery（bridge 网络）      │
│                                                      │
│  nginx:1.27-alpine  ← 唯一对外端口（HTTP_PORT）        │
│    ├── /             Vite 产物（SPA try_files）        │
│    ├── /assets/      hashed 静态资源，1y immutable     │
│    └── /api/ ──► backend:8000                         │
│                                                      │
│  backend（python:3.12-slim + uvicorn --workers 2）     │
│    ├── 启动时：等 PG → alembic upgrade head → uvicorn  │
│    └── uploads 命名卷（STORAGE_BACKEND=local 时）      │
│                                                      │
│  postgres:16-alpine  ← 仅容器网络可见                  │
│    └── pgdata 命名卷（shared_buffers=512MB 等调参）    │
└──────────────────────────────────────────────────────┘
```

设计取舍（为什么不是「全家桶」）：

| 决策 | 原因 |
|------|------|
| 不装 MinIO，默认 `STORAGE_BACKEND=local` | 单机 2c4g 上再跑 MinIO 至少多 300MB 常驻内存；需要对象存储时接 Cloudflare R2/OSS（§6），2c4g 只承担 S3 客户端 |
| 不用 Redis / Celery，`TASK_QUEUE_BACKEND=background` | 后台任务用进程内 BackgroundTasks + DB outbox；少 2 个容器、少 1 个单点 |
| 不装 Milvus / torch | Milvus standalone ≥8GB 内存，2c4g 装不下；检索走 PG `pg_trgm` + `tsvector`（AGENTS.md §7） |
| `uvicorn --workers 2` | 2 vCPU 下多开 worker 只会抢 GIL + 翻倍内存与 DB 连接 |
| PG `shared_buffers=512MB` | 4GB 机器的常见取法（≈1/8 内存），再大挤占应用层 |
| 图片 `local` 模式由后端 FileResponse 输出 | 简单但吃 Python worker CPU；流量上来后切 R2/OSS 预签名（§6） |

---

## 2. 交付文件清单

| 文件 | 作用 | 备注 |
|------|------|------|
| [`deploy/docker-compose.prod.yml`](../deploy/docker-compose.prod.yml) | 生产编排：3 服务 + 2 卷 + 内存上限 + 健康检查 | 要求 Compose ≥ v2.24（`env_file.required`） |
| [`deploy/Dockerfile.backend`](../deploy/Dockerfile.backend) | 后端多阶段镜像（依赖层/代码层分离，非 root uid 10001） | 构建上下文 `backend/`；entrypoint 以 heredoc 内联 |
| [`deploy/Dockerfile.frontend`](../deploy/Dockerfile.frontend) | 前端 `node:22-alpine` 构建 → `nginx:1.27-alpine` 托管 | 构建上下文为**仓库根** |
| [`deploy/Dockerfile.frontend.dockerignore`](../deploy/Dockerfile.frontend.dockerignore) | 前端构建上下文白名单（只放行 `frontend/` 与 `deploy/nginx.prod.conf`） | 自动生效，无需额外参数 |
| [`deploy/nginx.prod.conf`](../deploy/nginx.prod.conf) | 生产 nginx：SPA + 反代 + 长缓存 + 限流 + 安全头 | 容器内 `/etc/nginx/conf.d/default.conf` |
| [`deploy/entrypoint.sh`](../deploy/entrypoint.sh) | 环境自检 → 等 PG → `alembic upgrade head` → `exec uvicorn` | 与 Dockerfile heredoc 内容逐字节一致 |
| [`deploy/.env.prod.example`](../deploy/.env.prod.example) | 全部环境变量模板（占位值） | 复制为 `.env.prod` 后填值 |
| [`deploy/.gitignore`](../deploy/.gitignore) | 确保 `.env.prod` 永不入库 | |
| [`deploy/backup.sh`](../deploy/backup.sh) | PG 本地 dump + s3/hybrid 异地上传；仅 local 默认打包 uploads | 配合 cron；改后须同步服务器 |
| [`backend/.dockerignore`](../backend/.dockerignore) | 后端构建上下文排除（`.venv`/`uploads`/`.env`/tests…） | 889MB uploads 不进上下文 |
| [`frontend/.dockerignore`](../frontend/.dockerignore) | 前端独立构建时的排除清单 | 生产镜像走 deploy 里的专用 ignore |
| `docs/DEPLOY_2C4G.md`（本文件） | 部署 / 运维 / 排障手册 | |

> 仓库里旧的 `deploy/deploy.sh`、`deploy/nginx.conf`、`deploy/.env.production.example`
> 属于上一代方案（裸机 + systemd + 宿主 nginx），仅作历史参考；请勿与新方案混用。
> 根 `DEPLOY.md` 已改为当前部署入口，不再包含旧操作命令。

---

## 3. 服务器准备（一次性）

### 3.1 系统与 swap（**必做**）

4GB 机器在「构建镜像 + PG + 2 worker」并发时内存会顶到上限，必须有 swap 兜底。

```bash
# 时区
sudo timedatectl set-timezone Asia/Shanghai

# 4GB swap（至少 2GB，推荐 4GB）
sudo fallocate -l 4G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# 尽量不用 swap，但 OOM 前允许ultima回收
echo 'vm.swappiness=10'   | sudo tee /etc/sysctl.d/99-sakura.conf
echo 'vm.overcommit_memory=1' | sudo tee -a /etc/sysctl.d/99-sakura.conf
sudo sysctl --system

free -h   # 确认 Swap 行不为 0
```

### 3.2 Docker Engine + Compose 插件

```bash
# 官方脚本（国内可换阿里云镜像源：见 https://developer.aliyun.com/mirror/docker-ce）
curl -fsSL https://get.docker.com | sudo sh
sudo systemctl enable --now docker
docker --version && docker compose version
# 要求：Docker ≥ 24（BuildKit 默认开启，Dockerfile 用到 COPY heredoc）
# 要求：Compose ≥ v2.24（env_file 的 path/required 长语法）
```

Docker 守护进程日志上限兜底（compose 已对每个容器限制，这里是全局保险）：

```bash
sudo tee /etc/docker/daemon.json >/dev/null <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
EOF
sudo systemctl restart docker
```

### 3.3 防火墙与 SSH 防护

```bash
sudo apt-get update && sudo apt-get install -y ufw fail2ban
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable

sudo systemctl enable --now fail2ban
# 建议同时：禁用密码登录（PasswordAuthentication no）、改用密钥 + 非 22 端口
```

### 3.4 目录与部署用户

```bash
sudo useradd -m -s /bin/bash deployer      # 或用现有账号
sudo mkdir -p /opt/sakura-gallery /var/backups/sakura-gallery
sudo chown -R deployer:deployer /opt/sakura-gallery /var/backups/sakura-gallery
sudo chmod 700 /var/backups/sakura-gallery
# 把 deployer 加入 docker 组（等效 root 权限，注意安全）
sudo usermod -aG docker deployer
```

---

## 4. 部署步骤

以下命令均在仓库根目录（如 `/opt/sakura-gallery`）执行。可把公共参数固化成别名：

```bash
alias sakura='docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod'
```

### 4.1 拉代码

```bash
git clone <仓库地址> /opt/sakura-gallery
cd /opt/sakura-gallery
git log -1 --oneline
```

### 4.2 配置环境变量（唯一需要手工填凭据的一步）

```bash
cp deploy/.env.prod.example deploy/.env.prod
chmod 600 deploy/.env.prod

# 生成 SECRET_KEY（≥32 字符，脚本会校验）
python3 -c "import secrets; print(secrets.token_urlsafe(64))"
# 生成数据库口令（urlsafe 字符可直接放 DATABASE_URL）
python3 -c "import secrets; print(secrets.token_urlsafe(24))"

${EDITOR:-vim} deploy/.env.prod
```

必须改的项：

| 变量 | 说明 |
|------|------|
| `POSTGRES_PASSWORD` | 数据库口令（`docker` 初始化时写入 pgdata） |
| `DATABASE_URL` | 与上面口令**完全一致**：`postgresql+asyncpg://sakura:<口令>@postgres:5432/sakura_gallery` |
| `SECRET_KEY` | JWT 签名密钥；`CHANGE_ME` 或 <32 字符会被启动脚本拒绝 |
| `ALLOWED_ORIGINS` | 前端公网地址 JSON 数组，如 `'["https://sakura.example.com"]'` |
| `HTTP_PORT` | 默认 80；用宿主机 Caddy 终止 TLS 时改 `127.0.0.1:8080`（§7） |
| `AI_ENABLED` | 模板默认 `false`；配好 AI 渠道后再改 `true`（§6 之外的 AI 段） |

> 口诀：**两个文件、一个命令都不入库**——`.env.prod` 和任何 `*.pem/*.key` 不许 `git add`；
> 提交前 `git status` 确认没出现它们。

### 4.3 校验编排（不需要先构建）

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod config >/dev/null && echo "compose config OK"
```

### 4.4 构建镜像

首次构建需要拉 `python:3.12-slim` / `node:22-alpine` / `nginx:1.27-alpine`（约 400–700MB 下载）。
国内服务器建议在 `.env.prod` 打开镜像源与 pip/npm 镜像（文件末尾「构建加速」段）。

```bash
# 建议在 screen/tmux 里跑；后端 pip 安装 + 前端 tsc/vite 构建在 2c4g 上约 5–12 分钟
sakura build
```

### 4.5 启动

```bash
sakura up -d
sakura ps
```

首次启动后端会自动：等待 PG → 执行全部 alembic 迁移 → 拉起 uvicorn。
`docker compose ps` 中 `backend` 显示 `healthy` 前有 30–90 秒属正常。

### 4.6 验证

```bash
# 1) 站点存活（nginx 自带，不经过后端）
curl -fsS http://127.0.0.1/healthz && echo

# 2) 后端存活（容器内/经 nginx 均可）
# 后端镜像刻意不装 curl，用 python 标准库探活
sakura exec backend python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).read().decode())"
curl -fsS http://127.0.0.1/api/v1/search/suggest?q=樱花 -H 'Host: sakura.example.com' | head -c 200

# 3) 迁移到了最新版本
sakura exec backend alembic current        # 应显示 (head)
sakura exec backend alembic heads

# 4) 服务状态与资源
sakura ps
docker stats --no-stream

# 5) 看日志（首次部署建议跟一遍启动日志）
sakura logs -f backend
```

浏览器打开 `http://<公网IP或域名>/`，应看到站点；`/docs` 属 FastAPI Swagger 面板，生产环境是否保留由后端决定（当前未关闭，若不想公开可后续在反向代理层屏蔽 `/api/docs`）。

### 4.7 创建第一个管理员

公开注册（`POST /api/v1/auth/register`）出来的账号角色都是 `user`。首个管理员需要提升：

```bash
# 1) 通过站点注册一个账号（用户名如 admin）
# 2) 直接改库（users.role 取值：admin/auditor/tagger/dept_user/user）
sakura exec postgres psql -U sakura -d sakura_gallery \
  -c "UPDATE users SET role='admin' WHERE username='admin' RETURNING id, username, role;"
```

### 4.8 配置域名与 TLS

先用 DNS 把域名 A 记录指向服务器公网 IP，再按 §7 任选一种方案终止 TLS。
**80 端口裸跑只适合验证**；上线前务必配 HTTPS（AIGC 标识、登录 JWT 都需要安全传输）。

---

## 5. 2c4g 内存预算表

> 数值来自 `docs/research/2026-11-23-small-vps-deploy.md` 的实测/估算 + 本编排的 cgroup 上限。

| 组件 | 常驻 | 峰值 | compose `mem_limit` | 说明 |
|------|------|------|---------------------|------|
| OS + Docker daemon + sshd | 300–450 MB | 500 MB | — | 最小化系统，未跑其他服务 |
| PostgreSQL 16（shared_buffers 512MB，max_conn 80） | 750–900 MB | 1.1 GB | **1024m** | shared_buffers 512 + 连接/排序/OS 页缓存；64 张种子数据实测仅 145–150 MB，数据量上来后趋向 600–750 MB |
| backend（uvicorn --workers 2） | **215–260 MB**（实测） | **472 MB**（3 张 24MP 并发上传实测；含信号量限流） | **1024m** | 图片解码是峰值来源；已加 `UPLOAD_PROCESS_CONCURRENCY=1` + `malloc_trim` + `MALLOC_ARENA_MAX=2` 把峰值从 803–903MB/常驻 900MB 压到 472MB/261MB |
| nginx（静态 + 反代） | **11 MB**（实测） | 60 MB | **128m** | 含匿名只读微缓存（占用在 `/var/cache/nginx`，计入该上限） |
| **小计（运行态）** | **1.0–1.3 GB** | **1.6–2.2 GB** | | 4GB 机器余 2GB 左右给页缓存；细节见 §14 |
| swap | — | 按需 | — | **至少 2GB、推荐 4GB**（构建期与峰值兜底） |
| 构建期（`docker build`） | 1.5–2.5 GB 瞬时 | — | — | 后端 pip/前端 vite 编译；建议先 `sakura stop` 再构建，或依赖 swap |

与任务书参数的偏差（有意为之，已在此说明）：

| 项 | 任务书 | 实际 | 原因 |
|----|--------|------|------|
| PG `mem_limit` | 512m | **1024m** | `shared_buffers=512MB` 时 PG 常驻 750–900MB，512m 会被 cgroup OOM kill（页面直接变慢/重启循环） |
| PG `maintenance_work_mem` | 256MB | 128MB | 2c4g 上 VACUUM/建索引峰值太高；128MB 对本站规模足够 |
| PG `max_connections` | 60 | 80 | 后端 pool_size=10 + max_overflow=20 × 2 worker = 最多 60，再加 alembic/psql/监控留 20 余量 |
| backend `mem_limit` | 768m | **1024m** | 3 张 24MP 并发上传实测 RSS 802MB，768m 会被 OOM kill；配合 `UPLOAD_PROCESS_CONCURRENCY=1` 后峰值 472MB |

内存相关运维命令：

```bash
free -h
docker stats --no-stream
sakura exec postgres psql -U sakura -d sakura_gallery -c "SHOW shared_buffers; SHOW max_connections;"
dmesg -T | grep -i -E 'oom|killed process' | tail   # 查 cgroup OOM 记录
```

数据库连接池：后端走 `DB_POOL_SIZE`（默认 10）/ `DB_POOL_MAX_OVERFLOW`（默认 20）/ `DB_POOL_RECYCLE`（默认 1800）配置，
真实连接数 = `workers × (pool_size + max_overflow)` = **2 × (10+20) = 60**，小于本编排的 PG `max_connections=80`。
若出现「too many connections」或 PG 内存偏紧，优先降 `DB_POOL_SIZE=5`（→ 2×15=30 连接），不要动 `workers` 以外的服务数。

---

## 6. 对象存储接入（可选，公网推荐）

三种模式：

| 模式 | 配置 | 图片路径 | 适用 |
|------|------|----------|------|
| **local（默认）** | `STORAGE_BACKEND=local` | 后端 `/api/v1/photos/{id}/image/*` → 容器 `uploads/` 卷 | 试运行/低流量；简单但吃后端 CPU |
| **S3 兼容** | `STORAGE_BACKEND=s3` + `S3_*` | 预签名直连对象存储，不经过 Python | 媒体全量对象存储时 |
| **hybrid（当前生产）** | `STORAGE_BACKEND=hybrid` + `S3_*` | originals 冷存 COS；热媒体源站本地 FileResponse | 节省热媒体对象存储流量，须控制本地磁盘 |
| 自建 MinIO | 额外 compose 服务或外部主机 | 同 S3 | 2c4g 不推荐（内存 + 运维成本） |

### 6.1 Cloudflare R2（推荐：egress 免费）

1. Cloudflare Dashboard → R2 → Create bucket，名字如 `sakura-gallery`（私有，不要开 Public Access）。
2. R2 → Manage API Tokens → Create API Token，权限 **Object Read & Write**，记录 `Access Key ID` / `Secret Access Key`。
3. Bucket → Settings → CORS Policy：

```json
[
  {
    "AllowedOrigins": ["https://sakura.example.com"],
    "AllowedMethods": ["GET", "HEAD", "PUT"],
    "AllowedHeaders": ["*"],
    "ExposeHeaders": ["ETag", "Content-Length", "Content-Type"],
    "MaxAgeSeconds": 3600
  }
]
```

4. `deploy/.env.prod`：

```bash
STORAGE_BACKEND=s3
S3_ENDPOINT=https://<ACCOUNT_ID>.r2.cloudflarestorage.com   # R2 → Bucket → S3 API 里能看到
S3_BUCKET=sakura-gallery
S3_ACCESS_KEY=<R2 Access Key ID>
S3_SECRET_KEY=<R2 Secret Access Key>
S3_REGION=auto
S3_USE_SSL=true
S3_PRESIGN_EXPIRE_SECONDS=600
```

5. 重启后端并验证：`sakura up -d backend && sakura logs -f backend`；上传一张图，浏览器 Network 里图片 URL 应指向 `*.r2.cloudflarestorage.com`（预签名，带过期参数）。

### 6.2 阿里云 OSS

OSS 的 S3 兼容度有限（签名/时间头差异），boto3 直连通常不可用；两种做法：

- **推荐**：用 OSS 的 S3 兼容网关或在 OSS 前挂一层兼容入口（需自测），再按 §6.1 填 `S3_ENDPOINT=https://oss-cn-hangzhou.aliyuncs.com`；
- 或继续用 `local` 模式 + 定时 `rclone` 同步 `uploads` 卷到 OSS（备份/分发用途）。

Bucket 需为**私有**，并配置 CORS（同上）；不要在 Bucket 上开公共读。

### 6.3 自建 MinIO（仅供有 4GB+ 余量/外部存储时参考）

2c4g 上**不要**把 MinIO 加进本 compose（额外 300–500MB 常驻 + 运维）。若已有外部 MinIO：

```bash
STORAGE_BACKEND=s3
S3_ENDPOINT=http://minio.internal:9000
S3_BUCKET=sakura-gallery
S3_ACCESS_KEY=<minio access key>
S3_SECRET_KEY=<minio secret key>
S3_REGION=us-east-1
S3_USE_SSL=false       # 内网 http；公网必须 true
```

### 6.4 预签名与缓存注意

- 预签名 URL 有过期时间（`S3_PRESIGN_EXPIRE_SECONDS`），**不要**把签名后的 URL 缓存超过其有效期；前端应每次请求接口拿新 URL。
- 对象存储侧设置缓存头（`Cache-Control: public, max-age=31536000, immutable`）由后端上传时写入；本地模式的缓存头由后端 FileResponse 设置。
- 切换 `local → s3` 后，历史图片仍在 `uploads` 卷（不会自动搬运）；需要保留历史就写迁移脚本用 boto3 `upload_fileobj` 逐条搬运，搬完再删卷（先备份，见 §8）。

### 6.5 本地用 MinIO 验证 S3 路径（已跑通，改存储相关代码后建议复跑）

S3 模式的坑大多在「对象元数据 / 预签名 / 字节是否经过 Python」这些细节上，光看代码不够。
用一次性 MinIO 容器 + 仓库自带脚本，可以在上机前把整条链路验掉：

```bash
# 1) 起一次性 MinIO（数据卷用完即删，不要写进生产 compose）
docker run -d --name sakura-minio-dev \
  -p 19000:9000 -p 19001:9001 \
  -e MINIO_ROOT_USER=sakura-dev -e MINIO_ROOT_PASSWORD=<随机口令> \
  minio/minio:latest server /data --console-address ":19001"

# 2) 建私有桶
MINIO_ROOT_USER=sakura-dev MINIO_ROOT_PASSWORD=<随机口令> backend/.venv/bin/python -c "
import boto3, os
boto3.client('s3', endpoint_url='http://127.0.0.1:19000',
             aws_access_key_id=os.environ['MINIO_ROOT_USER'],
             aws_secret_access_key=os.environ['MINIO_ROOT_PASSWORD'],
             region_name='us-east-1').create_bucket(Bucket='sakura-media')"

# 3) 用同一套 S3_* 起后端（另开端口，别动正在用的 8001）
cd backend
STORAGE_BACKEND=s3 S3_ENDPOINT=http://127.0.0.1:19000 S3_BUCKET=sakura-media \
S3_ACCESS_KEY=sakura-dev S3_SECRET_KEY=<同口令> S3_REGION=us-east-1 S3_USE_SSL=false \
AI_ENABLED=false MODERATION_ENABLED=false \
.venv/bin/python -m uvicorn app.main:app --port 8002
cd ..

# 4) 全链路自检（上传 → 对象元数据 → 307 预签名 → 直出 → AIGC 下载写 XMP → 清理）
S3_ENDPOINT=http://127.0.0.1:19000 S3_BUCKET=sakura-media \
S3_ACCESS_KEY=sakura-dev S3_SECRET_KEY=<同口令> S3_REGION=us-east-1 \
DB_SYNC_URL="postgresql+psycopg2://sakura:<pg口令>@127.0.0.1:5432/sakura_gallery" \
backend/.venv/bin/python scripts/verify_s3.py --base-url http://127.0.0.1:8002
```

脚本会校验（任一失败退出码 1）：
- `originals/thumbnails/compressed/variants` 对象真的落到桶里，且 `Content-Type` 是 `image/*`
  （boto3 不会按扩展名猜类型，必须显式写；否则浏览器拿到 octet-stream 会变成下载）；
- 对象元数据带 `Cache-Control: public, max-age=31536000, immutable`；
- `/api/v1/photos/{id}/image/*` 返回 **307 + 预签名 URL**（不是 `200` 字节流），重定向头是短缓存；
- 跳转后从对象存储直出 200、Content-Type 正确、字节非空；缺档位走兜底也是 307；
- AIGC 作品的 `/download` 会从 S3 拉原图、写 XMP 隐式标识后返回，`X-AIGC-Implicit-Label: xmp`；
- 结束后清理测试照片与对象（`--keep` 可保留排查）。

> 2026-11-23 在本机 MinIO 上跑通全部检查（44 项 PASS）；R2/OSS 上仍建议上机后按上面命令复跑一次
> （把 `S3_ENDPOINT` 换成真实地址、bucket 用测试桶）。
> 单元测试 `backend/tests/test_storage_s3.py` 覆盖对象元数据与 307 预签名逻辑，不需要 MinIO。

---

## 7. TLS（HTTPS）

容器内 nginx 只监听 80，**TLS 在宿主机层终止**（这是单机最简单也最稳的形态；也方便以后换 CDN）。两种方案二选一。

### 方案 A：宿主机 Caddy（推荐，自动续期）

```bash
sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt-get update && sudo apt-get install -y caddy
```

`/etc/caddy/Caddyfile`：

```
sakura.example.com {
    encode gzip zstd
    reverse_proxy 127.0.0.1:8080
}
```

```bash
# compose 只把 nginx 绑到回环，避免绕过 TLS 直连 80
# deploy/.env.prod: HTTP_PORT=127.0.0.1:8080
sakura up -d
sudo systemctl reload caddy
sudo ufw allow 80,443/tcp
```

然后打开 `deploy/nginx.prod.conf` 里这一段（让限流与日志拿到真实客户端 IP）：

```nginx
set_real_ip_from 172.16.0.0/12;
real_ip_header X-Forwarded-For;
```

> Caddy 会带 `X-Forwarded-Proto: https`，本配置的 `map $forwarded_proto` 会透传给后端，
> 因此 FastAPI 生成的跳转与 OpenAPI 链接是 https，不会出现混合内容。

### 方案 B：宿主机 certbot + nginx（两层 nginx）

把上面 Caddy 换成宿主 nginx，`/etc/nginx/sites-available/sakura.conf`：

```nginx
server {
    listen 80;
    server_name sakura.example.com;
    location /.well-known/acme-challenge/ { root /var/www/certbot; }
    location / { return 301 https://$host$request_uri; }
}
server {
    listen 443 ssl http2;
    server_name sakura.example.com;
    ssl_certificate     /etc/letsencrypt/live/sakura.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/sakura.example.com/privkey.pem;
    client_max_body_size 25m;
    location / { proxy_pass http://127.0.0.1:8080; proxy_set_header Host $host;
                 proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
                 proxy_set_header X-Forwarded-Proto https; }
}
```

```bash
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d sakura.example.com      # 自动续期由 certbot.timer 负责
```

同样把 `HTTP_PORT=127.0.0.1:8080` 并打开 `set_real_ip_from` 两行。
HSTS 头已在 `nginx.prod.conf` 里注释好，确认 HTTPS 稳定一周后再打开。

---

## 8. 备份与恢复

**备份同一块盘不算备份**：每日本地 PG dump + 每日 COS 异地副本。备份文件含用户数据，脚本已 `umask 077`（600/700）。

### 8.1 手动 / 定时备份（hybrid 已于 2026-12-10 复验）

```bash
# 生产（服务器 ~/sakura-gallery；脚本会自动叠加 deploy/docker-compose.server.yml）
cd ~/sakura-gallery && BACKUP_DIR=$HOME/sakura-backups bash deploy/backup.sh
```

产出 `pg-YYYYmmdd-HHMMSS.dump`（`pg_dump -Fc`，可精确到表/行恢复）。

| STORAGE_BACKEND | uploads 本地打包 | PG 异地备份 |
|---|---|---|
| `local` | 默认打包 | 默认不启用，可用 `BACKUP_REMOTE=1` 显式启用 |
| `s3` | 默认跳过 | 有 `S3_ACCESS_KEY` 时自动上传 COS |
| `hybrid` | **默认跳过**；热媒体可由 COS originals 再生 | 有 `S3_ACCESS_KEY` 时自动上传 COS |

本地 PG dump 默认保留 7 天，COS `backups/` 默认保留 30 天；可用
`BACKUP_KEEP_DAYS` / `BACKUP_REMOTE_KEEP_DAYS` 调整。`BACKUP_UPLOADS=1|0` 和
`BACKUP_REMOTE=1|0` 可显式覆盖自动判断。

定时（`crontab -e`，每日 03:17，避开整点）：

```cron
17 3 * * * cd $HOME/sakura-gallery && BACKUP_DIR=$HOME/sakura-backups bash deploy/backup.sh >> $HOME/sakura-backup.log 2>&1
```

**修改 `deploy/backup.sh` 后必须同步服务器侧文件并核对哈希**，镜像构建不会更新宿主机脚本。
2026-12-10 已修复 hybrid 未启用异地备份且旧服务器脚本重复打包热媒体的问题；手动备份的
COS GET 字节数与 SHA-256 和本地 dump 一致，清理两份旧 uploads 包后源站可用空间约 10G。

### 8.2 恢复 PostgreSQL（演练步骤，2026-11-24 已在生产验证）

先恢复到**临时库**验证可恢复性（不影响线上）：

```bash
DUMP=$(ls -t ~/sakura-backups/pg-*.dump | head -1)
docker exec -i sakura-prod-pg psql -U sakura -d postgres -c "DROP DATABASE IF EXISTS sakura_restore_test;"
docker exec -i sakura-prod-pg psql -U sakura -d postgres -c "CREATE DATABASE sakura_restore_test OWNER sakura;"
docker exec -i sakura-prod-pg pg_restore -U sakura -d sakura_restore_test --no-owner --no-privileges < "$DUMP"
docker exec -i sakura-prod-pg psql -U sakura -d sakura_restore_test -tAc "select count(*) from photos; select count(*) from users; select count(*) from collections;"
docker exec -i sakura-prod-pg psql -U sakura -d postgres -c "DROP DATABASE sakura_restore_test;"
```

实测（2026-11-24）：dump 180K → 恢复后 `photos=64 / users=4 / collections=12 / moderation_reviews=11`，与线上一致。

真正回滚线上时：先停 backend/nginx，恢复进 `sakura_gallery`（加 `--clean --if-exists`），再启动并 `alembic current` 校验。

> 注意：`docker exec` 用 `-i`（不要 `-T`，`-T` 只有 `docker compose exec` 支持）。

### 8.3 媒体（COS）恢复

S3/COS 与 hybrid 模式都不每日打包 uploads：COS 保留 originals，hybrid 热媒体可用回填脚本再生。
请在 COS 控制台开启**版本控制**（误删可恢复）并配置**生命周期 / 跨地域复制**；
迁移或回滚时以对象存储 key 与 DB 路径一致为前提（`originals/…`、`thumbnails/…`、`compressed/…`、`variants/…`、`redacted/…`）。
COS 热前缀旧对象目前保留作回滚源，删除需另行批准。

> 恢复演练：每季度实际恢复一次；只看「备份成功」不等于「备份可用」。

---

## 9. 升级与回滚

### 9.1 升级

```bash
cd /opt/sakura-gallery
sudo bash deploy/backup.sh          # ① 升级前必须备份
git fetch --tags && git checkout <新版本 tag>   # 或 git pull
sakura config >/dev/null            # ② 新代码改了 compose 时先校验
sakura build                        # ③ 构建新镜像（建议先 sakura stop，省内存）
sakura up -d                        # ④ 重建有变化容器；backend 启动会自动跑迁移
sakura ps && sakura logs --tail=50 backend
```

- 迁移**只向前**：`alembic downgrade` 不保证可用，回滚代码前先确认迁移是否可逆。
- 重建期间有约 10–30 秒 502 窗口（backend 重启 + 迁移）；重要时段内先在低峰操作。
- `docker image prune -f` 可清旧镜像；**不要** `docker system prune --volumes`（会删数据卷）。

### 9.2 回滚

```bash
git checkout <上一个版本 tag>
sakura build && sakura up -d
# 如果新版本已执行不可逆迁移：停止写入 → 按 §8.2 恢复升级前的 pg dump → 再回滚代码
```

---

## 10. 故障排查

### 10.1 页面 502 Bad Gateway

```bash
sakura ps                                  # backend 是否 healthy / 在重启循环
sakura logs --tail=100 backend             # 常见：迁移失败、SECRET_KEY 占位、DATABASE_URL 错
sakura exec backend python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).read().decode())"
sakura exec nginx wget -qO- http://backend:8000/health   # 容器网络是否通
```

- 本配置用 `resolver 127.0.0.11` + 变量 `proxy_pass`，backend 重建后 nginx **无需**重启即可重新解析；
  若你手动改回了 `upstream` 写法，后端换 IP 后需 `sakura restart nginx`。
- 后端启动失败最常见原因：`.env.prod` 里 `SECRET_KEY`/`DATABASE_URL` 仍是模板值。
  启动脚本会直接打印明确错误（`[entrypoint] 错误：...`），按提示修即可。

### 10.2 迁移失败

```bash
sakura logs --tail=200 backend | grep -A5 -i alembic
sakura exec backend alembic current
sakura exec backend alembic heads
```

常见原因：数据库里已有旧 schema 但 `alembic_version` 表对不上（从旧库导入的情况）、
`DATABASE_URL` 指向了错的库、PG 内存不足被 OOM。修复前先备份；不确定时用 `alembic stamp <rev>` 对齐版本号而不是硬跑迁移。

### 10.3 上传返回 413 Request Entity Too Large

- 上传上限三处必须一致：后端 `MAX_UPLOAD_SIZE=20971520`（20MB）、nginx `client_max_body_size 25m`、前端上传前校验。
- 调大：改 `.env.prod` 的 `MAX_UPLOAD_SIZE` 与 `deploy/nginx.prod.conf` 的 `client_max_body_size` → `sakura up -d --build backend nginx`。
- 注意 2c4g 上把上限调到 50MB+ 会显著提高 Pillow 解码的内存峰值，谨慎。

### 10.4 429 Too Many Requests（限流）

`nginx.prod.conf` 里按 IP 限流：API 30r/s（burst 60）、登录 20r/m（burst 10）、上传 2r/s（burst 5）。
校园/宿舍 NAT 出口共享同一公网 IP 时可能误伤：

```bash
sakura logs nginx --tail=200 | grep ' 429 '
# 调整：把对应 limit_req_zone 的 rate/burst 放宽，然后
sakura up -d --build nginx
```

### 10.5 容器 OOM / 变慢

```bash
dmesg -T | grep -i -E 'oom|killed process' | tail
docker stats --no-stream
free -h
```

- PG 被 OOM：确认 `PG_MEM_LIMIT` 没被调回 512m（见 §5 偏差说明）；
- backend 被 OOM：把 `UVICORN_WORKERS` 降为 1、或把 `BACKEND_MEM_LIMIT` 提到 1024m 并相应加 swap；
- 构建期 OOM：先 `sakura stop` 释放内存再构建，或在 CI/本地构建后 `docker save|load` 传镜像。

### 10.6 图片 404 / 裂图

```bash
sakura exec backend sh -c 'ls -la /app/uploads | head'
sakura exec backend sh -c 'du -sh /app/uploads'
# 是否切换过 STORAGE_BACKEND 但历史文件没搬（§6.4）
curl -I http://127.0.0.1/api/v1/photos/1/image/thumbnail
```

- `local` 模式下图片走 `/api/v1/photos/{id}/image/*`（后端 FileResponse），若 nginx 返回 404 且后端正常，
  检查是否被 nginx 静态规则截走（本配置用 `^~ /api/` 前缀保证不截）。
- `s3` 模式下检查 `S3_*` 是否与 bucket 匹配、预签名是否过期（系统时间偏差 > 15 分钟也会签名失败）。

### 10.7 前端白屏 / 发版后用户仍看旧版

- `index.html` 已设 `no-cache`，`/assets/*` 是 hash 文件名 + 1 年 immutable；发版后强刷一次即可。
- 若 `/assets/*.js` 404：说明新 index.html 配了不存在的 asset（构建未成功或 CDN 缓存了旧 index.html）。
- `frontend/public/` 下的 `/brand`、`/fonts` 等**文件名不含 hash**，改版时请改名或加 `?v=`，否则 1 年缓存不更新。

### 10.8 `docker compose config` 报错

- `env_file ... required` / `path` 语法不支持 → Compose 版本 < 2.24，升级 Docker Compose 插件；
- `POSTGRES_PASSWORD is required` → 忘了 `--env-file deploy/.env.prod`（或 `.env.prod` 未创建）；
- 找不到 `deploy/.env.prod` 时 `config` 仍应通过（模板设计为可选），但 `up` 会因口令缺失失败——这是预期保护。

---

## 11. 已知限制与未验证项

1. **TLS 不在 compose 内**：容器 nginx 只监听 80，证书/续期由宿主机 Caddy 或 certbot 负责（§7）。
2. **单机无 HA**：PG 单点、部署机单点；磁盘损坏即全站不可用。务必执行 §8 备份 + 异地副本。
3. **前置代理时限流按代理 IP 计**：Caddy/certbot 方案下需打开 `set_real_ip_from` 两行（§7），否则所有请求看起来都来自本机。
4. **无 CDN**：静态资源由本机 nginx 直出；流量起来后可在前面加 CDN（`/assets` 已带长缓存头，接入成本低）。
5. **`frontend/public/` 非 hash 资源长缓存**：改版改文件需改名（§10.7）。
6. **默认 `STORAGE_BACKEND=local`**：图片流量经过 Python worker，2 vCPU 下高并发图片浏览会吃 CPU；公网建议切 R2/OSS（§6）。
7. **`AI_ENABLED=false` 默认**：模板不含真实 key，未配渠道前审核走规则+人工、检索走 fast；配好后改 `true` 并观察 `ai_usage_events` 成本。
8. **限流参数为经验值**：`api_general 30r/s` 等按「校园 NAT 共享出口」保守估计；实际按 §10.4 调整。
9. **构建期内存峰值**高于运行期：2c4g 必须带 swap（§3.1），否则首次构建可能被 OOM。
10. **自动化边界**：已有每 5 分钟巡检与异常/恢复邮件；ACR 部署 workflow 仅支持手动 `workflow_dispatch`，push 不会自动发生产。
11. **审核队列不引入额外常驻服务**：`MODERATION_QUEUE_MODE=durable` 时任务先落 `moderation_reviews`，
    API 进程内嵌 worker 每 5s 轮询（`MODERATION_WORKER_POLL_SECONDS`），PG 的 `FOR UPDATE SKIP LOCKED`
    保证 2 个 uvicorn worker 不会重复领取、滚动重启也不丢任务；`running` 超过 900s 自动回收重跑。
    因此**不需要** Redis/Celery 或独立 worker 容器，内存预算不变。积压排查可直接
    `curl -X POST /api/v1/admin/moderation/drain -H "Authorization: Bearer <auditor token>"` 手动消费。

---

## 12. 常用运维命令速查

```bash
alias sakura='docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod'

sakura ps                       # 状态与健康
sakura logs -f --tail=100 backend
sakura restart backend          # 重启后端（会重新跑迁移，幂等）
sakura exec backend sh          # 进后端容器（非 root uid 10001）
sakura exec postgres psql -U sakura -d sakura_gallery
sakura config                   # 渲染后的最终配置（含 env_file 注入值）
docker stats --no-stream        # 实时内存/CPU
du -sh /var/lib/docker/volumes/sakura-gallery-*   # 卷占用
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod down   # 停栈（保留卷）
```

---

## 13. 验证记录（在开发机 Docker 29.10 / Compose v5.7.1 上实测）

| 验收项 | 命令 | 结果 |
|--------|------|------|
| 编排语法与插值 | `docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod.example config` | ✅ 通过（exit 0，无 warning） |
| `.env.prod` 注入解析（含 `ALLOWED_ORIGINS` JSON） | 以上命令 + 临时 `.env.prod` | ✅ 注释/引号按预期解析，`ALLOWED_ORIGINS` 为合法 JSON 数组 |
| nginx 配置语法 | `docker run --rm -v "$PWD/deploy/nginx.prod.conf:/etc/nginx/conf.d/default.conf:ro" nginx:1.27-alpine nginx -t` | ✅ `test is successful` |
| 后端镜像构建 | `docker build -f deploy/Dockerfile.backend -t sakura-backend:test backend/`（本机加 `--build-arg PIP_INDEX_URL=<镜像源>`） | ✅ 成功后端镜像 440MB（python:3.12-slim 基础；当前代码重建后） |
| 前端镜像构建 | `docker build -f deploy/Dockerfile.frontend -t sakura-frontend:test .`（本机加 `--build-arg NPM_REGISTRY=https://registry.npmmirror.com`） | ✅ 成功前端镜像 84.4MB（含 dist + nginx 配置） |
| 镜像内 alembic 配置 | `docker run --rm --entrypoint alembic sakura-backend:test heads` | ✅ `b1c2d3e4f5a6 (head)`（AIGC 标识迁移后） |
| entrypoint 语法 | `bash -n deploy/entrypoint.sh` | ✅ 通过 |
| Dockerfile heredoc 与 `deploy/entrypoint.sh` 一致性 | 脚本比对两段内容 | ✅ 逐字节一致 |
| **端到端联通**（临时 PG16 + backend + nginx，一次性随机密钥，全部容器测试后删除） | 起 `postgres:16-alpine` → backend 容器（entrypoint 等 PG → `alembic upgrade head`）→ 前端 nginx 容器 `:18080` | ✅ 迁移链 `f1a2b3c4d5e6 → f0a1b2c3d4e5` 全部执行、日志「数据库迁移完成（head）」；`workers=2` 启动；backend 容器内 `/health` → `{"status":"healthy"}`（约 8s 就绪）；非 root `uid=10001(sakura)`；`/app/uploads` 可写 |
| 经 nginx 的 E2E | `curl http://127.0.0.1:18080/...` | ✅ `/healthz`→`ok`；`/`→200 `text/html` + `Cache-Control: no-cache` + 安全头；SPA 深路由 `/some/deep/route`→200 index.html；`/api/v1/search/suggest?q=樱花`→200 JSON（变量 `proxy_pass` + resolver 生效）；`/api/v1/auth/login` GET→405（反代到后端）；`/brand/logo.png`→`Cache-Control: public, max-age=31536000, immutable` |
| 经 nginx 的 E2E（完整链路） | `.tmp/verify_compose.py` 打 `http://127.0.0.1:18080` | ✅ `/healthz`→200；`/`→200 `no-cache`；`/explore` SPA fallback→200；`/api/v1/photos/public`→200；`/api/v1/search/suggest`→200；`POST /api/v1/auth/register`→201、`POST /api/v1/auth/login`（**用户名登录**）→200；`POST /api/v1/photos/upload`（1200×800）→201 + `variants=['1080','320','640']`；`GET /image/variant/640?format=webp`→200 `image/webp` + `Cache-Control: public, max-age=31536000, immutable`；`GET /api/v1/search?q=…&mode=fast`→200；匿名 `GET /api/v1/admin/moderation/queue`→401 |
| 容器内存实测（空库、无流量） | `docker stats --no-stream` | ✅ nginx 10.3MB/64MB、backend 247.4MB/768MB、postgres 58.6MB/1GB；镜像前端 84.4MB、后端 440MB；容器内 `alembic current` = `b1c2d3e4f5a6 (head)`，public schema 24 张表 |

> 本轮已在开发机用**完整三服务 compose 栈**（随机一次性密钥，验证后 `down -v` 删除）跑通
> 「注册/用户名登录 → 上传 → 生成变体 → 经 nginx 取图（不可变缓存头）」全链路，并记录了空载内存占用。
> 容量与内存峰值已在 **cgroup 限制为 2 vCPU 的模拟环境**下压测过（见 §14：混合读 49 req/s 无缓存、
> 301 req/s 开微缓存；3 张 24MP 并发上传峰值 472MB、静置回落到 261MB）。
> 对象存储路径（S3 兼容：对象落盘、Content-Type/Cache-Control 元数据、307 预签名跳转、AIGC 下载写 XMP）
> 已在本机 MinIO 上按 §6.5 全链路验证通过；R2/OSS 需上机后用同样脚本复跑。
> 仍未验证（需真实域名/公网/真机）：TLS 证书签发与自动续期、HTTPS 跳转、
> 备份恢复演练、真机 `docker stats` 内存曲线与公网带宽影响。首次上线请按 §4.6 逐项复验。

### 13.1 构建注意事项（本机实测踩到的问题，上机前先看）

1. **pip / npm 源**：若服务器到 `files.pythonhosted.org` / `registry.npmjs.org` 很慢（本机 wheel 下载实测 ~20KB/s，
   build 会卡十几分钟），用镜像源构建即可；`deploy/docker-compose.prod.yml` 的 build args 会读取 shell 里的
   `PIP_INDEX_URL` / `NPM_REGISTRY`，所以直接：
   ```bash
   PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
   NPM_REGISTRY=https://registry.npmmirror.com \
   docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod build
   ```
   这两个变量无需写进 `.env.prod`。
2. **后端镜像不装 apt 包**：`python:3.12-slim` 已自带 `ca-certificates`（出站 HTTPS 必需）与 `tzdata`，
   容器内探活/等库都用 python 标准库（urllib / psycopg2），不依赖 curl。少一层 apt 让受限网络下的构建稳定很多。
3. **依赖版本已收敛（历史坑，留档）**：早期 `requirements-base.txt` 只写 `sqlalchemy>=2.0.0`（无上界、无 `[asyncio]`），
   实际会装到 SQLAlchemy 2.1，容器内出现两个只在镜像里暴露的问题：
   ① 缺 `greenlet` → 导入 `sqlalchemy.ext.asyncio` 直接 `ImportError`；
   ② 2.1 起 `postgresql://` 默认用 psycopg(v3)，而 `alembic/env.py` 会把 asyncpg URL 转成同步 `postgresql://`，
      依赖里只有 `psycopg2-binary` → 迁移报 `ModuleNotFoundError: No module named 'psycopg'`。
   **现已修复**：`requirements-base.txt` 钉 `sqlalchemy[asyncio]>=2.0,<2.1`（2.0.x + greenlet），
   `backend/alembic/env.py` 把同步 URL 显式转成 `postgresql+psycopg2://`；
   `deploy/Dockerfile.backend` 里的临时兜底 pip 行已删除（镜像需重新构建一次）。
4. **前端 Dockerfile 的 `ARG` 位置**：`NODE_IMAGE` / `NGINX_IMAGE` 必须声明在**第一个 `FROM` 之前**，
   否则报 `base name (${NGINX_IMAGE}) should not be blank`。当前文件已按此写法。
5. 以上构建/联调用的都是一次性容器与随机测试密钥，未写入仓库；测试容器与网络均已在结束后删除。

---

## 14. 本地受限环境压测（模拟 2C4G）

目标机没到手之前，先用 cgroup 把本地栈压到「2 vCPU / 约 3.5GB」，测出换机后的容量
与内存曲线，避免上线才发现瓶颈。工具都入库了，随时可复跑：

```bash
# 1) 起受限栈（postgres+backend+nginx，内存上限来自 .env.prod）
docker compose -f deploy/docker-compose.prod.yml \
  -f deploy/docker-compose.2c4g-sim.yml --env-file deploy/.env.prod up -d --build

# 2) 压测（只用 httpx，无需安装 hey/wrk）
backend/.venv/bin/python scripts/loadtest.py --base-url http://127.0.0.1:18080 \
  --scenario read -c 16 -d 20
```

> 压测期间要给 nginx 去掉按 IP 限流（`limit_req`/`limit_conn`），否则单机压测会先撞
> 429，测到的是限流而不是容量。生产配置里的限流保留不动，按真实客户端 IP 生效。

### 14.1 结果（开发机 12 核宿主 + cgroup 限制，数据为 64 张种子图）

CPU 份额按 `SIM_BACKEND_CPUS` / `SIM_NGINX_CPUS` / `SIM_PG_CPUS` 分配（默认 1.5 / 0.1 / 0.4）。

| 场景 | 配置 | 吞吐 | p50 | p95 | 说明 |
|---|---|---|---|---|---|
| 列表 `/photos/public` | 后端主导（1.5 核） | **57 req/s** | 263ms | 494ms | backend CPU 顶满；PG 同时到 0.4 核 |
| 缩略图 | 后端主导 | 264 req/s | 56ms | 128ms | 实测受 nginx 0.1 核份额限制，真机会更高 |
| 检索 `mode=fast` | 后端主导 | 13–22 req/s | 320–600ms | 1.1s | 最贵的读接口（两次 SQL + Python 打分/序列化） |
| 混合读（列表+检索+缩略图） | 后端主导 | 49 req/s | 296ms | 702ms | 无缓存基线 |
| 混合读（同上） | **nginx 微缓存 0.4 核** | **301 req/s** | 61ms | 302ms | 开了 §14.2 的微缓存，6 倍提升 |

内存（`docker stats`，backend 单 worker 进程组）：

| 状态 | RSS |
|---|---|
| backend 空闲（刚启动） | 215 MB |
| 3 张 24MP（3915×5884）并发上传峰值 | **472 MB**（修复前 803–903 MB） |
| 上传结束后静置 | 261 MB（修复前长期停在 ~900 MB） |
| postgres（64 张数据） | 145–150 MB（shared_buffers 冷；真实数据会涨到 ~600–750 MB） |
| nginx | 11 MB |

### 14.2 本轮据此落地的优化

1. **nginx 匿名只读微缓存**（`deploy/nginx.prod.conf`）：
   `/api/v1/photos/public` 缓存 30s、`/api/v1/search` 缓存 10s、`/api/v1/collections` 缓存 30s，
   `X-Cache-Status` 可观测；
   带 Authorization 的私有接口不进缓存。代价是审核通过/下架最多延迟一个 TTL，可接受。
2. **上传处理并发信号量**（`UPLOAD_PROCESS_CONCURRENCY`，默认 1/worker）：
   24MP 单张处理峰值约 +190MB，768m 内存上限下 3 张并发会被 OOM kill；
   信号量把并发压到 2 张（2 worker），其余在事件循环排队，代价是上传耗时略增。
3. **`malloc_trim` + `MALLOC_ARENA_MAX=2`**：Pillow 大图解码后 glibc 不还内存，
   RSS 会长期停在数百 MB；每次处理完主动 trim 后回落到 ~261MB。
4. **`BACKEND_MEM_LIMIT` 默认 768m → 1024m**：给 2 张并发大图留出峰值余量。

### 14.3 结论与上线建议

- 2C4G 对校园规模（日活数百、并发读 < 50）**够用**，瓶颈是 CPU 而不是内存；
  稳态内存约 1.0–1.3GB（含 OS），距 4G 有明显余量。
- 读多写少是这类站点的常态，**微缓存是 2c4g 上性价比最高的一刀**（6 倍读容量）。
- 上传是唯一会顶到内存上限的路径：保持 `UPLOAD_PROCESS_CONCURRENCY=1`，
  `client_max_body_size` 与 `MAX_UPLOAD_SIZE` 保持一致（25m/20MB），别放大图并发。
- 真机到手后用同样脚本复测一次：`--scenario read` 看 RPS、`docker stats` 看峰值；
  若 p95 变差，先看 PG 的 `shared_buffers` 是否被 cgroup 限制住、再看 nginx 的 gzip CPU。
- 已知未覆盖：HTTPS/TLS、对象存储预签名、AVIF/WebP 全量编码的 CPU（本轮采样已含 5 档变体）、
  并发审核（AI 调用是外部延迟，不占本机 CPU）。

## 15. 在已有服务的云主机上部署（2026-11 历史实测；当前入口以 §18 为准）

目标场景：一台 **2 vCPU / 3.5 GiB 内存 / 60 GB 盘**的腾讯云轻量主机，已经跑着别的业务
（宿主 nginx 占用 80/443、另有若干容器），部署账号只有普通用户 + docker 权限，**不能改宿主 nginx 配置**。

做法：不碰宿主 nginx 与其它容器，用覆盖文件把本项目收进一个独立 compose project，
只绑定 `127.0.0.1:18080`，公网入口后续交给 Cloudflare Tunnel（见 §7）。

```bash
# 服务器上（仓库目录，deploy/.env.prod 已按 .env.prod.example 填好、chmod 600）
docker compose -f deploy/docker-compose.prod.yml \
  -f deploy/docker-compose.server.yml --env-file deploy/.env.prod up -d
```

`deploy/docker-compose.server.yml` 的差异（都可用环境变量覆盖）：

| 项 | 主文件默认 | 服务器覆盖 | 原因 |
|---|---|---|---|
| nginx 端口 | `0.0.0.0:80` | `127.0.0.1:18080:80` | 避让宿主 nginx；公网走 tunnel |
| uvicorn worker | 2 | 1 | 内存优先；审核队列靠 PG `SKIP LOCKED` 保证安全 |
| PG shared_buffers | 512MB | 128MB | 3.5G 主机，给系统与其它容器留空间 |
| PG / backend / nginx 内存上限 | 1024m / 1024m / 64m | 384m / 512m / 64m | 与既有服务共存 |
| 图片解码并发 | 1 | 1 | 20MP+ 上传单张峰值 RSS 约 +190MB |

发布顺序（在开发机执行）：

```bash
# 1) 代码同步（凭据/数据/构建产物不传）
rsync -az --exclude '.git' --exclude '.tmp' --exclude '.venv' --exclude 'node_modules' \
  --exclude 'frontend/dist' --exclude 'backend/uploads' ./ USER@HOST:~/sakura-gallery/

# 2) 镜像本地构建后传（服务器 2 核构建慢且占内存）
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod.example build
docker save sakura-gallery-backend:latest  | gzip -1 > backend.tar.gz
docker save sakura-gallery-frontend:latest | gzip -1 > frontend.tar.gz
scp backend.tar.gz frontend.tar.gz USER@HOST:~/sakura-gallery/.tmp/
ssh USER@HOST 'cd ~/sakura-gallery/.tmp && docker load -i backend.tar.gz && docker load -i frontend.tar.gz'

# 3) 起 PG → 恢复数据 → 起 backend/nginx
ssh USER@HOST 'cd ~/sakura-gallery && docker compose -f ... up -d postgres'
pg_dump ... | ssh USER@HOST 'docker exec -i PROJECT-pg pg_restore -U USER -d DB --clean --if-exists'
ssh USER@HOST 'cd ~/sakura-gallery && docker compose -f ... up -d backend nginx'

# 4) 媒体文件拷进 uploads 卷（本机 local 存储模式）
ssh USER@HOST 'docker cp ~/sakura-gallery/.tmp/import/uploads/. PROJECT-backend:/app/uploads/'

# 5) 自检
scp scripts/verify_prod.py USER@HOST:/tmp/ && ssh USER@HOST 'python3 /tmp/verify_prod.py http://127.0.0.1:18080'
```

踩坑记录：

- **`ALLOWED_ORIGINS` 必须是 JSON 数组字符串**（pydantic-settings 对 list 字段按 JSON 解析）：
  `ALLOWED_ORIGINS=["https://buct-sakura.cn","https://www.buct-sakura.cn"]`。写成逗号分隔会在
  容器启动时 `SettingsError: error parsing value for field "ALLOWED_ORIGINS"`，表现为 alembic 迁移失败循环。
- **改 `.env.prod` 后要 `up -d --force-recreate <service>`**，`docker compose restart` 不会重新读取 env_file。
- 恢复数据后先 `select version_num from alembic_version` 确认与代码 head 一致，再起 backend（entrypoint 会跑 `alembic upgrade head`）。
- 服务器 `docker save` 出来的镜像体积可能小于本地（层共享/去重），以 `docker images` 为准即可。

空载实测（本机 compose project，2026-11-24）：

| 服务 | 内存占用 / 上限 |
|---|---|
| backend | 110 MiB / 512 MiB |
| postgres | 30 MiB / 384 MiB |
| nginx | 7 MiB / 64 MiB |
| uploads 卷 | 893 MB |

自检结果（`scripts/verify_prod.py`）：首页/SPA 路由 200、`/healthz` 200、
作品列表 61 条、缩略图与响应式变体 200 且带 `public, max-age=31536000, immutable`、
检索 200、公开专题 12 个、匿名访问审核队列/收藏 401、审核员登录后队列 200。

### 15.1 切换腾讯 COS 作为媒体存储（已实测）

服务器 `.env.prod` 加：

```dotenv
STORAGE_BACKEND=s3
S3_ENDPOINT=https://cos.ap-beijing.myqcloud.com
S3_BUCKET=smartphoto-1328781951
S3_ACCESS_KEY=...          # 建议用只给该桶读写的子账号
S3_SECRET_KEY=...
S3_REGION=ap-beijing
S3_USE_SSL=true
S3_ADDRESSING_STYLE=virtual   # 关键：COS/OSS 的预签名 URL 必须 virtual-style
S3_PRESIGN_EXPIRE_SECONDS=600
```

然后 `up -d --force-recreate backend`。踩到的坑：

- **`S3_ADDRESSING_STYLE` 默认 `auto` 会走 path-style**（`https://cos.../bucket/key`），
  COS 对 `ListObjectsV2` 直接报 `PathStyleDomainForbidden`，预签名 GET 也会 403。
  云端对象存储要显式 `virtual`（`https://bucket.cos.../key`）；本机 MinIO 仍用默认 `auto`。
  这个参数已进 `backend/app/core/config.py` 的 `S3_ADDRESSING_STYLE`。
- **CORS 配置**：`PutBucketCors` 必须带 `Content-MD5` 头（boto3 可用
  `before-sign.s3.PutBucketCors` 事件注入），且 `AllowedMethods` 只能写 `GET/HEAD`，
  带 `OPTIONS` 会 `Invalid Param`。允许来源除本地开发地址外要包含线上域名。
- **迁移上传**：COS 的 `UploadPart` 不吃 chunked 编码（报 `MissingContentLength`），
  把 boto3 `TransferConfig(multipart_threshold=8GB)` 调到极大、全部走单次 PUT 即可。
  小工具见 `.tmp/deploy/cos_migrate.py`（不入库，按相对路径做 key、写
  `Content-Type` + `Cache-Control: public, max-age=31536000, immutable`、已存在同大小则跳过）。
- **COST 桶可能是共享的**：本次桶里已有别的项目 2504 个对象（`generated/`、`uploads/` 前缀），
  迁移脚本只写 `originals/ thumbnails/ compressed/ variants/` 四个前缀，不要清桶。
- 切完自检：`/image/thumbnail` 与 `/image/variant/640?format=webp` 应返回 **307** 且 Location 的 host
  是 `bucket.cos...`（virtual-style），跟随后 200 且 `Content-Type` 正确；
  AIGC 作品 `/download` 仍返回 `X-AIGC-Implicit-Label: xmp` 且字节里能搜到 `sakura:IsAIGC`。

### 15.2 端到端写入验证（2026-11-24 实测）

在服务器上以管理员身份真实上传一张 1200×800 JPEG（开启 AI 审核）：

- 上传 201；COS 里出现 9 个对象（originals / thumbnails / compressed / variants × 320..2400）
- 媒体端点 307 → `smartphoto-1328781951.cos.ap-beijing.myqcloud.com` → 200，`image/webp` / `image/jpeg`
- durable queue 内嵌 worker 约 4s 完成审核：`status=completed / tier=L1 / cost=$0.00064`
- 同一次快筛的 auto_tagging 已落库：`caption/tags/facets` 与 `rules.auto_tagging.applied=true`
- 验证后已删除该测试作品（DB 行 + COS 9 个对象），库里恢复 64 张

结论：**上传 → 变体生成 → COS 落盘 → 审核/打标 → 预签名出图**全链路在云主机上跑通。

补充（2026-11-24）：存量 64 张作品的 AI 标签已在本机回填（58 张成功 / 3 张空结果 / $0.0363），并以「tags / photo_tags / photo_classifications / photos.exif_data」四组数据同步到生产库；线上检索 `q=樱花` 已能通过标签命中 5 条。

### 15.3 Cloudflare Tunnel 接入（历史：2026-11-26 上线；**2026-12-08 起被 §18 分层架构取代**，tunnel 仅留观察期回滚）

tunnel token 写进服务器 `.env.prod` 的 `TUNNEL_TOKEN=`，再：

```bash
docker compose -f deploy/docker-compose.prod.yml -f deploy/docker-compose.server.yml \
  --env-file deploy/.env.prod --profile tunnel up -d cloudflared
docker logs --tail 20 sakura-prod-tunnel   # 看到 Registered tunnel connection 即连上
```

该 token 是**远端管理**的 tunnel：ingress 规则不在本地配置文件里，而要在
Cloudflare Zero Trust 面板（Networks → Tunnels → 该 tunnel → Public Hostname）添加：

| Public hostname | Service |
|---|---|
| `buct-sakura.cn` | `http://nginx:80` |
| `www.buct-sakura.cn` | `http://nginx:80` |

**2026-11-24 现状**：tunnel 容器 `sakura-prod-tunnel` 已注册 4 条连接（QUIC，lax01/lax05），
两条 CNAME（`buct-sakura.cn`、`www.buct-sakura.cn` → `a835caea-….cfargotunnel.com`，proxied）
也已用 API 建好；**只差 ingress 规则**，因此访问仍返回 503
（cloudflared 日志：`No ingress rules were defined … will return 503`）。
给到的 API token 只有 zone DNS 权限（`/accounts` 为空、`PUT .../cfd_tunnel/{id}/configurations`
返回 `1001 Not authorized`），所以需要在面板补 Public Hostname，或把 token 权限改为
`Account → Cloudflare Tunnel → Edit` 后重跑上面的脚本。

面板添加时会自动建 CNAME 到 `<tunnel_id>.cfargotunnel.com`。若拿到带
`Zone:DNS:Edit` + `Account:Cloudflare Tunnel:Edit` 权限的 API token，可一条命令代劳：

```bash
CF_API_TOKEN=xxx python3 scripts/setup_cloudflare_tunnel.py \
  --tunnel-token-file .tmp/deploy/tunnel.env \
  --zone buct-sakura.cn \
  --hostname buct-sakura.cn --hostname www.buct-sakura.cn \
  --service http://nginx:80
```

临时验证公网链路可起一次性 quick tunnel（不依赖账号/域名，URL 随机）：

```bash
docker run -d --rm --name sakura-quick --network sakura-prod-net \
  cloudflare/cloudflared:latest tunnel --no-autoupdate --url http://nginx:80
docker logs sakura-quick 2>&1 | grep -o 'https://[a-z0-9-]*\.trycloudflare\.com'
# 实测：/healthz 200、/api/v1/photos/public 200、SPA 路由 200（quick tunnel 偶发抖动，重试即可）
```

#### 15.3.1 上线实录（2026-11-24）

- ingress 规则（`buct-sakura.cn` / `www.buct-sakura.cn` → `http://nginx:80`）已写入 tunnel
  `a835caea-15e1-4551-9a7b-69f2cb85726c`，两条 CNAME 指向 `<tunnel_id>.cfargotunnel.com`（proxied）。
- 公网验证（`scripts/verify_prod.py https://buct-sakura.cn`）**ALL CHECKS PASSED**：
  `/`、`/explore`、`/healthz`、`/api/v1/photos/public`（61）、缩略图与变体（307 → COS，
  长缓存）、`/api/v1/search`、`/api/v1/collections/public`（12）、匿名 401。
- 图片链路：媒体端点 307 → `smartphoto-1328781951.cos.ap-beijing.myqcloud.com`，跟随 200、
  `image/jpeg|webp`、`cache-control: public, max-age=31536000, immutable`；AIGC 下载仍返回
  `X-AIGC-Implicit-Label: xmp` 的 PNG。
- 区设置：`always_use_https=on`（http → 301 https）；CORS 白名单已含线上域名与用户列出的
  预览来源（`https://5173.ins.chat`、zeabur 预览、`http://152.136.121.153:5173` 等）。
- 注意：Cloudflare 浏览器完整性检查会拦 `Python-urllib/x` 默认 UA（`error 1010`），
  自检脚本已带常规 User-Agent；第三方脚本调用 API 时也应设置 UA。
- Agent 检索在生产可用：`GET /api/v1/search?q=…&mode=agent` 返回 explanation + steps
  （planner/lexical/facets/vector/explainer），实测约 2.3s。

### 15.4 人像隐私分级上线（2026-11-24 实测）

迁移 `d3e4f5a6b7c8_add_portrait_privacy` 在容器 entrypoint 自动执行到 head；上线步骤：

1. 本地重建 backend 镜像（含 privacy 代码）→ `docker save | gzip` → scp → `docker load`；
2. `up -d --force-recreate backend`（entrypoint 跑 `alembic upgrade head`）；
3. 本地 `scripts/backfill_portrait_privacy.py` 生成 8 张作品的脱敏图（`uploads/redacted/`），
   用 `.tmp/deploy/upload_redacted.py` 以 `redacted/` 前缀上传 COS（写 ContentType + 长缓存），
   同时生成 `UPDATE photos SET privacy_level='sensitive', redacted_path=…, redacted_thumb_path=…`；
4. 服务器 `psql < privacy_mark.sql` 标记 8 行（生产 photos：normal 56 / sensitive 8）。

验证（容器内脚本直连 `http://nginx`，临时 JWT 由 SECRET_KEY 签发，临时 viewer 用后即删）：

| 检查 | 结果 |
|---|---|
| 匿名 `GET /photos/public` | total **56**（61 approved − 5 approved sensitive） |
| 匿名 `GET /photos/public/{sensitive}` | **404** |
| 管理员 `include_sensitive=true` | total **61**，sensitive 详情 200、`is_redacted=false`（看原图） |
| 非作者登录用户 | total 61，详情 200、`is_redacted=true`、`thumb_path=redacted/…`、`variants=null` |
| 非作者缩略图 | 307 → COS `redacted/…_redacted_thumb.jpg`，跟随 200 `image/jpeg` |
| 非作者原图 / 下载 | **403** / **403** |

注意：公开详情路由是 `/api/v1/photos/public/{id}`；`/api/v1/photos/{id}` 是「作者/审核员」鉴权路由，
非作者访问会 403，不要拿它验证公共端行为。

## 附录：与旧方案的对照（避免混用）

| 旧文件（未改动） | 新方案 |
|------------------|--------|
| `deploy/deploy.sh`、`server-setup.sh` | 本文件 §3/§4 + `deploy/docker-compose.prod.yml` |
| `deploy/nginx.conf`（宿主 nginx，`127.0.0.1:8000` upstream） | `deploy/nginx.prod.conf`（容器内 nginx，反代 `backend:8000`） |
| `deploy/.env.production.example` | `deploy/.env.prod.example`（键更全，含容器网络语义） |
| `deploy/visual-buct.service`（systemd 跑 uvicorn） | backend 容器 + `restart: unless-stopped` |
| 根 `DEPLOY.md` | 本文件 |

---

### 15.6 策展专题初始化（2026-11-25 实跑）

上线后需要生成「光的一日」「樱色光谱」两类自动策展专题；脚本幂等，可重复执行。

```bash
# 1) 传到服务器（宿主机上执行）
scp scripts/seed_curation.py wppjkw@<server>:/tmp/seed_curation.py
ssh wppjkw@<server> "chmod 644 /tmp/seed_curation.py"

# 2) 拷进容器并执行（容器内 uid=10001，宿主机 600 权限的文件读不了 → 必须先 chmod 644）
ssh wppjkw@<server> "docker cp /tmp/seed_curation.py sakura-prod-backend:/tmp/seed_curation.py"
ssh wppjkw@<server> "docker exec -w /app sakura-prod-backend python /tmp/seed_curation.py"

# 3) 验证（应为 5 个色卡、公开专题总数 19）
curl -s https://<domain>/api/v1/collections/spectrum | jq '.total, [.palettes[] | {key, photo_count}]'
curl -s 'https://<domain>/api/v1/collections/public?limit=50' | jq '.total'
```

要点：
- 脚本会自动读取 `photos.exif_data["_spectrum"]`，缺失时用缩略图重新采样（56 张约 30–60 秒，走 COS 下载）。
- `light-dawn` 需要 05–09 点拍摄且 `captured_at` 完整的作品；没有作品时专题为 `draft`、不出现在公开列表（首页显示「整理中」占位）。
- 作品入专题只取 `status=approved` 且 `privacy_level!=sensitive`；`photo_count` 与公开列表一致。
- 重复执行不会重复建专题（按 slug upsert，重排 entries）。

### 15.7 视觉相似签名回填（2026-11-25 实跑）

详情页「视觉相似」依赖 `photos.exif_data["_dhash"]`；新上传由上传管线自动计算，
存量作品必须在部署新版后端后回填一次（脚本幂等，可重复执行）：

```bash
# 1) 传到服务器并放开权限（容器内 uid=10001 读不了 600 权限文件）
scp scripts/backfill_visual_signatures.py wppjkw@<server>:/tmp/
ssh wppjkw@<server> "chmod 644 /tmp/backfill_visual_signatures.py"

# 2) 拷进容器，先 dry-run 再实跑（容器内 backend 被拷成 /app，需 -w /app 与 PYTHONPATH）
ssh wppjkw@<server> "docker cp /tmp/backfill_visual_signatures.py sakura-prod-backend:/tmp/"
ssh wppjkw@<server> "docker exec -w /app -e PYTHONPATH=/app sakura-prod-backend \
  python /tmp/backfill_visual_signatures.py --dry-run"
ssh wppjkw@<server> "docker exec -w /app -e PYTHONPATH=/app sakura-prod-backend \
  python /tmp/backfill_visual_signatures.py"

# 3) 验证（应返回 total>0，items 带 similarity 与中文 reasons；实测 64 张 6.3s）
curl -s 'https://<domain>/api/v1/photos/<photo_id>/similar?limit=6' \
  | jq '.total, [.items[] | {title, similarity, reasons}]'
```

要点：
- 脚本优先取缩略图（COS 下载 ×64，约 6–8s），失败自动退回压缩图/原图；单张失败只告警。
- 未公开/敏感作品也会计算签名（候选过滤在查询层做，不影响公开列表）。
- 换机器或重跑只需再执行一次；`--force` 可强制重算，`--limit/--only` 便于抽查。
- 验收：`pytest tests/test_visual_similarity.py -q` = 7 passed。

### 15.8 AI 创作台上线（2026-11-25 实跑）

站内「AI 创作台」调阿里云百炼直连异步生图（`qwen-image-3.0-pro`，单张约 50–60s），
草稿图只落 `uploads/generated/`，作者确认后走普通上传接口发布为待审 AIGC 作品。

1. **渠道密钥**：服务器 `deploy/.env.prod` 需要 `DASHSCOPE_API_KEY`（已有则不用动，**不要回显**）。
   其余用代码默认值：`AIGC_GENERATION_ENABLED=true`、`AIGC_IMAGE_DAILY_LIMIT=5`、
   `AIGC_IMAGE_PRICE_USD=0`（按实际渠道价填，用于成本观测图标；不填只是成本显示为 0）。
2. **部署**：重建 backend 镜像 → `docker save | gzip -1` → scp → 服务器 `docker load` →
   `docker compose -f deploy/docker-compose.prod.yml -f deploy/docker-compose.server.yml \
     --env-file deploy/.env.prod up -d --force-recreate backend`；
   容器 entrypoint 自动 `alembic upgrade head`（迁移 `a7b8c9d0e1f2`）。
3. **验收（2026-11-25 实测）**：

```bash
curl -s https://<domain>/api/v1/aigc/config          # enabled=true, 三档尺寸, daily_limit=5
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<domain>/api/v1/aigc/generations  # 401（匿名）

# 用本人 token 发起并轮询（token 在容器内 mint，不要在日志里回显）
curl -s -X POST https://<domain>/api/v1/aigc/generations \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"prompt":"黄昏的校园，樱花与红砖教学楼，暖色逆光","size":"landscape"}'
# → 202 queued/running → succeeded（实测 61.3s，latency_ms=61304）
curl -s -o /tmp/aigc.png -w '%{http_code} %{content_type} %{size_download}\n' \
  https://<domain>/api/v1/aigc/generations/<id>/image -H "Authorization: Bearer $TOKEN"
# → 200 image/png 2804906（1664×928）

curl -s -o /dev/null -w '%{http_code}\n' -X DELETE \
  https://<domain>/api/v1/aigc/generations/<id> -H "Authorization: Bearer $TOKEN"   # 204
```

4. 注意事项：
   - 生成是**后台任务**（`BackgroundTasks`），请求超时设置别卡在 60s 以下；
   - 服务重启会打断 in-flight 任务，状态接口按 `AIGC_IMAGE_TIMEOUT+120s` 自动标 failed，用户可重新生成；
   - 每日额度按东八区自然日、只计非 failed 记录；失败/删除会释放额度；
   - 生成图不写 `ai_usage_events` 的 token，只记 `operation=aigc.generate` + `cost_usd`（按 `AIGC_IMAGE_PRICE_USD`）；
   - 验收后记得 `DELETE` 测试记录，避免占用额度与磁盘。

### 15.9 Cloudflare 边缘缓存（2026-11-26 落地）（历史口径：**2026-12-08 起被 §18 取代**，CF 不再代理，purge 脚本已删）

> **整段仅作历史排障参考。** 当前不要创建 CF Cache Rule、不要执行 purge，也不要恢复 tunnel；
> 当前发版与自检命令见 §18 和 `HANDOFF.md`。

#### 发版自检（必跑）

```bash
# 用服务器 .env.prod 同一份凭据；本地 .tmp/deploy/cf.env 里放 CF_API_TOKEN / CF_ZONE_ID
python3 scripts/post_deploy_check.py --purge
```

它会先清 CF 上 4 个 HTML 壳 URL，再校验：`/` `/index.html` `/explore` `/login` 200、
线上 shell 引用的 `/assets/*` 全部 200 且与本地 `frontend/dist` 的 hashed 文件名一致
（不一致 = 边缘仍是旧壳，白屏根因）、5 个公开 API 200。任何失败退出码 1。

发版顺序固定为：构建镜像 → `docker save`/`scp` → 服务器 `docker load` →
`up -d --force-recreate` → `post_deploy_check.py --purge` → 通过后才算发版完成。
`browser_cache_ttl` 必须保持 `0`（Respect Existing Headers），否则用户浏览器会缓存旧 HTML。


目标：让 HTML 壳与匿名公开 API 也吃上 Cloudflare 边缘缓存，减少「边缘 → Tunnel → 源站」往返。
前置：源站 nginx 已把 `/index.html` 改为可被共享缓存复用：
`Cache-Control: public, max-age=0, s-maxage=20, stale-while-revalidate=10`
（浏览器仍每次带 ETag 校验；CF 只缓存 20s）。仅靠响应头 CF 默认不缓存 HTML，必须显式配 Cache Rules。

1. **两条 Cache Rules**（Zone → Caching → Cache Rules，或 API
   `PUT /client/v4/zones/{zone}/rulesets/phases/http_request_cache_settings/entrypoint`）：

| 规则 | 匹配表达式 | 动作 |
|---|---|---|
| SPA 壳 300s | `(http.host eq "buct-sakura.cn" or http.host eq "www.buct-sakura.cn") and http.request.method eq "GET" and not starts_with(http.request.uri.path, "/api/") and not starts_with(http.request.uri.path, "/admin")` | Cache eligible；Edge TTL = Override origin, 300s；Browser TTL = Respect origin |
| 匿名公开 API 30s | `http.request.method eq "GET" and not any(http.request.headers["authorization"][*] ne "") and (starts_with(http.request.uri.path, "/api/v1/photos/public") or starts_with(http.request.uri.path, "/api/v1/collections") or starts_with(http.request.uri.path, "/api/v1/creators") or starts_with(http.request.uri.path, "/api/v1/search") or http.request.uri.path eq "/api/v1/tags/public/popular" or ends_with(http.request.uri.path, "/similar") or ends_with(http.request.uri.path, "/neighbors"))` | Cache eligible；Edge TTL 30s；Browser TTL = Respect origin |

  注意：
  - 表达式里用 `http.request.headers["authorization"][*]`（数组）判断，直接 `headers["authorization"] eq ""`
    会报 `20127` 解析错误；
  - **不要把 `/api/` 全量缓存**：带鉴权头的请求会拿到别人的响应；媒体端点（`/image/*`）也不进边缘缓存，
    避免 `access_token` 查询参数成为缓存键；
  - 静态资源（`/assets/*`、图片、字体）本来就按扩展名被 CF 默认缓存（`HIT, age=...`），无需额外规则。

2. **发版流程必须 purge HTML**（否则用户最多 300s 内拿到旧壳，旧壳引用的 hashed asset 已被新镜像替换 → 白屏；因为可 purge，SPA 壳给了 300s 换取边缘命中率）：

```bash
CF_API_TOKEN=... CF_ZONE_ID=... python3 scripts/purge_cloudflare_cache.py
# 或指定文件：scripts/purge_cloudflare_cache.py（默认清 4 个 HTML URL）
```

   凭据存 `.tmp/deploy/cf.env`（0600，`.tmp/` 已 gitignore）；脚本优先 IPv4（部分网络对
   `api.cloudflare.com` 的 IPv6 会黑洞，std-lib 会卡到超时）。

3. **验收（2026-11-26 实测）**：

```bash
curl -sI https://buct-sakura.cn/ | grep -iE 'cache-control|cf-cache-status|age'
# 第一次 MISS；之后 cf-cache-status: HIT、age: N、cache-control: public, max-age=0, s-maxage=20, ...
curl -sI https://buct-sakura.cn/api/v1/photos/public?limit=4 | grep -iE 'cf-cache-status|age|x-cache-status'
# 匿名：MISS → HIT（30s）；带 Authorization 头：cf-cache-status: DYNAMIC、x-cache-status: BYPASS
curl -sI https://buct-sakura.cn/assets/index-*.js | grep -iE 'cf-cache-status|age'
# 静态资源：HIT（CF 默认缓存）
```

   实测（本机出口在欧洲 AMS 边缘，TTFB 绝对值偏慢，看结构变化）：HTML MISS 1.4–2.7s → HIT 冷连接 0.92–1.15s、keep-alive 复用连接 **0.25s**；
   公开 API MISS 3.04s → HIT 1.03–1.26s；COS 图片直连 ≈0.40s；Brotli（`content-encoding: br`）与
   HTTP/3（`alt-svc: h3`）已开启。

4. **已知限制**：
   - 30s API TTL 很短（为了新作品/策展及时出现），冷启动仍会有 MISS；SPA 壳 300s 靠发版 purge 兜底；
   - 边缘缓存命中率取决于各地 POP 预热，单点 curl 只能看到当前边缘节点；
   - 发布后台/前端静态资源更新时，建议同时 purge HTML；不 purge API 也最多 30s 过期；
   - Cloudflare API Token 权限：`Zone → Cache Rules: Edit`、`Zone → Cache Purge: Purge`、`Zone Settings: Read`。

## 16. SEO 与站点元信息（2026-11-24 落地）

站点公开后需要被搜索引擎与社交平台正确索引/预览：

- **`robots.txt` / `sitemap.xml` 由后端生成**（`backend/app/main.py`），nginx 用 exact location 反代：
  - `/robots.txt`：允许公开页面，禁止 `/admin`、`/api/`、`/login`、`/upload`，并给出 sitemap 地址；
  - `/sitemap.xml`：首页 + `/explore` + `/collections` + 已发布专题 + 最多 5000 张「approved 且非 sensitive」作品；
    **敏感人像作品与待审作品不会出现在 sitemap 里**（有回归测试 `backend/tests/test_seo_endpoints.py`）。
  - 站点地址由 `SITE_BASE_URL`（默认 `https://buct-sakura.cn`）决定，换域名只改这一个配置。
- **SPA 元信息**：`frontend/index.html` 带 description / canonical / og:* / twitter:* / JSON-LD(WebSite+SearchAction)；
  路由切换时 `router/index.ts` 的 `afterEach` 更新 `document.title`（首页/探索/检索/专题/作品/后台等各有标题）。
- **验证**：
  ```bash
  curl -s https://buct-sakura.cn/robots.txt
  curl -s https://buct-sakura.cn/sitemap.xml | head
  curl -s https://buct-sakura.cn/sitemap.xml | grep -c '<url>'   # 期望 = 3 + 专题数 + 公开作品数
  ```
  2026-11-24 本地实测：71 条（3 + 12 专题 + 56 公开作品）。
- **分享卡（og 标签，2026-11-24 落地）**：微信/Twitter/Telegram 等抓取页面时只读 HTML、
  不执行 JS，因此后端提供两个极简 HTML 端点（`backend/app/main.py`）：
  - `GET /api/v1/share/photo/{id}`：og:title / og:description（优先 AI caption）/ og:image
    （`/image/compressed` 稳定端点）/ og:url / twitter:card；**sensitive、pending、不存在一律 404**；
  - `GET /api/v1/share/collection/{slug}`：专题标题/简介/作品数 + 第一张公开作品封面。
  nginx 用 `map $http_user_agent $sakura_share_bot` 把爬虫/社交平台的
  `/photo/{id}`、`/collections/{slug}` rewrite 到这两个路径（普通浏览器仍回 SPA）。
  验证：
  ```bash
  curl -s -H 'User-Agent: Twitterbot/1.0' https://buct-sakura.cn/photo/<work-id> | grep -E 'og:title|og:image'
  curl -s -H 'User-Agent: MicroMessenger/8.0' https://buct-sakura.cn/collections/<slug> | grep og:title
  curl -s https://buct-sakura.cn/photo/<work-id> | head -c 100   # 普通 UA 仍是 SPA
  ```
  注意：rewrite 正则里的 `{}` 量词**必须加引号**，否则 nginx 会把 `{` 当 block 开始导致 `nginx -t` 失败。
- **缓存注意**：当前 CF 仅 DNS，不做 sitemap purge；阿里边缘将 `/sitemap.xml` 反代到源站，后端响应缓存 1h。
  若发现更新延迟，先检查该 TTL 与两端反代链路。

### 15.5 邮箱验证码与发信通道（2026-11-24）

登录/注册的邮箱验证码需要真实发信，支持 `console | smtp | resend` 三种通道（`EMAIL_PROVIDER`）。
本地开发用 `console`（`EMAIL_ENABLED=false` + `DEBUG=true` 时接口直接返回 `dev_code`）；
**生产必须配置真实通道，否则 `/api/v1/auth/email-code` 返回 503（fail-closed，不会假装发送成功）**。

#### 方案 A：Resend（免 SMTP，推荐）

1. 在 Resend 控制台 **Domains → Add Domain** 添加 `buct-sakura.cn`；
2. 按提示把 DKIM / SPF / DMARC 记录加到 Cloudflare DNS（`buct-sakura.cn` 的 NS 已在 Cloudflare）；
3. 等待 Resend 显示 **Verified**；
4. 在 `deploy/.env.prod` 填：

```ini
EMAIL_ENABLED=true
EMAIL_PROVIDER=resend
RESEND_API_KEY=re_xxxxxxxx
RESEND_FROM=视觉百花 <noreply@buct-sakura.cn>
REQUIRE_EMAIL_VERIFICATION=true   # 域名验证通过后再打开
```

5. `docker compose ... up -d --force-recreate backend`（env_file 只在 recreate 时重读）。

**注意**：Resend 的 **send-only restricted key** 不能调 `/domains` 接口（返回
`restricted_api_key`），域名验证只能在控制台做；若要自动化，需要用 **Full access** key。
域名未验证前只能发往 Resend 账号本人邮箱（可用 `onboarding@resend.dev` 测试）。

#### 方案 B：SMTP（QQ/163/企业邮箱）

```ini
EMAIL_ENABLED=true
EMAIL_PROVIDER=smtp
SMTP_HOST=smtp.qq.com
SMTP_PORT=465
SMTP_USERNAME=you@qq.com
SMTP_PASSWORD=<SMTP 授权码，不是登录密码>
SMTP_FROM=视觉百花 <you@qq.com>
SMTP_USE_SSL=true
SMTP_USE_TLS=false
REQUIRE_EMAIL_VERIFICATION=true
```

#### 验证

```bash
curl -s -X POST https://buct-sakura.cn/api/v1/auth/email-code \
  -H 'Content-Type: application/json' \
  -d '{"email":"你的邮箱@example.com","purpose":"login"}'
# 期望 {"ok":true,...,"delivered":true}（生产不返回 dev_code）
```

安全约定：验证码只存 HMAC 哈希；60s 冷却、每小时 10 次、5 次尝试上限；
`forgot` 对未注册邮箱返回相同提示（防枚举）；重置密码后 `token_version++` 旧 token 失效。

## 17. 生产可靠性：就绪检查 / 异地备份 / 可用性巡检（2026-11-24 落地）

### 17.1 就绪检查 `/health/ready`

`/healthz` 是 nginx 静态 200（只证明容器活着，不碰数据库）；真正的就绪检查走后端。
当前阿里边缘只反代 `/api/`、`/sitemap.xml` 与 `/robots.txt`，**公网 `/health/ready` 会落回 SPA**；
运维检查应在腾讯源站容器网络内执行：

```bash
docker exec sakura-prod-nginx wget -qO- http://backend:8000/health/ready
# {"status":"ready","checks":{"database":true,"storage":"ok"},"version":"1.0.0"}
```

- 数据库 `SELECT 1` 失败 → HTTP **503**（`status=not_ready`），监控/编排应据此摘流；
- 对象存储探测失败只把 `checks.storage` 标为 `error`，**不阻塞就绪**——避免 COS 抖动把整站判死；
- nginx 已加 `location = /health/ready` 反代（`access_log off`，重复声明安全头），服务器本地监控不走公网也能查后端。

### 17.2 异地备份到对象存储（COS）

`deploy/backup.sh` 现在会在本地 `pg_dump` 后自动把备份上传到桶内 `backups/` 前缀：

```bash
# STORAGE_BACKEND=s3|hybrid 时自动启用；BACKUP_REMOTE=0 可关
BACKUP_DIR=~/sakura-backups bash deploy/backup.sh
# 日志应包含「上传 PG 备份到对象存储 backups/」与「对象存储备份完成」
```

- 实现：`deploy/backup_upload.py` 在 backend 容器内执行（复用容器里的 boto3 与 `S3_*` 环境），宿主机无需装依赖；dump 通过 **stdin** 传入，避免 `docker cp` 的 uid 权限问题；
- 远端保留 `BACKUP_REMOTE_KEEP_DAYS`（默认 30 天），按前缀 `backups/` 清理过期对象；
- **恢复演练（从对象存储拉回，2026-11-24 实测）**：容器内 `download_file` → 恢复到临时库 `sakura_remote_restore` → `photos=64 / users=4 / collections=12 / moderation_reviews=11` → 删库清理，全流程通过；
- COS 侧踩坑：① `put_object` 需关掉 AWS 新版默认流式 CRC 校验（`request_checksum_calculation="when_required"`），否则 `UnseekableStreamError`；② 用 `ContentLength` 显式给长度；
- 媒体（s3/hybrid）不随数据库每日打 tar；COS 保留 originals，热媒体可再生，桶上应开启 **版本控制 + 生命周期规则**（见 §6.4）。
- **2026-12-10 hybrid 复验**：`pg-20261210-105742.dump` 上传后重新 GET，7871551 字节与 SHA-256 均和本地一致；`pg_restore --list` 识别为 CUSTOM、289 个 TOC entries。

### 17.3 可用性巡检与告警

宿主机运行 `python3 deploy/uptime_check.py` 即可，脚本只依赖 Python 标准库。无参数且未设置阈值时沿用原有三项 HTTP 检查，现有 cron 无需改动。

- `/health/ready` 必须返回 HTTP 200、JSON 字段 `status="ready"` 和布尔值 `checks.database=true`。
- `/api/v1/photos/public?limit=1` 必须返回 HTTP 200 与合法 JSON。
- `/sitemap.xml` 必须返回 HTTP 200 且包含 `<urlset`。

加 `--strict-ops` 可同时启用以下三项检查。环境变量逐项覆盖默认值，空白按未设置处理。无开关时可仅设置需要的那一项。阈值必须为正数，磁盘上限为 100，配置错误也会告警。

| 环境变量 | 严格模式默认值 | 检查对象 |
|---|---|---|
| `UPTIME_DISK_MAX_PERCENT` | 85% | `UPTIME_DISK_PATH` 所在文件系统，默认 `/` |
| `UPTIME_PG_DUMP_MAX_AGE_HOURS` | 30 小时 | `BACKUP_DIR` 下最新的 `pg-*.dump`，默认 `/var/backups/sakura-gallery` |
| `UPTIME_REMOTE_BACKUP_MAX_AGE_HOURS` | 36 小时 | 通过运行中的生产 backend 容器检查对象存储，`BACKUP_REMOTE_PREFIX` 默认 `backups` |

先确认备份目录与 `backup.sh` 一致，执行 cron 的用户可访问 Docker，且已配置异地备份。仅做本地备份的站点请单独设置前两项。以下示例每 5 分钟巡检，远端阈值覆盖为 40 小时。

```cron
*/5 * * * * cd $HOME/sakura-gallery && ALERT_EMAIL_TO=ops@example.org BACKUP_DIR=$HOME/sakura-backups UPTIME_REMOTE_BACKUP_MAX_AGE_HOURS=40 python3 deploy/uptime_check.py --strict-ops >> $HOME/sakura-uptime.log 2>&1
```

- `UPTIME_BASE_URL` 默认 `https://buct-sakura.cn`，自部署时请改为本站地址。`UPTIME_TIMEOUT` 默认 15 秒，`UPTIME_REMOTE_CHECK_TIMEOUT` 默认每条 Docker 命令 60 秒。
- 备份缺失、为空、超时或检查失败均在 10 秒后重试一次。仍失败则退出 1，恢复退出 0。`ALERT_EMAIL_TO` 为空时仅记录日志。发信从 `ENV_FILE`（默认 `deploy/.env.prod`）读取 `RESEND_API_KEY` 与 `RESEND_FROM`，其他巡检变量需在宿主环境设置。
- `ALERT_COOLDOWN_MINUTES` 默认 30 分钟，持续故障期间限制重复告警，恢复时发送一次通知。多站点巡检请分别设置 `UPTIME_STATE_FILE`，默认 `<repo>/.tmp/sakura-uptime-state.json`，写入失败时尝试 `/tmp`。

### 17.4 安全响应头（HSTS）

当前由**阿里云边缘 nginx**终止 HTTPS（证书由腾讯侧 acme.sh 签发/续期并中继到边缘），源站 nginx 同时下发：

```
Strict-Transport-Security: max-age=31536000; includeSubDomains
X-Content-Type-Options: nosniff
X-Frame-Options: SAMEORIGIN
Referrer-Policy: strict-origin-when-cross-origin
```

注意 nginx `add_header` 的继承规则：location 里一旦声明 `add_header`，server 级头不再继承，因此每个自定义 location 都重复声明（已在配置里逐处补齐）。

### 17.5 历史生产快照（2026-11-24 21:26；数量与架构不代表当前）

| 项目 | 状态 |
|---|---|
| `https://buct-sakura.cn/healthz` | 200 `ok` |
| `/health/ready` | 200 `ready`（database true / storage ok） |
| HSTS 与安全头 | 已下发（`curl -I` 实测） |
| 备份 cron | 每日 03:17，PG dump + COS 异地上传（30 天保留） |
| 巡检 cron | 每 5 分钟，异常发信 + 恢复通知 |
| 恢复演练 | 从 COS 拉回并恢复成功（64/4/12/11） |

### 17.6 匿名只读接口微缓存扩容（2026-11-24）

nginx 已把微缓存从「列表 + 检索 + 专题」扩到**公开作品详情**：

| location | TTL | 说明 |
|---|---|---|
| `= /api/v1/photos/public`（列表） | 30s | 首页/探索页首屏 |
| `^~ /api/v1/photos/public/`（详情） | 30s | 高频分享落地页；带 `Authorization` 时 `BYPASS`，不缓存作者/审核员视图 |
| `^~ /api/v1/search` | 10s | 检索与 facets |
| `^~ /api/v1/collections` | 30s | 首页专题横滑 + 专题详情 |

验证（线上实测）：

```bash
curl -sD- -o /dev/null https://buct-sakura.cn/api/v1/photos/public/<id> | grep -i x-cache-status
# 第一次 MISS，后续 HIT；加 -H 'Authorization: Bearer …' 返回 BYPASS
```

注意：`location ^~ /api/` 会跳过正则 location，所以新增缓存点必须用 `^~` 前缀（```
location ^~ /api/v1/photos/public/```），不能用正则。

### 17.7 线上真机容量采样（2026-11-24）

在腾讯云 2C4G 生产机上，从本机经 SSH 隧道直连服务器内网 `127.0.0.1:18080`（绕开 Cloudflare）
用 `scripts/loadtest.py` 采样（未改动线上限流配置）：

| 场景 | 并发 | 尝试吞吐 | p50 | p95 | 说明 |
|---|---|---|---|---|---|
| 混合读（list+search+thumb） | 24 | 24.7 req/s | 31ms | 203ms | 5346 个 429：单 IP 超过 nginx `limit_req 30r/s` |
| 公开列表（缓存） | 8 | 34.7 req/s | **11ms** | **39ms** | 仍未完全避开限流；200 响应 p50 11ms 即缓存命中耗时 |

结论：

- 线上匿名流量对**单个 IP** 被 `limit_req_zone api_general rate=30r/s` + `limit_conn 50` 保护，
  真实用户不会互相挤占；单 IP 压测拿不到「总吞吐」上限，这是有意为之，不是性能缺陷。
- 采样期间容器资源几乎空闲：nginx ≈4.5MiB / backend ≈157MiB / pg ≈74MiB，宿主 load 0.34——
  **CPU 与内存都不是瓶颈**，上限在带宽与限流策略。
- 缓存命中时公开列表 p50 11ms、p95 39ms；未缓存时（§14 cgroup 模拟）单机后端约 57 req/s、
  开微缓存后混合读约 301 req/s。生产有 Cloudflare 在前，静态资源与限流部分由边缘承担。
- 若要做「多 IP 总吞吐」压测，应在**预发布环境**临时移除 `limit_req`，或从多台机器打；不要在线上
  为了压测放开限流。

### 17.8 图片 sitemap 与作品 lastmod（2026-11-24）

`/sitemap.xml` 已升级为**图片 sitemap**（Google image sitemap 扩展）：

- `urlset` 增加 `xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"`；
- 每件公开作品除 `<loc>`（`/photo/{id}`）+ `<lastmod>`（updated_at / published_at）外，
  追加 `<image:image>`：`<image:loc>` 指向稳定端点
  `/api/v1/photos/{id}/image/compressed`（307 → COS，**不放预签名 URL**，避免过期）、
  `<image:title>` 作品标题、`<image:caption>` 取 AI 打标 `_ai_caption`（≤300 字）。
- 敏感（privacy_level=sensitive）与待审作品仍不收录；测试见
  `backend/tests/test_seo_endpoints.py::test_sitemap_includes_image_entries`。

nginx 对 `/sitemap.xml` 已是 1h 反代缓存，改动后重新部署 backend 即可生效。

---

## 18. 备案后分层架构 + 混合存储 + ACR 部署（2026-12-08 定稿，取代 §15.3 / §15.9 的 CF 代理口径）

ICP 备案通过（京ICP备2026044958号，**接入商=阿里云**）。**用户确认长期保留本分层结构。**

### 18.1 分层拓扑
```
用户 → https://buct-sakura.cn (DNS-only A → 47.122.108.88)
     → 阿里云边缘 2C/1G（ssh wpp-server, root）宝塔 nginx 443：
         TLS + SPA 静态 /www/wwwroot/buct-sakura + /api/ 反代
     → https://152.136.121.153:26143（腾讯 host vhost 全站边缘口，已放行端口）
     → 腾讯 4G：docker nginx(18080) → backend → PG；热媒体本地 FileResponse
原图 → 307 预签名 → 腾讯 COS（冷存，不占服务器带宽）
```
- **为什么边缘在阿里云**：腾讯云 443 对「备案接入商不在本云」的域名按 SNI 注入 RST
  （实测：无 SNI 的 443 正常、带 SNI 即 RST、非 443 端口正常）。备案在阿里云 ⇒ 阿里 443 可用。
  腾讯 443 保留监听，待办腾讯云接入备案后可切回。
- 阿里云机只跑轻量边缘（与 xzc 项目共存，1G+swap 足够）；**重活一律留腾讯 4G**。
- 模板：`deploy/aliyun-edge-vhost.conf`、`deploy/host-vhost-buct-sakura.conf`
  （安装到各自 `/www/server/panel/vhost/nginx/buct-sakura.cn.conf`，0600）。
- 真实 IP：两层 vhost 均覆写 `CF-Connecting-IP=$remote_addr`；docker nginx 主 server
  **必须 `http2 on`**（宝塔上游会发 HTTP/2，否则 h2 preface 被当请求 404）。
- 腾讯 sudoers：`/etc/sudoers.d/sakura-nginx` 仅 `nginx -s reload` / `nginx -t` NOPASSWD。

### 18.2 证书
acme.sh DNS-01（CF 仅留 DNS 托管）在**腾讯**签/续期 buct+www；
`--install-cert` 到腾讯 `/www/server/panel/vhost/cert/buct-sakura.cn/` 与 `~/certs/main/`；
reloadcmd = 腾讯 reload + `scp` 两pem 到阿里云同路径 + 阿里 reload（腾讯 wppjkw→阿里 root ssh 已授权）。

### 18.3 存储 hybrid 与迁移
- `STORAGE_BACKEND=hybrid`：热前缀本地、`originals/` COS。S3_* 配置保留（冷路由+备份）。
- hybrid 与 s3 均默认跳过 uploads 日打包并上传 PG dump 到 COS；改 `deploy/backup.sh` 后必须同步服务器。
  2026-12-10 清理两份误生成热媒体包后，源站磁盘使用率 84%、可用约 10G；不得为继续清理而直接全量 prune 共享 Docker 资源。
- 迁移 `scripts/migrate_cos_to_local.py`：容器内 `docker exec -u 0` 跑；**跑完必须
  `chown -R 10001:10001 /app/uploads`**（root 迁移会改属主，backend 非 root 写热媒体会 500）。
  COS head/list 的 Size/ETag 与 GET 实际字节实测不一致 ⇒ 校验以 GET 自洽长度 + 抽样双 GET
  sha256（`--reverify N`）为准；`cos-internal` endpoint 的 GET 报 InvalidArgument，用公网。
  backend 容器 512m 限额，worker ≤8 防 OOM。
- 备份：`backup.sh` hybrid 视同 s3 跳 uploads tar；PG dump 传 COS `backups/`（30 天）；
  热媒体可由 originals 经 backfill 再生。**COS 热前缀对象保留作回滚源，删除需用户批准**。

### 18.4 部署（2026-12-10 起启用 Actions 手动 CD）
1. 常规发版先等 CI 通过，再执行 `gh workflow run deploy --ref master`。工作流以国内源和
   `provenance:false sbom:false` 构建两镜像，tag=commit SHA，推送 ACR 后自动执行下面两步。
2. 腾讯通过 `scripts/ci_deploy.sh` pull + tag latest + compose up；dist 同步到阿里云边缘
   （无 rsync，使用 tar 管道）；随后自动执行 `scripts/post_deploy_check.py`。
3. `gh run watch` 观察发布，任一阶段失败不得视为上线完成。
4. 应急仍可本机 `docker build --provenance=false --sbom=false`（带国内源 build-arg）→
   push 两镜像 → ssh 跑 `ci_deploy.sh` → 同步 dist → post_deploy_check。
   回滚需同时恢复旧镜像 tag 与对应版本的 dist，避免前后端错位。
- 回滚 = 第 2 步传旧 tag。`.github/workflows/deploy.yml` 与 GitHub Secrets 已就绪但**未入库启用**
  （gh OAuth 缺 workflow scope；解锁后 push 即自动触发）。旧 scp tar 流 / deploy-from-local.sh 废弃。

### 18.5 回收与观察期（2026-12-09 完结）
- 已回收：upload.buct-sakura.cn DNS 记录、IP:26180 端口、nginx 直连上传块与 CORS map。
- **CF Tunnel 2026-12-09 观察期满回收**：容器 stop/rm、compose cloudflared 段删除、
  docker nginx `set_real_ip_from` 收窄为桥接网关 172.26.0.1（+127.0.0.1）。
  真实 IP 链：阿里边缘覆写 CF-Connecting-IP=客户端；腾讯 vhost `map $remote_addr` 仅信任
  47.122.108.88 传来的头；双客户端实测日志 IP 各自独立（限流不共享）。
  回滚路径改为：DNS 回 CNAME 已不可用（tunnel 已删）→ 如需回退重建 tunnel 或改 DNS 指阿里/腾讯边缘口。
- 阿里云磁盘清理（2026-12-08，用户批准）：docker 未用镜像+构建缓存 ~10G、journal vacuum 到 50M；
  `/www/backup` 宝塔备份不动。
