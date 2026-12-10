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

# 1) 每日运行时数据快照：保留最新 N 份
DAILY_DIR=/home/luke/runtime-data-backup/daily
if [ -d "$DAILY_DIR" ]; then
    cd "$DAILY_DIR" || exit 1
    ls -1dt */ 2>/dev/null | tail -n +$((KEEP_DAILY + 1)) | while read -r d; do
        echo "  rm daily/$d"
        rm -rf -- "$d"
    done
fi

# 2) DAL 每日 core dump：保留最新 N 份（含 sha256）
CORE_DIR=/home/luke/dreambuddy/19-数据访问层/data/backups
if [ -d "$CORE_DIR" ]; then
    cd "$CORE_DIR" || exit 1
    ls -1t dreambuddy_core[-_]*.db 2>/dev/null | tail -n +$((KEEP_CORE_DUMPS + 1)) | while read -r f; do
        echo "  rm core/$f"
        rm -f -- "$f" "$f.sha256"
    done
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
    # 宏观回填(backfill_macro_surprise)写前全量备份产生 dreambuddy_core.db.<ts>.bak，
    # 与 dal-backup 的 VACUUM dump 重复；此前后缀不在本脚本 glob 内，每日净增 ~19G 且
    # 永不轮转（2026-12-07 HostDiskWillFillIn24h 根因）。统一收口，只留最新 KEEP_CORE_DUMPS 份。
    ls -1t dreambuddy_core.db.*.bak 2>/dev/null | tail -n +$((KEEP_CORE_DUMPS + 1)) | while read -r f; do
        echo "  rm core-bak/$f"
        rm -f -- "$f"
    done
    # 手工写前备份 dreambuddy_core.pre-*.db 与 dal-backup dump 重复且不在上方 glob 内
    # （2026-12-10 实测单份 19.9G 滞留），与 core dump 共用保留策略。
    ls -1t dreambuddy_core.pre-*.db 2>/dev/null | tail -n +$((KEEP_CORE_DUMPS + 1)) | while read -r f; do
        echo "  rm core-pre/$f"
        rm -f -- "$f"
    done
fi

# 3) 前端构建备份：只保留最新 N 个 next-* 可回滚构建
BUILD_DIR=/home/luke/deploy-backups
if [ -d "$BUILD_DIR" ]; then
    cd "$BUILD_DIR" || exit 1
    ls -1dt next-* 2>/dev/null | tail -n +$((KEEP_NEXT_BUILDS + 1)) | while read -r d; do
        echo "  rm build/$d"
        rm -rf -- "$d"
    done
fi

# 4) 清理被中断的临时快照副本（>2 小时且无进程占用；正常一轮仅数秒，超过即残留）
SNAP_DIR=/home/luke/sync-snapshots
if [ -d "$SNAP_DIR" ]; then
    find "$SNAP_DIR" -maxdepth 1 \( -name '*.tmp*' -o -name '*.db.new' \) -mmin +120 2>/dev/null | while read -r f; do
        if ! fuser -s "$f" 2>/dev/null; then
            echo "  rm snapshot/$f"
            rm -f -- "$f"
        fi
    done
fi

# 5) 压缩 systemd 日志
journalctl --vacuum-size="$JOURNAL_MAX" >/dev/null 2>&1 || true

echo "[$(date '+%F %T')] done: $(df -h / | awk 'NR==2 {print $3" used, "$4" avail, "$5}')"
