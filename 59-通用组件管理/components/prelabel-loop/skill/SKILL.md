---
name: prelabel-loop
description: 夜间无人值守把 65 标注任务持续预标完——增量建任务（只标库里还没有的事件）→ 千问网页逐条标注并逐条回填人工裁决队列 → 跨轮串写/主体错位质量门 → 当日配额记账。用于「让 65 的积压任务和每天新增事件都被持续预标」或排查昨夜预标进度。
---

# prelabel-loop

## 这个 SKILL 解决什么

65 标注台的任务是**事件级**的：历史积压 1500 条，且每天还在产生新事件。
人工开标跟不上，千问网页标一条要 4 分钟，白天不可能长时间占着页面。
本组件把这段工作放到夜间无人值守窗口里持续跑：

1. **增量建任务**：只给库里没有的事件建任务（事件级去重），当天可多次追加；
2. **逐条标注 + 逐条回填**：`calibrate.py label --import-db` 标一条入一条，
   人工裁决队列不会长时间空着，中途中断也不丢已完成的部分；
3. **质量门**：跨轮答案字字相同（串写）→ 受控删除 + 黑名单；
   推理链主体与标题不重叠 → 只挂待复核，交人判；
4. **配额与窗口双闸**：日配额 80 条、单次最长 8 小时，任一用尽即收工，
   第二天 launchd 再唤醒，昨天之后新产生的事件继续被标。

## 硬约束（改代码前先看）

| 约束 | 含义 |
|---|---|
| C1 只调 CLI 不 import | 65 的口径与库结构归 65；这里只子进程调 `annotate.py` / `calibrate.py`（护栏 B-001） |
| C2 只写机器预标 | 入库来源固定 `llm_coldstart`，不进 gold、不进 α；人工/仲裁记录一律不碰 |
| C3 不抢页面 | 与 qwen-train-loop、人工开标共用同一浏览器；抢不到会话锁就退避重试 |
| C4 删要有据 | 只有「跨轮重复答案」才删，且必走 65 `purge-llm`（写 audit 快照，可复原） |
| C5 配额硬上限 | `--daily-quota`（默认 80）与 `--max-runtime-min`（默认 480）双闸，不无限跑 |
| C6 必须留痕 | 每轮落 `runtime/LEDGER.jsonl` + `state.json`；拦下来的进 `review_queue.jsonl` |

## 常用命令

```bash
cd 59-通用组件管理/components/prelabel-loop

python3 skill/scripts/prelabel_loop.py status                  # 配额/台账/黑名单/待复核/STOP/锁
python3 skill/scripts/prelabel_loop.py once --limit 2          # 手动跑一轮（调试链路）
python3 skill/scripts/prelabel_loop.py run --max-runtime-min 1 --batch-size 1   # 短跑验证
touch runtime/STOP                                             # 停：下一轮边界处收工
```

单测：`python3 -m unittest discover -s tests -v`

## 一轮在做什么（排障按这个顺序看日志）

```
[gen] 增量模式：已建任务覆盖 N 个事件，本次序号从 000123 起，配额 80
[gen] 写入任务 X 条  shortfall=0
[label] 批次 batch-20261226-010500.jsonl 共 5 条（新增任务 X）
[label] 已回填 T-20261226-000123 → R-20261226-000456
[round] 标注 5 条（失败 0），配额 5/80，清理 0，待复核 0
```

- `新增任务为 0` → 当天没有新事件，属正常空跑（不是门禁失败）；
- `千问网页会话被占用` → 退避 300s 重试，别手动并行开标；
- `purge 失败` → 65 侧拒删（多半是人工记录），看 `runtime/review_queue.jsonl` 人工处理。

## 产物

| 文件 | 内容 |
|---|---|
| `runtime/state.json` | 当日配额、最近批次、结果文件读取偏移（跨天自动归零） |
| `runtime/LEDGER.jsonl` | 每轮台账：标了多少、失败多少、清理了哪些 task_id |
| `runtime/blocked.json` | 因串写被删的 task_id（不再重标，进待复核） |
| `runtime/review_queue.jsonl` | 质量门拦下的待复核项（串写 + 主体错位） |
| `runtime/results/labeled-<day>.jsonl` | 千问原始答案（断点续跑依据） |

## 安装（LaunchAgent）

```bash
cp deploy/launchd/com.dreambuddy.prelabel-loop.plist ~/Library/LaunchAgents/
launchctl unload ~/Library/LaunchAgents/com.dreambuddy.prelabel-loop.plist 2>/dev/null
launchctl load  ~/Library/LaunchAgents/com.dreambuddy.prelabel-loop.plist
launchctl list | grep prelabel-loop
```

每日 23:00 唤醒，单次最长 8 小时（480 分钟，约到次日 07:00），日配额 80 条，每批 5 条。
停用：`launchctl unload …` + `touch runtime/STOP`。
