# Sakura Gallery 运维交接文档（2026-12-09；2026-12-10 更新备份与本地环境）

> 配套归档：`~/sakura-handoff-20261209.tar.gz`（含本仓库全量 + 凭据 + 记忆，**内含明文密钥，仅限本人迁移使用，勿上传/分享**）。
> 本文不含密钥值，只写位置与用法。

## 1. 当前架构（用户确认长期保留）

```
用户 → https://buct-sakura.cn （DNS-only A → 47.122.108.88，CF 仅留 DNS 托管）
  → 阿里云边缘 2C/1G/40G（ssh wpp-server = root@47.122.108.88）
      宝塔 nginx 443：TLS + SPA 静态 /www/wwwroot/buct-sakura
      /api/、/sitemap.xml、/robots.txt 反代 ↓
  → https://152.136.121.153:26143 （腾讯 4G 机 host vhost 全站边缘口）
      宝塔 nginx → 127.0.0.1:18080 → docker nginx → backend:8000 → PG
      热媒体：本地 /app/uploads（FileResponse immutable+304）
原图/下载 → 307 预签名 → 腾讯 COS smartphoto-1328781951（ap-beijing，冷存 20G）
```

- **为什么边缘在阿里云**：备案接入商=阿里云（京ICP备2026044958号）。腾讯云 443 对非本云接入备案域名按 SNI 注入 RST（实测：无 SNI 正常、带 SNI 即 RST、非 443 端口正常）。腾讯 443 保留监听，办腾讯云接入备案后可切回。
- 阿里云机与 xzc 项目（4 容器）共存，1G+swap3G 只跑轻量边缘；**重活一律留腾讯**。
- 真实 IP 链：阿里边缘覆写 `CF-Connecting-IP=$remote_addr`；腾讯 vhost `map $remote_addr` 仅信任 47.122.108.88 传来的头；docker nginx `set_real_ip_from 172.26.0.1`（桥接网关）+127.0.0.1，主 server **必须 `http2 on`**（宝塔上游发 h2，否则 404）。
- CF Tunnel **已于 2026-12-09 回收**（容器删、compose 段删）。回滚不能回 CNAME；如需回退改 DNS 指边缘口或重建 tunnel。
- 证书：acme.sh DNS-01 在**腾讯**签/续期（buct+www），install 到腾讯 `/www/server/panel/vhost/cert/buct-sakura.cn/` 与 `~/certs/main/`；reloadcmd 中继 scp+reload 到阿里云同路径（腾讯 wppjkw→阿里 root ssh 已授权）。

## 2. 凭据与访问（归档内位置）

| 用途 | 位置 | 说明 |
|---|---|---|
| 腾讯 SSH | `.tmp/deploy/id_ed25519` | `ssh -i … wppjkw@152.136.121.153`；sudo 密码会话内由用户提供；sudoers `/etc/sudoers.d/sakura-nginx` 仅 nginx reload/-t |
| 阿里 SSH | 归档 `ssh/wpp123.pem` → 新机 `~/.ssh/` chmod 600 | `ssh wpp-server`（config 条目见归档 `ssh/config`） |
| 腾讯→阿里 | 腾讯 `~/.ssh/id_ed25519.pub` 已入阿里 authorized_keys | 证书中继用 |
| CF DNS | `.tmp/deploy/cf_dns.env`（**CF_DNS_TOKEN**/CF_ZONE_ID） | DNS 编辑 + acme DNS-01；服务器副本：腾讯 `~/sakura-gallery/.tmp/deploy/`、阿里 `~/sakura-edge/.tmp/deploy/` |
| CF purge | `.tmp/deploy/cf.env` | 已无用（CF 不代理），无 analytics 权限 |
| 腾讯 COS | `.tmp/deploy/cos.env` | hybrid 冷路由 + PG 备份 |
| ACR | GitHub Secrets：ACR_USERNAME/ACR_PASSWORD | 个人版 `crpi-fcic11vc8fp171hc.cn-heyuan.personal.cr.aliyuncs.com/sakurabuct`；push 必须 `provenance:false sbom:false` |
| GitHub | 归档 `gh/hosts.yml`（OAuth token） | **缺 workflow scope**：push 含 `.github/workflows/` 的提交被拒；`gh auth refresh -s workflow` 解锁 |
| 生产登录 token | `.tmp/nas_upload/prod_token` | mint 模式见 `.tmp/deploy/mint_admin_token.py`（jose + token_version，无需密码） |
| 本地演示账号 | `backend/.seed-demo-credentials.json` | 仅本地开发 |
| 上传状态机 | `.tmp/nas_upload/state.json` | scan/selected/screened/kept/uploaded 全量 manifest |

