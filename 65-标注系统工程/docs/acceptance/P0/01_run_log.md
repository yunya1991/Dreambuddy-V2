# 01 运行日志（P0 验收包）

- 执行时间：2026-12-25 20:51（Asia/Shanghai）
- 口径：`news_event_v1@1.1.0`，sha256 前缀 `e1b2f8bf90220`
- 库：`65-标注系统工程/runtime/annotation.db`（1500 任务 / 0 记录）
- 复跑方式：在本仓库根目录逐条执行下方命令

| # | 命令 | 退出码 | 结论 |
|---|---|---|---|
| 1 | `annotate.py init` | 0 | 七表齐、WAL 生效 |
| 2 | `annotate.py status` | 0 | 1500 pending，A/B 各 1500 指派 |
| 3 | `annotate.py gen --quota 1500 --today 20261225` | 0 | 同口径已存在 → 幂等跳过（不重复写入） |
| 4 | `annotate.py audit` | 0 | 四条门禁：N/A / N/A / FAIL / PASS，总判定 FAIL |
| 5 | `annotate.py export --out /tmp/p0-export` | **3** | 门禁未过：只写 manifest，不落 gold（C6 行为正确） |

```
### $ python3 -B 65-标注系统工程/scripts/annotate.py init
[init] 库就绪: /Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/65-标注系统工程/runtime/annotation.db
[init] 表: ['agreements', 'arbitrations', 'assignments', 'audit_log', 'records', 'sessions', 'tasks']
[init] journal_mode: wal
[exit=0]

### $ python3 -B 65-标注系统工程/scripts/annotate.py status
[status] 任务总数 1500
  pending: 1500
  A: 指派 1500  已完成 0  平均耗时 0.0s
  B: 指派 1500  已完成 0  平均耗时 0.0s
[exit=0]

### $ python3 -B 65-标注系统工程/scripts/annotate.py gen --quota 1500 --today 20261225
[gen] 同口径已有 1500 条任务，跳过（幂等；加 --force 可强制追加）
[exit=0]

### $ python3 -B 65-标注系统工程/scripts/annotate.py audit
[audit] 口径 news_event_v1 v1.1.0  sha256:e1b2f8bf90220…
[audit] 任务 0  多标注任务 0  记录 0
[audit] α:
  event_type    不可算
  direction     不可算
  importance    不可算
[audit] 不可算标签: event_type, direction, importance
[audit] 金标条数 0  未入金标 0
[audit] 门禁:
  [N/A ] G-alpha   α 不可算（单标注者或样本不足），已标注为 degraded
  [N/A ] G-agree   无可比弱标签（direction 等无参照源），not_applicable
  [FAIL] G-quota   金标为空：没有任何记录满足 gold 准入条件
  [PASS] G-leak    全部来自 train 池
[audit] 总判定: FAIL
[exit=0]

### $ python3 -B 65-标注系统工程/scripts/annotate.py export --out /tmp/p0-export
[export] 门禁未过，仅写 manifest，不产出 gold
[export] 金标 0 条  门禁 FAIL
[export] manifest: /tmp/p0-export/manifest-20261225.json
[exit=3]
```

## 关键读数

| 项 | 值 | 说明 |
|---|---|---|
| 任务总数 / 口径 | 1500 / 1.1.0 | 全部 `pending`，无旧口径残留 |
| 记录数 | 0 | **1,500 条金标尚未开标**（唯一实质缺口） |
| 事件池 | 3,491 → 3,486 | 近重复合并 5 个（MinHash 阈值 0.9） |
| train / test | 2024 / 1455 | 间隔 **86.84h ≥ 48h**（embargo 生效） |
| gold | 0 条 | 门禁 FAIL → 不落 gold，符合 C6 |
| manifest | `/tmp/p0-export/manifest-20261225.json` | 内容已并入 `02_gate_report.json` |

## 平台能力判定

- T0–T8（契约 / store / schema guard / taskgen / API / α / 仲裁 / 门禁 / 导出 / 前端）**全部可跑通**，见 `02_gate_report.json` 与 `04_pytest.txt`。
- T9 验收包：本文件 + `02` / `03` / `04` 齐备。
- **未完成项**：真实开标 1,500 条（P0 目标「1,500 条人工金标 + 一份 gate=pass 的 manifest」尚未达成，需人力执行，不是代码缺陷）。
