# Contributing to 视觉百花 · Sakura Gallery

感谢你有兴趣参与 **视觉百花 Sakura Gallery** 的共建！无论是改进前端樱花美学体验、增强 AI 视觉检索/创作 Agent，还是将这套平台适配到你自己的高校校园，都非常欢迎。

## 开发原则与红线

在提交 PR 之前，请先了解 [AGENTS.md](AGENTS.md) 中的核心约定：

1. **零凭据入库**：严禁提交任何服务器 IP、SSH 账号、密码、数据库密钥、对象存储密钥或 AI API Key。
2. **隐私白名单**：公开接口绝对不能返回学号（`student_id`）、真实姓名（`full_name`）、原始 GPS 信息或完整 EXIF。
3. **保留原始画幅**：摄影与插画卡片一律保留原始宽高比，不强制裁切作者构图。
4. **AIGC 合规**：AI 生成与二创作品必须携带显式角标、下载 XMP 隐式标识，并严格遵守源作品的 CC 协议（包括 `CC-BY-SA-4.0` 相同方式共享继承）与人像敏感禁令。
5. **轻量友好**：保持生产部署在单机 `2c4g` 上顺畅运行，不引入重型深度学习本地依赖（如 `torch` / `opencv`）。

## 适配其他高校（Campus Config）

视觉百花默认内置了北京化工大学（BUCT）的校区、建筑地标、花信、季节与校园邮箱域名配置，位于：

- `backend/app/config/campus.default.json`

其他高校无需修改源码即可快速定制自己的校园画廊：

1. 复制 `backend/app/config/campus.default.json` 为自定义 JSON 文件（例如 `/etc/sakura/campus.json`）。
2. 修改 `site_name`、`university_name`、`campuses`、`campus_email_domains`、`landmarks`（可填真实地标几何锚点，供 AI 创作工坊精准还原校园建筑）、`art_styles` 与 `blooms`。
3. 启动后端时配置环境变量 `CAMPUS_CONFIG_PATH=/etc/sakura/campus.json`。
4. 通过 `GET /api/v1/open/campus-config` 与 `GET /api/v1/aigc/studio-presets` 即可验证配置生效。

## 本地运行与测试

首次参与可先运行 [v2.0 本地演示](README.md#demo)。用程序插画复现问题，无需上传真实照片。使用 Compose 适配本校时请按[挂载示例](README.md#campus)配置容器内路径。

### 后端（Python 3.12 + uv）

```bash
cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

### 前端（Node 22 + Vue 3 + Vite）

```bash
cd frontend
npm ci
npm run test:search
npm run test:admin-media
npm run test:upload
npm run test:core
npm run test:perf-ux
npm run test:share
npm run build
```

## 提交规范

- 推荐采用简洁清晰的英文/中英混合命令式 Commit Message，如：`feat(studio): add campus landmark recipe deck`、`fix(search): handle empty visual palette fallback`。
- 每个功能或修复请附带最小可验证测试（后端 pytest 或前端 unit/build 验证），并确保 GitHub Actions 的 `CI` 与 `Gitleaks` 全部通过。
