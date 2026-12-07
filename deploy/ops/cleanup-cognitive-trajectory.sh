#!/bin/bash
# 云端 cognitive_memory.db 轨迹清理脚本。
#
# 背景：本地已清（317,879→5,543 条），但 08-local-mirror.sh 每 10 分钟下行
# 合并会把云端快照里的轨迹重新灌回本地（已删除的 id 按快照原样回插）。
# 必须先在云端清掉源头。
#
# 用法：
#   1. ssh dreambuddy-remote
#   2. cd /home/luke/dreambuddy && git pull --ff-only origin main   # 先同步代码
#   3. sudo -n -u luke -H bash deploy/ops/cleanup-cognitive-trajectory.sh
#
# 注：写入口在云端属主 luke，所有文件操作经 sudo -u luke。
set -euo pipefail

DB_ROOT="/home/luke/dreambuddy/4-MEMORY/data"
DB="${DB_ROOT}/cognitive_memory.db"
BACKUP_DIR="${DB_ROOT}/backups"
REBUILD_SCRIPT="/tmp/rebuild_cognitive_db.py"

echo "=== $(date '+%Y-%m-%d %H:%M:%S') cloud cognitive cleanup start ==="

# ── 0) 前置检查 ──
[ -f "$DB" ] || { echo "ERR: $DB not found"; exit 1; }
mkdir -p "$BACKUP_DIR"

# ── 1) 备份（硬约束：写前必须 .backup）──
TS=$(date +%Y%m%d_%H%M%S)
BACKUP="${BACKUP_DIR}/cognitive_memory.pre_purge.${TS}.db"
echo "[1/5] backup → $BACKUP"
sqlite3 "$DB" ".backup '${BACKUP}'"
ls -lh "$BACKUP" | awk '{print "  size:", $5}'

# ── 2) 写重建脚本（与本地方案一致，vec0 逐行 DELETE 不可行）──
cat > "$REBUILD_SCRIPT" <<'PY'
"""重建 cognitive_memory.db：排除轨迹来源，重建 vec 索引，原地替换。"""
import hashlib, json, os, sqlite3, time, sqlite_vec

ROOT = "/home/luke/dreambuddy/4-MEMORY/data"
OLD  = os.path.join(ROOT, "cognitive_memory.db")
NEW  = "/tmp/cognitive_rebuild.cloud.db"
TRAJ = ("rag-bridge", "l0.scheduler", "l1_router")

MEM_COLS = [
    "id","content","vector","quality_level","confidence","tags","memory_type",
    "source","created_at","updated_at","verify_count","level","known_gaps",
    "observations","external_id","access_count","last_used_at","subclass",
    "form","source_anchor","verify_state",
]

if os.path.exists(NEW): os.remove(NEW)
old = sqlite3.connect(OLD, timeout=120); old.row_factory = sqlite3.Row
old.execute("PRAGMA busy_timeout=120000")
new = sqlite3.connect(NEW)
new.enable_load_extension(True); sqlite_vec.load(new); new.enable_load_extension(False)
new.execute("PRAGMA journal_mode=WAL")

for name in ("memories","meta","distill_stats","memory_pointers"):
    row = old.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone()
    if row and row[0]: new.execute(row[0])
new.execute("CREATE VIRTUAL TABLE vec_memories USING vec0(embedding float[512], memory_id text, quality text)")
new.commit()

where = f"source IS NULL OR source NOT IN ({','.join('?'*len(TRAJ))})"
rows = old.execute(f"SELECT {','.join(MEM_COLS)} FROM memories WHERE {where}", TRAJ).fetchall()
new.executemany(f"INSERT INTO memories ({','.join(MEM_COLS)}) VALUES ({','.join('?'*len(MEM_COLS))})", [tuple(r) for r in rows])
print(f"memories_copied={len(rows)}")

for name in ("meta","distill_stats","memory_pointers"):
    cols = [r[1] for r in old.execute(f"PRAGMA table_info({name})")]
    data = old.execute(f"SELECT {','.join(cols)} FROM {name}").fetchall()
    if data: new.executemany(f"INSERT INTO {name} ({','.join(cols)}) VALUES ({','.join('?'*len(cols))})", [tuple(r) for r in data])

