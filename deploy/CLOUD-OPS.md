---
name: dreambuddy-cloud-ops
description: Connect to and operate the DreamBuddy cloud host 43.160.201.117 over SSH — deploy frontend builds, restart systemd services, verify health endpoints, and diagnose degraded APIs. Use when syncing code to cloud, deploying or restarting cloud services, or checking cloud runtime state. Do not use for local-only changes.
---

# DreamBuddy Cloud Ops — 云端连接与运维

## 一、适用与边界

触发：云端部署、云端重启、远端与云端同步、云端接口异常排查、`43.160.201.117`、`.117`、云端复验。

不触发：纯本地改动、纯文档同步、跨工作区代码修改。

边界：本 SKILL 只负责「连接 → 部署 → 重启 → 验证 → 排障」。代码改哪归哪个工作区，不在此处扩展。

## 二、连接事实（先读，避免试错）

| 项 | 值 |
|---|---|
| SSH 别名 | `dreambuddy-remote`（建议 `~/.ssh/config` 固定，主机 `43.160.201.117`） |
| SSH 用户 | `ubuntu`（有免密 sudo） |
| 仓库属主 | `luke`，仓库 `/home/luke/dreambuddy` |
| 前端目录 | `/home/luke/dreambuddy/3.1-FRONTEND`（`.next` 在此，**不在仓库根**） |
| 前端服务 | `dreambuddy-frontend@3001.service` 与 `dreambuddy-frontend@3002.service`（模板 `dreambuddy-frontend@.service`，`ExecStart=/usr/bin/pnpm exec next start -p %i -H 127.0.0.1`）；Nginx upstream `dreambuddy_next` 同时在 3001/3002 间负载均衡；不存在 `dreambuddy-frontend.service` 这个普通单元 |
| Python 解释器 | `/home/luke/venv-trading/bin/python` |
| 23 域 | `dreambuddy-entry23.service` 以实盘模式运行（无 `--dry-run`，`EVOLUTION_ENTRY23_ENABLED=on`），23→22 真实下单已于 2026-12-01 经用户确认恢复；29 事件注入 23 **已彻底移除**（不再构造 29 策略、不写影子状态），entry23 仅写独立心跳 `runtime/entry23_heartbeat.json`；50→22 实盘链保持运行，29 veto 默认生效；**动态策略参数全由 drop-in 覆盖**（unit 模板已删除硬编码 calibrated），drop-in 目录 `/etc/systemd/system/dreambuddy-entry23.service.d/`：`10-dstar.conf`(MODE=auto/MARGIN=0.15/THRESHOLD=0.50)、`10-refl-v2.conf`、`20-datacenter-pg.conf`、`30-dstar-refnorm.conf`、`30-execution-rights.conf`、`40-dstar-refmin.conf`；unit + drop-in **已仓库化**在 `deploy/systemd/`（commit `9fe6d37ff8`），部署只需 `cp deploy/systemd/*.service /etc/systemd/system/ && cp deploy/systemd/*.d/*.conf /etc/systemd/system/dreambuddy-entry23.service.d/ && systemctl daemon-reload && systemctl restart dreambuddy-entry23` |
| 前端 systemd 环境 | 仅 `COGNITIVE_PYTHON=/home/luke/venv-trading/bin/python`；**未配** `DSH_API_BASE`、`NEXT_PUBLIC_BRIDGE_URL` |
| 51 venue bridge | `okx-venue-bridge.service`，`127.0.0.1:8097`，token 在 `51-OKX CLI 系统/runtime/audit/bridge_token` |
| 备份目录 | 前端构建 `/home/luke/deploy-backups/`；DAL 库 `/home/luke/dreambuddy/19-数据访问层/data/backups/`；运行时数据 `/home/luke/runtime-data-backup/daily/`；只读快照 `/home/luke/sync-snapshots/` |
| 旧模块 | `31-分布式计算部署`、`update.sh`、PM2 流程**已过时**，不要照旧文档执行 |

权限写法固定：