## 3. 发版 / 回滚 runbook（当前手动链路）

1. 本机构建（**必须国内源 + 关 attestation**）：
   `docker build --provenance=false --sbom=false -f deploy/Dockerfile.backend -t sakura-gallery-backend:latest --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple backend/`
   `docker build --provenance=false --sbom=false -f deploy/Dockerfile.frontend -t sakura-gallery-frontend:latest --build-arg NPM_REGISTRY=https://registry.npmmirror.com .`
2. tag+push 两镜像到 ACR（`:latest` 或 sha）。
3. `scp scripts/ci_deploy.sh 腾讯:/tmp/` 后
   `ssh 腾讯 "TAG=<tag> ACR_USER=<user> ACR_PASS=<pass> bash /tmp/ci_deploy.sh"`
   （pull + tag latest + compose up；**密码走环境变量**，别和脚本 stdin 混用）。
4. dist 同步阿里：`tar czf - -C frontend dist | ssh wpp-server 'tar xzf - -C /www/wwwroot/buct-sakura --strip-components=1'`（阿里无 rsync）。
5. `python3 scripts/post_deploy_check.py`（`--purge` 已 no-op）+ `scripts/probe_ttfb.py`。
- 回滚 = 第 3 步传旧 tag。compose/nginx 模板改动要**同步服务器 deploy 目录**（镜像只带 nginx.conf）。
- GitHub Actions（`.github/workflows/deploy.yml`，本地保留已 gitignore）与 Secrets（含 ALIYUN_SSH_KEY、DEPLOY_SSH_PRIVATE_KEY、DEPLOY_HOST）已就绪；解锁 workflow scope 后 push 即启用自动 CD。

## 4. 存储 / 备份 / 迁移

- `STORAGE_BACKEND=hybrid`（腾讯 `.env.prod`）：热前缀本地、`originals/` COS；S3_* 保留。
- 迁移脚本 `scripts/migrate_cos_to_local.py`：容器内 `docker exec -u 0 -w /app … python /tmp/…`；**跑完必须 `chown -R 10001:10001 /app/uploads`**（root 迁移改属主 → backend 写热媒体 500）。
- **COS head/list 的 Size/ETag 与 GET 实际字节实测不一致** ⇒ 校验以 GET 自洽长度 + `--reverify N` 抽样双 GET sha256；`cos-internal` endpoint GET 报 InvalidArgument，用公网；worker≤8（backend 512m 限额防 OOM）。
- 备份：cron 03:17 `deploy/backup.sh`；`s3`/`hybrid` 都跳过 uploads 日打包，PG dump 自动上传 COS `backups/`（30 天），本地保留 7 天；热媒体可由 originals 经 `scripts/backfill_variants.py` 等再生。
- **2026-12-10 已修复 hybrid 漏判并同步服务器**：最新 `pg-20261210-105742.dump` 已完成 COS GET 字节数 + SHA-256 校验；删除 12-09/12-10 两份误生成的 3.8G uploads 包后，源站磁盘从 96% 降到 84%（可用约 10G）。旧服务器脚本备份在源站 `.tmp/backup.sh.pre-hybrid-20261210`。
- **COS 热前缀对象保留作回滚源，删除需用户批准**（未删）。

## 5. 陷阱清单（实测踩过）