t0 = time.time()
vec_rows = [r for r in old.execute(
    f"SELECT id, vector, quality_level FROM memories WHERE ({where}) AND vector IS NOT NULL", TRAJ
).fetchall() if len(r["vector"]) == 512*4]
skip_dim = old.execute(f"SELECT COUNT(*) FROM memories WHERE ({where}) AND vector IS NOT NULL AND length(vector)!=2048", TRAJ).fetchone()[0]
for r in vec_rows:
    new.execute("INSERT OR REPLACE INTO vec_memories(rowid,embedding,memory_id,quality) VALUES (?,?,?,?)",
                [int(hashlib.md5(r["id"].encode()).hexdigest()[:12],16), r["vector"], r["id"], r["quality_level"]])
new.commit()
print(f"vec_rebuilt={len(vec_rows)} skip_dim={skip_dim} elapsed={time.time()-t0:.1f}s")

for row in old.execute("SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL AND name NOT LIKE 'sqlite_%'"):
    try: new.execute(row[0])
    except sqlite3.Error as e: print("index_warn:", e)
new.commit()

integrity = new.execute("PRAGMA integrity_check").fetchone()[0]
counts = {
    "memories": new.execute("SELECT COUNT(*) FROM memories").fetchone()[0],
    "vec": new.execute("SELECT COUNT(*) FROM vec_memories").fetchone()[0],
    "traj_left": new.execute(f"SELECT COUNT(*) FROM memories WHERE source IN ({','.join('?'*len(TRAJ))})", TRAJ).fetchone()[0],
    "integrity": integrity,
}
print(json.dumps(counts, ensure_ascii=False))

old.close(); new.close()

if integrity == "ok" and counts["traj_left"] == 0:
    src = sqlite3.connect(NEW, timeout=120)
    dst = sqlite3.connect(OLD, timeout=300)
    dst.execute("PRAGMA busy_timeout=300000")
    t0 = time.time(); src.backup(dst); dst.close(); src.close()
    print(f"swap_done elapsed={time.time()-t0:.1f}s")
else:
    print("SKIP_SWAP: precheck_failed")
PY
chmod +x "$REBUILD_SCRIPT"
echo "[2/5] rebuild script written"

# ── 3) 执行重建（luke 属主，因为 DB 属主是 luke）──
echo "[3/5] running rebuild as luke"
sudo -n -u luke -H python3 "$REBUILD_SCRIPT"
RC=$?
[ $RC -eq 0 ] || { echo "ERR: rebuild rc=$RC"; exit $RC; }

# ── 4) VACUUM 回收空间 ──
echo "[4/5] VACUUM"
sudo -n -u luke -H python3 - <<'PY'
import sqlite3, sqlite_vec, os
db = "/home/luke/dreambuddy/4-MEMORY/data/cognitive_memory.db"
con = sqlite3.connect(db, timeout=300)
con.enable_load_extension(True); sqlite_vec.load(con); con.enable_load_extension(False)
con.execute("PRAGMA busy_timeout=300000")
con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
con.execute("VACUUM")
con.execute("PRAGMA integrity_check")
con.commit(); con.close()
print("size_mb", round(os.path.getsize(db)/1024/1024,1))
PY

# ── 5) 最终验证 ──
echo "[5/5] final verify"
sudo -n -u luke -H sqlite3 "$DB" "
  SELECT 'memories', COUNT(*) FROM memories
  UNION ALL SELECT 'vec', COUNT(*) FROM vec_memories
  UNION ALL SELECT 'traj_left', COUNT(*) FROM memories WHERE source IN ('rag-bridge','l0.scheduler','l1_router');
"

rm -f "$REBUILD_SCRIPT"
echo "=== $(date '+%Y-%m-%d %H:%M:%S') done ==="
echo "备份: $BACKUP（确认无误后可删）"
echo "⚠️  若云端有认知 MCP 进程，请同步重启以加载新库。"
