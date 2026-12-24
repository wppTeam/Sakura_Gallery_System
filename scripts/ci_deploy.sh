#!/usr/bin/env bash
# 服务器侧 CD 部署：从 ACR pull 指定 tag → 打本地 latest 标签 → compose up。
# 由 .github/workflows/deploy.yml 经 SSH 调用：TAG/ACR_USER 走环境变量，密码仅在需要时走 stdin。
# 回滚 = workflow_dispatch 传旧 sha。compose 镜像名保持本地 latest，与 scp 发版流兼容。
set -euo pipefail

REGISTRY="crpi-fcic11vc8fp171hc.cn-heyuan.personal.cr.aliyuncs.com"
NS="sakurabuct"
DEPLOY_DIR="$HOME/sakura-gallery/deploy"
TAG="${TAG:?TAG required}"
ACR_USER="${ACR_USER:?ACR_USER required}"

pull_image() {
  local repo="$1"
  if docker pull "$REGISTRY/$NS/$repo:$TAG"; then
    return 0
  fi
  echo "registry authentication required; refreshing login" >&2
  if [ -z "${ACR_PASS:-}" ]; then read -r ACR_PASS; fi
  : "${ACR_PASS:?ACR_PASS must be non-empty when registry login is required}"
  printf '%s' "$ACR_PASS" | docker login "$REGISTRY" --username "$ACR_USER" --password-stdin
  docker pull "$REGISTRY/$NS/$repo:$TAG"
}

for repo in sakura-gallery-backend sakura-gallery-frontend; do
  pull_image "$repo"
  docker tag "$REGISTRY/$NS/$repo:$TAG" "$repo:latest"
done

cd "$DEPLOY_DIR"
docker compose -f docker-compose.prod.yml -f docker-compose.server.yml \
  --env-file .env.prod up -d --no-build backend nginx

for spec in backend:backend frontend:nginx; do
  service="${spec%%:*}"
  container="${spec##*:}"
  expected=$(docker image inspect "$REGISTRY/$NS/sakura-gallery-$service:$TAG" --format '{{.Id}}')
  actual=$(docker inspect "sakura-prod-$container" --format '{{.Image}}')
  if [ "$expected" != "$actual" ]; then
    echo "deployment image mismatch: $service expected=$expected actual=$actual" >&2
    exit 1
  fi
done

ready_body=""
for attempt in $(seq 1 25); do
  ready_body="$(curl -sf --max-time 10 http://127.0.0.1:18080/health/ready 2>/dev/null || true)"
  if printf '%s' "$ready_body" | grep -Eq '"status"[[:space:]]*:[[:space:]]*"ready"' \
    && printf '%s' "$ready_body" | grep -Eq '"database"[[:space:]]*:[[:space:]]*true'; then
    break
  fi
  sleep 2
done
if ! printf '%s' "$ready_body" | grep -Eq '"status"[[:space:]]*:[[:space:]]*"ready"' \
  || ! printf '%s' "$ready_body" | grep -Eq '"database"[[:space:]]*:[[:space:]]*true'; then
  echo "readiness check failed after retries: body=${ready_body:-<empty>}" >&2
  exit 1
fi
echo "deployed tag=$TAG"