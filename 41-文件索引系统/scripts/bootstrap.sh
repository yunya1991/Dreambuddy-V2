#!/usr/bin/env bash
# bootstrap.sh — 41 文件索引系统环境自举（可重复执行，幂等）
#
# 为什么需要它：fis 库、psycopg_pool、语料索引这三件事此前都是手工完成，
# 换机器或换云端环境时检索会静默降级成 text_search_unavailable（找不到原因）。
#
# 用法:
#   ./scripts/bootstrap.sh                  # 依赖 + 建库 + schema + 语料硬链接（不重建索引）
#   ./scripts/bootstrap.sh --reindex        # 额外重建语料倒排索引（55,999 chunks 约 150s）
#   ./scripts/bootstrap.sh --vectors        # 额外建/续建 L3 向量索引（bge-small/CPU 约 20 分钟）
#   ./scripts/bootstrap.sh --daemon         # 额外拉起 L3 常驻桥接（模型只加载一次，查询 ~0.3s）
#   ./scripts/bootstrap.sh --reindex --vectors
#
# 连接参数走 FIS_PG_* 环境变量（config/database.yaml 里的 ${FIS_PG_*}）；
# 本机 PG 为 trust 认证时无需设置密码。
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_PY="$ROOT/.venv/bin/python"
CORPUS_DIR="$ROOT/corpus"
NEWSFLASH="$ROOT/../29-事件驱动策略系统/ml_data/newsflash_refresh_365d.jsonl"
DB_NAME="${FIS_PG_DB:-fis}"
DB_HOST="${FIS_PG_HOST:-127.0.0.1}"
DB_PORT="${FIS_PG_PORT:-5432}"
DB_USER="${FIS_PG_USER:-dreambuddy}"
VECTOR_SOCK="${FIS_VECTOR_SOCK:-/tmp/fis_vector_bridge.sock}"
REINDEX=0
VECTORS=0
DAEMON=0
for arg in "$@"; do
  case "$arg" in
    --reindex) REINDEX=1 ;;
    --vectors) VECTORS=1 ;;
    --daemon) DAEMON=1 ;;
  esac
done

step() { printf '\n[%s] %s\n' "$1" "$2"; }
fail() { printf '  ✗ %s\n' "$1"; FAILED=1; }
FAILED=0

step 1 "Python 依赖（41 私有 venv）"
if [[ ! -x "$VENV_PY" ]]; then
  python3 -m venv "$ROOT/.venv" && echo "  已创建 .venv"
fi
"$VENV_PY" -m pip install -q -r "$ROOT/requirements.txt" \
  && echo "  ✓ requirements 已安装" || fail "pip install 失败"
"$VENV_PY" -c "import jieba, psycopg_pool" >/dev/null 2>&1 \
  && echo "  ✓ jieba / psycopg_pool 可导入" || fail "依赖仍不可导入"

step 2 "PostgreSQL 连通性（${DB_HOST}:${DB_PORT}）"
if psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d postgres -tAc 'select 1' >/dev/null 2>&1; then
  echo "  ✓ 可连接"
else
  fail "无法连接（检查 PG 是否启动 / FIS_PG_* 环境变量）"
fi

step 3 "fis 库与 schema"
if [[ $FAILED -eq 0 ]]; then
  if psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d postgres -tAc \
      "select 1 from pg_database where datname='$DB_NAME'" | grep -q 1; then
    echo "  ✓ 库 $DB_NAME 已存在"
  else
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d postgres \
      -c "CREATE DATABASE $DB_NAME" >/dev/null && echo "  ✓ 已创建库 $DB_NAME"
  fi
  psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -q -f "$ROOT/config/schema.sql" \
    && echo "  ✓ schema 已应用（幂等）" || fail "schema 应用失败"
fi

step 4 "检索语料"
mkdir -p "$CORPUS_DIR"
if [[ -f "$NEWSFLASH" ]]; then
  ln -f "$NEWSFLASH" "$CORPUS_DIR/newsflash_refresh_365d.jsonl" 2>/dev/null
  echo "  ✓ 新闻语料已硬链接（同 inode，不重复占空间）"
else
  fail "未找到 $NEWSFLASH"
fi

if [[ $REINDEX -eq 1 && $FAILED -eq 0 ]]; then
  step 5 "重建索引（FIS_MAX_FILE_MB=64）"
  FIS_MAX_FILE_MB=64 FIS_ROOT="$CORPUS_DIR" "$VENV_PY" -c "
import sys
sys.path.insert(0, '$ROOT')
from api.search_api import SearchAPI
print(' ', SearchAPI(root='$CORPUS_DIR').rebuild())
"
fi

if [[ $VECTORS -eq 1 && $FAILED -eq 0 ]]; then
  step 6 "L3 向量索引（bge-small / CPU，55,999 条约 20 分钟）"
  ( cd "$ROOT" && FIS_EMBED_DEVICE=cpu "$VENV_PY" scripts/build_vector_index.py --batch 512 ) \
    || fail "向量索引失败"
fi

step 7 "L3 常驻桥接（可选）"
if [[ $DAEMON -eq 1 && $FAILED -eq 0 ]]; then
  if [[ -S "$VECTOR_SOCK" ]] && printf '{"query":"warmup","top_k":1}\n' \
      | "$VENV_PY" -c "
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(3)
try:
    s.connect('$VECTOR_SOCK')
    s.sendall(sys.stdin.read().encode())
    sys.exit(0 if s.recv(65536) else 1)
except Exception:
    sys.exit(1)
" >/dev/null 2>&1; then
    echo "  ✓ 已在运行（$VECTOR_SOCK）"
  else
    # 查询耗时 13s→0.3s 的关键：模型/向量矩阵只加载一次
    ( cd "$ROOT" && FIS_EMBED_DEVICE=cpu nohup "$VENV_PY" scripts/vector_bridge.py --daemon \
        >/tmp/fis_vb.log 2>&1 & ) || fail "常驻桥接启动失败"
    for _ in $(seq 1 30); do [[ -S "$VECTOR_SOCK" ]] && break; sleep 1; done
    echo "  ✓ 已启动（日志 /tmp/fis_vb.log）"
  fi
fi

step 8 "冒烟检索"
printf '{"action":"search","query":"CPI 通胀","top_k":1}' | FIS_ROOT="$CORPUS_DIR" "$VENV_PY" "$ROOT/scripts/search_cli.py" 2>/dev/null \  | "$VENV_PY" -c "
import json, sys
d = json.load(sys.stdin)
hits = d.get('hits') or []
print('  ✓ 命中 %d 条（total=%s, %sms）' % (len(hits), d.get('total'), d.get('took_ms')))
if hits:
    print('   ', str(hits[0].get('snippet'))[:80])
" || fail "检索冒烟失败"

printf '\n'
if [[ $FAILED -eq 0 ]]; then
  echo "bootstrap 完成。重建索引请加 --reindex。"
else
  echo "bootstrap 有失败项，见上方 ✗。"
fi
exit $FAILED
