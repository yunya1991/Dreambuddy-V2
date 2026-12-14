#!/bin/bash
# 云端备份轮转：只保留有价值的近期备份，防止根分区被历史产物堆满。
# 幂等，可重复执行；由 dreambuddy-backup-retention.timer 每天调用。
set -u

KEEP_DAILY=1
# 只保留最新 1 份未压缩 dump：仓库外已有 sync-snapshots/dreambuddy_core.db 硬链接
# 指向同一 inode（git clean 删不到），单份 + 硬链已满足回滚兜底。
KEEP_CORE_DUMPS=1
KEEP_COGNITIVE_DUMPS=1
KEEP_NEXT_BUILDS=2
JOURNAL_MAX=200M

echo "[$(date '+%F %T')] backup retention start"

# 测试可通过环境变量隔离目录；生产默认值保持云端路径不变。
DAILY_DIR=${DAILY_DIR:-/home/luke/runtime-data-backup/daily}
if [ -d "$DAILY_DIR" ]; then
    cd "$DAILY_DIR" || exit 1
    ls -1dt */ 2>/dev/null | tail -n +$((KEEP_DAILY + 1)) | while read -r d; do
        echo "  rm daily/$d"
        rm -rf -- "$d"
    done
fi

# 2) DAL core dump：标准 daily / .bak / pre-* 共用 N 个保留名额（含 sha256）。
# 最新标准 daily 必须保留：snapshot_dbs.sh 只识别 dreambuddy_core[-_]*.db，并把它
# 硬链接到 sync-snapshots。即使一次性 .bak/pre-* 的 mtime 更新，也不能挤掉这个锚点。
CORE_DIR=${CORE_DIR:-/home/luke/dreambuddy/19-数据访问层/data/backups}
if [ -d "$CORE_DIR" ]; then
    cd "$CORE_DIR" || exit 1
    anchor=$(ls -1t dreambuddy_core[-_]*.db 2>/dev/null | head -n 1 || true)
    extra_slots=$KEEP_CORE_DUMPS
    if [ -n "$anchor" ]; then
        extra_slots=$((KEEP_CORE_DUMPS - 1))
    fi
    if [ "$extra_slots" -lt 0 ]; then
        extra_slots=0
    fi
    kept=0
    while IFS= read -r f; do
        [ -n "$f" ] || continue
        if [ -n "$anchor" ] && [ "$f" = "$anchor" ]; then
            continue
        fi
        if [ "$kept" -lt "$extra_slots" ]; then
            kept=$((kept + 1))
            continue
        fi
        # 活跃 sqlite 句柄可能仍指向该 inode；宁可本轮少删，也不破坏在用快照。
        if command -v fuser >/dev/null 2>&1 && fuser -s "$f" 2>/dev/null; then
            echo "  skip core-in-use/$f"
            continue
        fi
        echo "  rm core/$f"
        rm -f -- "$f" "$f.sha256"
    done < <(ls -1t dreambuddy_core[-_]*.db dreambuddy_core.db.*.bak dreambuddy_core.pre-*.db 2>/dev/null)
    # 备份失败残留的 .tmp / .tmp-journal（>1 天且无进程占用），否则会永久滞留
    find . -maxdepth 1 -name 'dreambuddy_core_*.db.tmp*' -mtime +1 2>/dev/null | while read -r f; do
        if ! fuser -s "$f" 2>/dev/null; then
            echo "  rm core-tmp/$f"
            rm -f -- "$f"
        fi
    done
    # 认知库一次性 pre-* 备份：只保留最新 N 份
    ls -1t cognitive_memory*.db 2>/dev/null | tail -n +$((KEEP_COGNITIVE_DUMPS + 1)) | while read -r f; do
        echo "  rm cognitive/$f"
        rm -f -- "$f"
    done
fi

# 3) 前端构建备份：只保留最新 N 个 next-* 可回滚构建
BUILD_DIR=${BUILD_DIR:-/home/luke/deploy-backups}
if [ -d "$BUILD_DIR" ]; then
    cd "$BUILD_DIR" || exit 1
    ls -1dt next-* 2>/dev/null | tail -n +$((KEEP_NEXT_BUILDS + 1)) | while read -r d; do
        echo "  rm build/$d"
        rm -rf -- "$d"
    done
fi

# 4) 清理被中断的临时快照副本（>2 小时且无进程占用；正常一轮仅数秒，超过即残留）
SNAP_DIR=${SNAP_DIR:-/home/luke/sync-snapshots}
if [ -d "$SNAP_DIR" ]; then
    find "$SNAP_DIR" -maxdepth 1 \( -name '*.tmp*' -o -name '*.db.new' \) -mmin +120 2>/dev/null | while read -r f; do
        if ! fuser -s "$f" 2>/dev/null; then
            echo "  rm snapshot/$f"
            rm -f -- "$f"
        fi
    done
fi

# 5) 压缩 systemd 日志（隔离测试或无权限手工执行时可跳过，失败不影响文件轮转）
if [ "${JOURNAL_VACUUM:-1}" = "1" ]; then
    journalctl --vacuum-size="$JOURNAL_MAX" >/dev/null 2>&1 || true
fi

echo "[$(date '+%F %T')] done: $(df -h / | awk 'NR==2 {print $3" used, "$4" avail, "$5}')"