```bash
ssh -o ConnectTimeout=15 -o ServerAliveInterval=5 dreambuddy-remote '<cmd>'
sudo -n -u luke git -C /home/luke/dreambuddy ...
sudo -n systemctl ...
```

## 三、连接纪律（SSH 不稳定是常态）

1. 每次都带 `-o ConnectTimeout=15 -o ServerAliveInterval=5`，并追加 `-o ControlMaster=no -o ControlPath=none`——`~/.ssh/config` 对 `dreambuddy-remote` 配了 `ControlMaster auto` 复用，复用套接字失效时会直接 `Connection closed by 43.160.201.117 port 22`（无 banner、重试无效），禁用复用后握手稳定可复现。
2. 出现登录横幅后 `Connection closed by remote host`：属间歇性，隔几秒重试同一条命令；不要改方案、不要反复循环。
3. 单条命令尽量短；循环探测 + 长输出容易断。需要多步时拆成多次调用，先探活再执行。
4. 长任务（构建）必须后台化并落日志，稍后用日志判断成败：

```bash
sudo -n -u luke bash -lc "cd /home/luke/dreambuddy/3.1-FRONTEND && setsid nohup pnpm build > /tmp/build-<sha>.log 2>&1 < /dev/null & echo started"
```

5. **禁止**用含目标字符串的 `pkill -f "pnpm build"` / `pkill -f "next build"`：`ssh` 远端 shell 自身命令行会命中，导致自杀式中断。用 `pgrep -x` 或按已记录的 PID 精确处理。
6. SSH 中途断开时，**默认远端命令未执行**。涉及 `systemctl restart` 等关键动作，必须另起一次调用核对结果，不能凭「已发送」判定成功。

## 四、标准前端部署流程

前置：本地工作树干净、只 stage 本工作区文件；`local HEAD = origin/main`。

1. 本地 commit + `git push origin main`。
2. 云端快进（不做 `reset --hard`）：

```bash
sudo -n -u luke git -C /home/luke/dreambuddy fetch origin main --quiet
sudo -n -u luke git -C /home/luke/dreambuddy merge --ff-only origin/main
sudo -n -u luke git -C /home/luke/dreambuddy rev-parse --short HEAD   # 必须等于新 SHA
```

3. 备份当前 `.next`：

```bash
sudo -n -u luke bash -lc "cd /home/luke/dreambuddy/3.1-FRONTEND && cp -a .next /home/luke/deploy-backups/next-<旧sha>-$(date +%Y%m%d)"
```

4. 后台构建（见 §三.4）。轮询日志，成功标志：`Compiled successfully` + `Route (app)`；失败标志：`Failed to compile`。同一时间只允许一个构建，发现多个 `next build` 先处理再重建，否则 `.next` 会被写坏。
5. 重启并**核对时间戳**：

```bash
sudo -n systemctl restart dreambuddy-frontend@3001.service dreambuddy-frontend@3002.service
systemctl is-active dreambuddy-frontend@3001.service dreambuddy-frontend@3002.service
systemctl show -p ActiveEnterTimestamp --value dreambuddy-frontend@3001.service dreambuddy-frontend@3002.service
cat /home/luke/dreambuddy/3.1-FRONTEND/.next/BUILD_ID
```

`ActiveEnterTimestamp` 必须晚于构建完成时间；否则就是「代码新、进程旧」，重新重启。

6. 端点复验（见 §五），通过后才算部署完成。

## 五、验证端点与预期结果

| 端点 | 预期 | 说明 |
|---|---|---|
| `/login` | 200 | 公共页可达 |
| `/dashboard/*` | 307 → `/login` | 生产 `AUTH_REQUIRED` 生效，属正常 |
| `/api/cognitive/health` | 200 healthy | 含 memories/distill 计数 |
| `/api/cognitive/recall?context=x&top_k=1` | 200，约 10–15s | 仅 GET；POST 返回 405 |
| `/api/product/entitlement` | 200 | 默认产品包 `active` |
| `/api/billing/balance` `/api/billing/usage` | 200 | 算力计费 |
| `/api/plugins` `/api/plugins/audit` | 200 | 插件与审计 |
| `/api/venue/health` `/api/venue/credentials` | 200 | 51 bridge 已启动 |
| `/api/venue/account/balance` | 409 `venue_credentials_missing` | 未配凭证时的正确 fail-closed |
| `/api/dsh/execute` | 503 `configured:false` | 未配 `DSH_API_BASE` 的设计行为 |

