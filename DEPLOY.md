# 视觉百花 Sakura Gallery — 部署入口

当前生产环境采用 **Docker Compose + 阿里云边缘 + 腾讯源站 + 混合存储**。旧版裸机 / systemd 部署流程已不再使用，请勿与当前流程混用。

## 文档入口

- **部署、备份、恢复与排障**：[`docs/DEPLOY_2C4G.md`](docs/DEPLOY_2C4G.md)
  - 新环境或通用 Compose 部署见 §1–§14。
  - 当前分层架构、hybrid 存储与手动发版以 §18 为准。
  - §15 的 Cloudflare Tunnel / 边缘缓存等段落是历史记录，不是当前操作步骤。
- **生产交接与当前 runbook**：本地未跟踪的 `HANDOFF.md`（若存在）
  - 包含现有服务器的交接位置、发版/回滚顺序和已知遗留事项。
  - 该文件只供本地运维交接使用，不应提交包含凭据或内部地址的版本。
- **开发约定**：[`AGENTS.md`](AGENTS.md)
- **本地开发**：[`README.md`](README.md#快速开始)

## 当前操作原则

1. 后端镜像在本机构建并推送 ACR，源站通过 `scripts/ci_deploy.sh` 更新；前端 `dist` 还需同步到阿里云边缘。
2. 修改 `deploy/` 后，应同步服务器侧对应文件；镜像不会自动更新宿主机的 Compose、备份脚本或 vhost。
3. 发版后运行 `python3 scripts/post_deploy_check.py`，失败时不得视为发版完成。
4. 数据库每日执行本地 dump，并在 `s3` / `hybrid` 模式下自动上传 COS `backups/`；hybrid 模式不得每日重复打包本地热媒体。
5. 凭据只放未跟踪的环境文件或密码管理器，不写入本文档、仓库或日志。