- 腾讯 443 SNI 拦截（见 §1）；阿里系统 python3=3.6 跑不了新脚本（在腾讯跑）。
- 工作站：IPv6 出站坏（httpx 需 `local_address="0.0.0.0"`）；Qoder 代理 env 的 `NO_PROXY=[::1]` 会让 httpx 崩（清 proxy env 跑）；CF/代理对大 body 卡顿 → 直连边缘口或 SSH 隧道。
- 长时后台任务显式 `timeout`（默认 600s 会杀隧道/长任务）；隧道加 `ServerAliveInterval=30`。
- NAS `publicaccess` 不在 fstab，autofs 会过期：`sudo mount -t cifs //192.168.31.99/publicaccess /mnt/publicaccess -o credentials=/etc/cifs-credentials,vers=3.0,uid=1000,gid=1000,iocharset=utf8,nounix`。
- `/tmp` 会被清理（测试图/隧道脚本别放久）；zsh 下 URL 带 `?` 要引号。
- nginx `client_max_body_size`：docker 25m / 两层 host vhost 60m；>25MB 原图走 docker 直连隧道绕过。
- 容器内跑仓库 scripts：镜像不含 scripts/，用 `docker exec -i -e SAKURA_BACKEND_DIR=/app … python - < scripts/xxx.py`。

## 6. 本次会话工作清单（2026-11-27 → 12-09）

1. NAS 归档两轮选片上传 **1318 张**（拼图粗筛法：16 张网格 VLM 挑 4 → 单图精筛起标题；人像纳入但 sensitive 隐藏）；**877 张待人工终判**（/admin/photos 批量）。
2. 后台照片库页 /admin/photos、聚类策展 /admin/clusters（KMeans + agent 提案→草稿专题）、向量化以图搜图（百炼 multimodal-embedding-v1，PG bytea+numpy 余弦）。
3. 人像三级隐私：匿名不可见 / 登录脱敏 / 白名单原图（users.sensitive_access）。
4. 备案悬挂（SiteFooter `.foot-beian`）+ 备案通过后直连改造。
5. hybrid 存储 + COS→local 迁移（19189 热对象）+ 属主/校验陷阱修复。
6. 分层架构落地（阿里边缘+腾讯源站）、证书中继、真实 IP 链、tunnel 观察期满回收。
7. 生产 bug 修复：COS multipart botocore checksums、审核竞态 StaleDataError、DJI EXIF NaN、宝塔上游 h2 404。
8. 阿里云机清理 ~10.3G（未用镜像/构建缓存/journal，用户批准）；/www/backup 不动。
9. 文档：AGENTS.md、docs/DEPLOY_2C4G.md §18 定稿、§15.3/15.9 标历史；记忆同步。
10. 2026-12-10：hybrid 备份与磁盘修复；本地 uv/Python 3.12 环境落地，最终后端 459 passed、前端 vue-tsc/生产构建/搜索测试通过；真实 PG 空库迁移与上传/审核/检索 E2E、真实百炼向量检索、Docker 全栈 readiness 均通过。

## 7. 待办 / 遗留

- [ ] 877 张待处理（/admin/photos 或 /admin/review 批量）：652 张已有 AI 结论待人工终判，225 张最新审核失败需先重跑。
- [ ] 源站 Docker 另有约 24.6G 标记可回收，但机器承载多个项目；必须逐项目盘点，不能直接全量 prune。
- [ ] 2026-12-10 `npm ci` 报告 15 个依赖漏洞（3 moderate / 12 high）；需单独审阅依赖树与升级兼容性，本次未运行可能造成破坏的 `npm audit fix`。
- [ ] COS 热前缀对象删除（需用户批准；现保留作回滚源）。
- [ ] 腾讯云接入备案 → 切回腾讯 443（可选）。
- [ ] `gh auth refresh -s workflow` → push workflow 启用自动 CD（可选）。
- [ ] 阿里云 1G 与 xzc 共存：监控 swap；勿在阿里加重活。

## 8. 新机恢复步骤

1. 解档到目标目录；`ssh/` 内密钥放 `~/.ssh/` chmod 600，config 合并（wpp-server 条目）。
2. `gh/hosts.yml` 放 `~/.config/gh/`（或重新 gh auth login）。
3. 后端：`cd backend && uv venv --python 3.12 .venv && uv pip install --python .venv -r requirements-dev.txt`；前端：`cd frontend && npm ci`（归档不含 node_modules/.venv，可再生）。
4. 本地开发：`backend/.env` 已在归档；SQLite 首次启动自动建表（不要对全新 SQLite 跑历史 Alembic 全量迁移）；`uvicorn app.main:app --reload`。PostgreSQL / 生产仍执行 `alembic upgrade head`。
5. 生产操作按 §3 runbook；服务器侧无需重建（compose/证书/vhost 均在服务器上）。
6. 记忆文件在归档 `memory/`（Qoder 项目记忆 md），按需导入新机记忆目录。