DSH 走 HTTP 不可用时，用 IPC 适配器证明链路：

```bash
cd /home/luke/dreambuddy/3.1-FRONTEND && /home/luke/venv-trading/bin/python scripts/dsh_adapter.py knowledge_search '{"query":"认知","top_k":2}'
```

返回 `{"ok": true, ... "degraded": false}` 即链路通；结果为空是索引数据问题，不是链路故障。

## 六、排障决策树

- **接口 503 `timeout_10000ms`**：先手工计时 `scripts/cognitive_adapter.py recall '{"context":"x","top_k":1}'`；若耗时 > 前端超时，属于超时配置问题，不是后端故障。
- **接口返回旧行为**：按 §四.5 核对进程启动时间与 BUILD_ID；不要只看 `git rev-parse`。
- **构建跑很久**：检查是否多个 `next build` 并存；确认后终止多余进程，`rm -rf .next` 再单进程重建。
- **认知后端降级**：`dsh_frontend_bridge.py` 的 `ssh-stdio` 在同机未配 `DSH_SSH_HOST` 时应降级 stdio；先验证 adapter 直连，再查 registry 的 transport。
- **venue 503 `bridge_token_missing`**：先 `systemctl status okx-venue-bridge.service`，再确认 token 文件存在。
- **systemd unit 写入失败**：不要用 heredoc 经 ssh 写 unit；本地生成文件 → `scp` 到 `/tmp` → `sudo -n cp` 到 `/etc/systemd/system/` → `daemon-reload`。

## 七、磁盘与备份治理

### 7.1 空间大户（178G 根分区 baseline）

| 路径 | 量级 | 管控方式 |
|---|---|---|
| `19-数据访问层/data/dreambuddy_core.db` | 15~20G | 主库；膨胀见 §7.4 |
| `19-数据访问层/data/backups/` | 每日 core dump + 一次性认知库备份 | `cleanup-cloud-backups.sh` 轮转 |
| `runtime-data-backup/daily/` | 每份约 4G（2026-11-26 起已排除 core db） | 只保留最新 1 份 |
| `sync-snapshots/` | 旧 core 快照 + 认知库副本 | 保留 1 份 + 清理 >1 天 `.tmp*` |

### 7.2 保留策略（`deploy/ops/cleanup-cloud-backups.sh`）

| 常量 | 值 | 含义 |
|---|---|---|
| `KEEP_DAILY` | 1 | runtime-data-backup/daily 份数 |
| `KEEP_CORE_DUMPS` | 1 | 标准 daily、`dreambuddy_core.db.*.bak`、`dreambuddy_core.pre-*.db` **跨后缀合计**保留份数（含 sha256）；最新标准 daily 固定作为快照锚点，仓库外 `sync-snapshots/dreambuddy_core.db` 硬链接指向同一 inode 兜底 |
| `KEEP_COGNITIVE_DUMPS` | 1 | `backups/` 中一次性 `cognitive_memory*.db` 份数 |
| `KEEP_NEXT_BUILDS` | 2 | 前端可回滚构建 |
| `JOURNAL_MAX` | 200M | systemd journal 上限 |

脚本同时清理 `backups/*.db.tmp*`（>1 天且无进程占用）——**失败备份残留的主要来源**。
由 `dreambuddy-backup-retention.timer` 每日 04:30 执行；`dal-backup.service` 也会在备份前以其作为 `ExecStartPre` 先腾空间。

### 7.3 备份失败防护（2026-11-25 事故复盘）

