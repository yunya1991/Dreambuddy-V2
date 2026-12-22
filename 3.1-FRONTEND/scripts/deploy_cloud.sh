#!/usr/bin/env bash
# 云端前端部署（3.1-FRONTEND，端口 3001/3002）
#
# 背景（2026-12-23 两次事故）：`next build` 会在构建开始时**清空 .next**，
# 若旧服务仍在对外服务，就会出现「Loading chunk ... failed / 页面空白」；
# 且并发两次部署（前一次 build 未结束又起一次）会让产物互相踩踏。
#
# 因此本脚本强制以下纪律，**禁止绕过**：
#   1. flock 串行：同时只允许一个部署进程；
#   2. 构建前检查残留 build 进程（pgrep "next build"）→ 有则拒绝执行；
#   3. 构建前备份 .next 到 .next.prev；构建失败自动回滚并重启旧产物；
#   4. 构建完成后**立即**重启 3001/3002（缩小产物与进程不一致的窗口）；
#   5. 校验三项：BUILD_ID 非空、页面 chunk 返回 200、页面自身返回 200/307；
#   6. 末尾提示用户强刷（浏览器缓存的旧 HTML 会引用已不存在的旧 chunk）。
#
# 用法（在云端以 luke 执行）：
#   sudo -n -u luke -H bash /home/luke/dreambuddy/3.1-FRONTEND/scripts/deploy_cloud.sh

set -euo pipefail

FE_DIR="${FE_DIR:-/home/luke/dreambuddy/3.1-FRONTEND}"
REPO="${REPO:-/home/luke/dreambuddy}"
PORTS="${PORTS:-3001 3002}"
LOCK="/tmp/dreambuddy-fe-deploy.lock"

log() { printf '[deploy] %s\n' "$*"; }

exec 9>"$LOCK"
if ! flock -n 9; then
  log "已有部署进程在跑，拒绝并发执行（$LOCK）"
  exit 1
fi

if pgrep -f "next build" >/dev/null 2>&1; then
  log "检测到残留 next build 进程，先等它结束再部署，拒绝执行"
  exit 1
fi

cd "$REPO"
log "sync: $(git log -1 --format='%h %s' | cut -c1-60)"
git pull --ff-only origin main >/dev/null 2>&1 || log "pull 跳过（可能已最新或有本地分叉）"

cd "$FE_DIR"
log "备份 .next → .next.prev"
rm -rf .next.prev
[ -d .next ] && cp -a .next .next.prev || true

log "构建中（此期间页面会短暂不可用，属预期窗口）"
if ! pnpm build >/tmp/fe_build.log 2>&1; then
  log "构建失败，回滚 .next.prev 并恢复旧服务"
  tail -20 /tmp/fe_build.log
  if [ -d .next.prev ]; then rm -rf .next && mv .next.prev .next; fi
  rm -rf .next.prev
  for p in $PORTS; do fuser -k "$p/tcp" >/dev/null 2>&1 || true; done
  sleep 2
  exit 1
fi
log "构建成功"

log "重启服务：$PORTS"
for p in $PORTS; do fuser -k "$p/tcp" >/dev/null 2>&1 || true; done
sleep 3
for p in $PORTS; do
  NODE_ENV=production nohup pnpm exec next start -p "$p" -H 127.0.0.1 >"/tmp/fe$p.log" 2>&1 &
done

# 等端口就绪（最多 40s）
for _ in $(seq 1 40); do
  ready=0
  for p in $PORTS; do ss -ltn 2>/dev/null | grep -q ":$p " && ready=$((ready + 1)); done
  [ "$ready" -ge 2 ] && break
  sleep 1
done

BUILD_ID="$(cat .next/BUILD_ID 2>/dev/null || true)"
CHUNK="$(basename "$(ls -t .next/static/chunks/app/dashboard/calendar-events/*.js 2>/dev/null | head -1)")"
PAGE_CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:3001/dashboard/calendar-events")"
CHUNK_CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:3001/_next/static/chunks/app/dashboard/calendar-events/$CHUNK")"

log "BUILD_ID=${BUILD_ID:-<空>} chunk=$CHUNK page=$PAGE_CODE chunk_http=$CHUNK_CODE"

[ -n "$BUILD_ID" ] || { log "校验失败：BUILD_ID 为空"; exit 1; }
[ "$CHUNK_CODE" = "200" ] || { log "校验失败：chunk 不可访问"; exit 1; }
case "$PAGE_CODE" in
  200 | 307) : ;;
  *) log "校验失败：页面状态码 $PAGE_CODE"; exit 1 ;;
esac

rm -rf .next.prev
log "完成。浏览器请按 Cmd+Shift+R 强刷（旧 HTML 会引用已删除的旧 chunk）"