事故链：主库涨到 18G → `VACUUM INTO` 需要额外等量空间 → 根分区剩余不足 → `sqlite3.OperationalError: database or disk is full` → 遗留 3.5G `.tmp` 残留 → 清理脚本不匹配 `.tmp` → 空间只减不增 → 分区 99%。

已落地四道防线：
1. `backup.py` 备份前做空间预检（需 `库大小 × 1.2` 可用空间），不足时明确报错并提示先跑 cleanup；
2. 备份失败时 `finally` 清理 `.tmp` 与 `-journal`，不再留垃圾；
3. `dal-backup.service` 增加 `ExecStartPre` 调用 cleanup，先按保留策略腾空间；
4. `watchdog.py` 检查同一备份余量：根分区可用空间低于 DAL 主库 ×1.2 时产生 `disk_backup_headroom` / P1 告警；主库缺失或不可读时跳过该项，原根分区使用率 ≥90% 的 `disk` 告警保持不变。

排障命令：

```bash
# 空间大户
sudo du -x -d1 / | sort -rn | head
sudo du -x -d1 /home/luke | sort -rn | head
# 备份失败原因
sudo tail -30 /home/luke/logs/datacenter/dal-backup.err.log
systemctl status dal-backup.service --no-pager -l
```

### 7.4 主库膨胀定位

29 张表，`PRAGMA freelist_count = 0`（非碎片问题），膨胀集中于 `mm_metric_vintages`（WITHOUT ROWID 指标历史表，全表 COUNT 超过 2 分钟）。其余表合计不足 1G。

处置方向：按 `source` 设保留窗口清理历史分区，采集侧改幂等 upsert（`observed_at` 用数据时间而非采集时间，避免重复累积），清理后执行一次 `VACUUM INTO` 重建库。实测结论与最终方案见 §7.7（真因是「同值重复观测」，不是保留窗口）。

### 7.5 WAL 膨胀与长事务冲突（2026-11-25 事故）

现象：主库 18G 之外，`dreambuddy_core.db-wal` 累积到 **12G**，且每日备份 `VACUUM INTO` 耗时 40 分钟仍不结束；`dal-integrity`（`PRAGMA integrity_check` 全库扫描）单次运行超过 40 分钟。

因果：WAL 模式下，长读事务会阻止 checkpoint。`dal-integrity` 对 18G 主库做全库校验时长时间持有读快照，自动 checkpoint（`wal_autocheckpoint=1000` 页）持续失败 → WAL 只增不减 → 备份 `VACUUM INTO` 又要在同盘再写一份 → IO 三方竞争（integrity / backup / 每 10 分钟一次的全量 snapshot）。

已落地：
1. `deploy/ops/checkpoint-wal.sh` — 对库执行 `PRAGMA wal_checkpoint(TRUNCATE)`；作为 `dal-backup.service` 与 `dal-integrity.service` 的 `ExecStartPost`，任务结束即回收 WAL；
2. `31-分布式计算部署/phase7/snapshot_dbs.sh` — 增加空间预检，可用空间不足（< 源大小 ×1.3）时跳过本轮，避免写半截 18G `.tmp`；
3. 三者的 systemd 单元统一入库到 `deploy/systemd/`，禁止在云端直建改配置。

排障命令：

```bash
sudo ls -lh 19-数据访问层/data/dreambuddy_core.db*   # 看 -wal 是否异常膨胀
sudo lsof 19-数据访问层/data/dreambuddy_core.db       # 谁在长事务持库
sqlite3 <db> "PRAGMA wal_checkpoint(TRUNCATE);"        # 手动回收（需无活跃读者）
```

> 注意：大库上 `integrity_check` 与 `VACUUM INTO` 都要独占大量 IO，二者不可与全量快照并发；后续如需彻底解耦，应让 `dal-integrity` 改查只读快照副本而非主库。

### 7.6 快照改为「硬链接静止副本」（方案 B，2026-11-25）

原实现 `snapshot_dbs.sh` 对 18G 主库直连 `sqlite3 .backup`，而单元 `TimeoutStartSec=600`；跑不完被 TERM 后脚本无机会清理，每轮在 `sync-snapshots/` 留下 18.5G `.tmp`，10 分钟一轮 → 根分区被打满（本次 P2 告警根因）。

现行实现：

- 核心库：取 `backups/` 下最新一份 `dreambuddy_core_*.db`（dal-backup 的 `VACUUM INTO` 静止副本），`ln` 硬链接到 `sync-snapshots/dreambuddy_core.db`——同盘零 IO、零额外空间；同名文件只在每日新备份产出时变化，本地 rsync 才真正是增量；
- 认知库：仍用 `sqlite3 .backup`（~1.3G，秒级）+ `quick_check`；
- 脚本 `trap ... EXIT INT TERM` 清理本轮 `.tmp`，退出/被杀都不留残留；
- 单元统一入库 `deploy/systemd/dreambuddy-snapshot.{service,timer}`（每 10 分钟，`TimeoutStartSec=1800`）；
- `cleanup-cloud-backups.sh` 对 `sync-snapshots/*.tmp*`、`*.db.new` 的回收阈值从「>1 天」收紧到「>2 小时」。

因此核心库本地镜像的新鲜度取决于每日 dal-backup（最长约 24h），认知库仍为 10 分钟级。

### 7.7 mm_metric_vintages 去重收敛（2026-11-25 实测）

根因：`upsert_metric` 历史上每轮采集都追加一条 vintage，而 fred / panewslab / odaily 等源每轮重采整段历史，同一 `(period_ts, value)` 被反复记录。

云端 11-23 静态副本实测（114,925,184 行）：

| 源 | 行数 | 与上一条取值相同的重复 | 保留 |
|---|---|---|---|
| fred | 48,739,619 | 48,638,123 | 101,496 |
| panewslab | 21,499,317 | 21,453,410 | 45,907 |
| odaily_newsflash | 15,214,419 | 15,032,630 | 181,789 |
| stablecoin_transparency | 7,578,306 | 7,551,958 | 26,348 |
| ccxt | 3,354,232 | 3,340,642 | 13,590 |
| blockchain_info | 2,595,815 | 2,586,054 | 9,761 |
| 其余 29 源 | 15,943,476 | 15,512,896 | 845,610 |
| **合计** | **114,925,184** | **113,615,713** | **1,309,471** |

处置：

1. 写入侧幂等（`upsert_metric`）：最近一条 vintage 取值与本轮相同就不再追加，值变化（真实修订）仍落新观测；
2. 历史收敛 `19-数据访问层/scripts/retain_metric_vintages.py`：按「同序列取值未变即非新观测」重建表，保留首条与每次真实修订，`observed_at <= 0` 的脏数据原样保留；
3. 常态化 `deploy/systemd/mm-metric-retention.{service,timer}`（每日 04:20，无 `--vacuum`）。

演练（11-23 副本 12G）：114.9M 行 → 1.31M 行，库 12.16G → 243M，`quick_check=ok`，耗时 12m42s。生产执行时以 `--vacuum` 回收空间：

```bash
sudo -n -u luke -H /home/luke/venv-trading/bin/python \
  "/home/luke/dreambuddy/19-数据访问层/scripts/retain_metric_vintages.py" \
  --db /home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db --apply --vacuum
```

> `VACUUM` 需要独占连接（无其他进程持有库），否则 `database is locked`；建议在 02:00–06:00 窗口、采集任务间隙执行。压缩本身是 DDL 事务，在线执行只会让并发写入短暂等锁。
> 压缩对 As-Of 回放无影响：读方（`34-前端应用训练系统/core/l0_foundation.py`）取 `observed_at <= as_of` 的最后一条，删掉同值重复不会改变任何时点的取值。

### 7.8 去重复制 + 单份 dump（2026-11-26，P2 `HostDiskWillFillIn24h` 复盘）

现象：11-26 04:33（备份链 03:30 每日快照 → 04:00 `VACUUM INTO` → 04:30 轮转之后 3 分钟）触发 P2 告警。实测 04:30 与 08:33 均为 `119G used / 51G avail / 71%`，**4 小时净增为 0**，属备份窗口陡斜率导致的趋势误报，不是泄漏。

同时发现三处真实冗余/缺陷：

| 项 | 问题 | 处置 |
|---|---|---|
| `runtime-data-backup.sh` | 每日 `cp -a` **运行中**的 18.8G 主库 → 撕裂副本（不一致，无恢复价值），且构成 04:00 最大写入尖峰 | 从 `CRITICAL_PATHS` 移除 core db；脚本入库 `deploy/ops/runtime-data-backup.sh`，单元入库 `deploy/systemd/runtime-data-backup.{service,timer}`（原先只存在于云端 `/home/luke/bin/`，属漂移） |
| `KEEP_CORE_DUMPS=2` | 两份未压缩 dump 共 30.7G | 收紧为 1：仓库外 `sync-snapshots/dreambuddy_core.db` 是指向同一 inode 的硬链接（`git clean -fdx` 删不到），单份 + 硬链已够兜底 |
| `checkpoint-wal.sh` | 只回收 DAL 主库，认知库 `-wal` 单日涨到 1.37G | 扩展为同时 checkpoint `4-MEMORY/data/cognitive_memory.db`（`COG_DB_PATH` 可覆盖） |

未采纳 `zstd` 压缩 dump：`snapshot_dbs.sh` 依赖 `dreambuddy_core_*.db` 文件名做硬链接、`cleanup-cloud-backups.sh` 依赖同后缀轮转，改后缀会静默让本地只读镜像停止更新且压缩包永不清理；收紧到 1 份后空间收益已被覆盖，不引入该联动风险。

另：`/tmp` 中 794 个 9.2MB `tmpXXXXXXX` 残留（近 1 个月累积 5G）已按「>1 天且 `fuser` 无占用」清理。生产者已定位并修复：`index-reconcile.service`（以 `ubuntu` 运行）→ `41-文件索引系统/core/tokenizer.py` 导入 jieba，jieba 在 `/tmp` 建 9MB 临时 cache 后 rename 到 `/tmp/jieba.cache`，而该文件属 `luke`（600），`/tmp` sticky 位使 `ubuntu` 无法覆盖 → `PermissionError: Operation not permitted` 被 jieba 吞掉，每轮留一个临时文件。修复：`tokenizer.py` 把 `jieba.dt.tmp_dir` 指到每用户 `~/.cache/jieba`（可用 `JIEBA_CACHE_DIR` 覆盖）。

## 八、硬性禁止

- 不在云端 `git reset --hard`、`git clean -f`、`push --force`。
- **禁止裸 `git stash push -u` 做拉取前清理**：`-u` 会把未跟踪运行期产物（如 29 `ml_data/` PM 索引、`runtime/` 快照）收进 stash，`stash pop` 冲突失败即滞留丢失（历史 `stash@{0}` 已滞留 PM 索引三文件、`stash@{5}~{10}` 滞留 `cycle_snapshot/forecast_scores`）。云端拉取**唯一入口** = `deploy/ops/cloud-safe-pull.sh`（pop 失败仅补回缺失的 untracked 文件，默认保留 stash 审计）。
- **禁止 `git clean -fdx`**：`-x` 删除所有 ignored 运行期产物。云端 `safe-clean.sh` 已入库为 `deploy/ops/safe-clean.sh` 并改为 `git clean -fd` + 补齐 29/18/23 运行期白名单；云端旧副本 `/home/luke/bin/safe-clean.sh` 应指向该仓库版。
- 不把其他工作区的脏文件一起提交；云端不 `git add -A`。
- 不在验证前宣称「已上线」。必须给出：新 SHA、BUILD_ID、`ActiveEnterTimestamp`、端点状态码。
- 不泄露 token / 密钥内容，只报告是否存在。

## 九、与既有 SKILL 的关系

`dream-code-deploy-pipeline` 中的 PM2、`31-分布式计算部署`、`update.sh` 部分已过时；云端现状以本 SKILL 为准，该 SKILL 仅保留 GitHub CI 与回滚思路参考。
