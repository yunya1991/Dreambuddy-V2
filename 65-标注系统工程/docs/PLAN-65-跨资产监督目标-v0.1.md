# PLAN-65 · 跨资产监督目标 实施计划 v0.1

**上游（必读）**
- SPEC：[SPEC-65-跨资产监督目标-v0.1.md](./SPEC-65-跨资产监督目标-v0.1.md)
- 三图：[arch](./DESIGN-65-跨资产监督目标-arch.md) · [data](./DESIGN-65-跨资产监督目标-data.md) · [frontend](./DESIGN-65-跨资产监督目标-frontend.html)
- 证据：[AUDIT-65-千问loop校准-20261225.md](./AUDIT-65-千问loop校准-20261225.md)（§8 跨资产复验）

**顺序硬约束**：P0 → P1 → P2 → P3，逐段验收，前段不绿不进后段。每段结束跑「验收命令」全绿再提交。

**三条不变量（任何阶段都不得破坏）**
1. blind 路径与 target 路径**物理分离**：`/api/tasks` 响应体不含 `target_`，由服务端白名单剥离；
2. target 一律可由「原始日线 + SPEC §3 参数」重放，禁止隐式状态、禁止插值；
3. 训练数据按 `schema_version` 隔离，v1.1.0 与 v1.2.0 禁止混训。

---

## P0 · 口径纯函数（零接口变更，可独立回滚）

| ID | 动作 | 落点 | 验收命令（期望） |
|---|---|---|---|
| T0.1 | 新建 `core/target.py`：`composite_targets(prices, as_of, ts) -> {target_risk_on_24h, target_macro_24h, window, members_used}`；`calibrate_tau(values, lo=0.20, hi=0.40) -> float`；`derive_direction(value, tau) -> str`。**复用** `core/cross_asset.py` 的 `RISK_ON/MACRO/SIGN_MAP/session_window`，禁止复制口径 | `65-标注系统工程/core/target.py`（新增） | `python3 -B -c "import ...; print(target.derive_direction(0.004, 0.001))"` → `positive` |
| T0.2 | 单测 ≥8 例：τ 三桶占比、τ 不可达回退 0.001、`risk_on` 成员 <4 → None、`macro` <3 → None、窗口 T0/T1、非交易日锚点、UUP 取反、边界 `value == ±tau` 判 neutral | `tests/test_target.py`（新增） | `python3 -B -m pytest 65-标注系统工程/tests/test_target.py -q` → 全绿 |
| T0.3 | `scripts/calibrate.py cross` 输出增加 `tau` 与三桶占比（复用 T0.1，不改已有指标口径） | `scripts/calibrate.py::cmd_cross`（打印段 + 落盘段） | `python3 -B 65-标注系统工程/scripts/calibrate.py cross` → 尾部多出 `tau=` 与 `neutral 占比=` |

**P0 退出判据**：`pytest tests/test_target.py` 全绿 + `ruff check` / `black --check` 零告警 + `cross` 仍输出 `risk_on` 提升 ≥ +0.034（不许劣化）。

---

## P1 · 契约 v1.2.0 + 三条门禁

| ID | 动作 | 落点 | 验收命令（期望） |
|---|---|---|---|
| T1.1 | 实例文件升版：新增 `target_risk_on_24h`/`target_macro_24h`（numeric/ratio/range/`label_source_allowed=["market_outcome"]`）；`direction` 改 `decision_rule` + `label_source_allowed=["market_outcome","rule"]`；`units` 增 `neutral_tau`；`supersedes` + `notes`。**不动** `contracts/label_schema.v1.json` | `64-模型训练体系/registry/label_schema_active.json` | 见 T1.2 |
| T1.2 | 用现有 guard 实测 v1.2.0 能否加载；numeric 的 `values` 若被拒 → 改档位集合（记录实际结论进 SPEC §8 第 5 条） | `65-标注系统工程/core/schema_guard.py:130-162`（只读确认，必要时改校验分支） | `python3 -B 65-标注系统工程/scripts/annotate.py init --db /tmp/t.db` → 打印 `schema_version 1.2.0` 且不抛异常 |
| T1.3 | `gate.py` 增三条 check，字段沿用现有结构 `{name, pass, detail, applicable, threshold, value}`；`G-target-coverage`（≥0.98，阻断）、`G-target-lift`（**P1 只 report**：`status=report`，`pass` 恒 True 且 detail 标注"未启用硬阈值"）、`G-target-leak`（prompt/响应含 `target_` 即 FAIL） | `core/gate.py:84-205`（新增 check 函数）+ `core/gate.py:231-260`（`evaluate()` 组装 `checks`） | `python3 -B 65-标注系统工程/scripts/annotate.py --db 65-标注系统工程/runtime/annotation.db audit` → 打印 **7** 条 check（4 旧 + 3 新），其中 `G-target-lift` 显示 `report` |
| T1.4 | 回归：既有 4 条门禁判定不变（对比改造前 audit 输出） | — | `python3 -B -m pytest 65-标注系统工程/tests -q` → 全绿（现存 154 例） |

**P1 退出判据**：audit 显示 7 条 check；`G-target-coverage` 在无 target 数据时给出可读 detail（不得 KeyError / 不得静默 PASS）。

---

## P2 · 导出 + 前端（用户可见）

| ID | 动作 | 落点 | 验收命令（期望） |
|---|---|---|---|
| T2.1 | `store.add_record` 拒绝人工写 `direction`：收到则抛可读异常（status_code 映射 422），错误文案指向"由 target 派生" | `core/store.py::add_record` | `python3 -B -m pytest 65-标注系统工程/tests -q -k direction` → 新增断言通过 |
| T2.2 | `api/server.py`：① `RecordIn` 校验处拒 `direction`；② 新增只读路由 `GET /api/review/targets?limit=&offset=`，数据**读缓存产物**（`runtime/calibration/cross-detail.jsonl`）不做重算；③ 断言 blind 白名单不含 target | `api/server.py:248-266` 附近插路由；`BLIND_CONTEXT_ALLOW` 处加断言测试 | `curl -s 127.0.0.1:8098/api/tasks \| grep -c "target_"` → `0`；`curl -s "127.0.0.1:8098/api/review/targets?limit=2" \| head -c 300` → 含 `target_risk_on_24h` |
| T2.3 | `export.py`：gold 行加 `target_risk_on_24h`/`target_macro_24h`/`neutral_tau`/`schema_version`；`build_sft` 的 assistant 加 `targets`；`build_manifest` 加 `target_coverage`/`tau`/`baseline_lift`/`missing_histogram`；`build_dataset_card` 加"监督目标=跨资产复合"一节 | `core/export.py:275-344`（gold 组装）、`:71-120`（sft）、`:123-195`（manifest） | `python3 -B 65-标注系统工程/scripts/annotate.py --db ... export --out /tmp/exp` → `gold.jsonl` 每行含 `target_` 键（或显式 null）+ manifest 新键齐全 |
| T2.4 | 前端第 4 Tab「复盘」（只读）：M1 目标卡 / M2 篮子表 / M3 LLM vs 客观目标 / M4 门禁状态；空态（未拉缓存）与降级态（target=null、门禁失败）；Tab1 下线 direction 输入（改只读展示） | `web/index.html:201-216`（bindTabs/refresh 分发）+ 新增 `refreshReview()` | 浏览器打开 `http://127.0.0.1:8098`：Tab 共 4 个；复盘页 4 个模块齐全；断网/无缓存时显示复现命令而非 0 |

**P2 退出判据**：`export` 产物 4 个键齐 + blind 断言 `grep -c target_ == 0` + 前端四 Tab 实测可用（agent-browser 截图留存）。

---

## P3 · 学生模型验证（决定是否推广）

| ID | 动作 | 落点 | 验收命令（期望） |
|---|---|---|---|
| T3.1 | 同超参同 split 同 seed 训练两版：目标 A = `forward_return_24h`（单资产），目标 B = `target_risk_on_24h`（跨资产）。数据来自 v1.2.0 gold（`schema_version` 过滤） | 29 域 trainer（只读复用，不改 29 域交易逻辑） | 训练日志两版落到独立 run 目录 |
| T3.2 | 评测：holdout 上算方向命中 vs 无条件基线，输出 `lift_single` / `lift_cross` 对照表 | 65 `scripts/calibrate.py verify` 复用（改 `--target` 入参） | `python3 -B 65-标注系统工程/scripts/calibrate.py verify --target risk_on` → 打印 `lift_cross` |
| T3.3 | 回填硬阈值：若 `lift_cross ≥ lift_single + 0.05` → `G-target-lift` 由 report 升为阻断（阈值写死并记 manifest）；否则保留单资产目标，结论写进 AUDIT 并关闭 SPEC | `core/gate.py` `G-target-lift` 常量 | `audit` 输出 `G-target-lift [PASS]` 且 detail 含阈值来源 |

**P3 退出判据**：`lift_cross - lift_single ≥ +0.05` 才推广；不达则**不推广**，把负向结论写入 AUDIT（不许改口径凑指标）。

---

## 验收命令汇总（按序执行）

```bash
cd /Users/zhangjiangtao/WorkBuddy/dreambuddy-v2

# P0
python3 -B -m pytest 65-标注系统工程/tests/test_target.py -q
python3 -m ruff check 65-标注系统工程/core 65-标注系统工程/scripts && python3 -m black --check 65-标注系统工程/core 65-标注系统工程/scripts
python3 -B 65-标注系统工程/scripts/calibrate.py cross | tail -6

# P1
python3 -B 65-标注系统工程/scripts/annotate.py init --db /tmp/t.db
python3 -B 65-标注系统工程/scripts/annotate.py --db 65-标注系统工程/runtime/annotation.db audit
python3 -B -m pytest 65-标注系统工程/tests -q

# P2
python3 -B 65-标注系统工程/scripts/annotate.py --db 65-标注系统工程/runtime/calibration/calib.db export --out /tmp/exp
python3 -c "import json;[print(sorted(json.loads(l)) ) for l in open('/tmp/exp/gold.jsonl')][:1]"
curl -s 127.0.0.1:8098/api/tasks | grep -c target_        # 期望 0
curl -s "127.0.0.1:8098/api/review/targets?limit=2" | head -c 300

# P3
python3 -B 65-标注系统工程/scripts/calibrate.py verify --target risk_on
```

## 风险与回滚

| 风险 | 触发信号 | 回滚动作 |
|---|---|---|
| 契约 v1.2.0 校验被拒 | T1.2 抛异常 | 改 `values` 为档位集合；仍拒则回退 v1.1.0 指针，先把 target 放在 65 内部产物（不进契约） |
| 门禁把 `event_type` α 拉低（因 direction 退出） | T1.4 出现 G-alpha FAIL | 检查 `min_alpha` 作用域是否已收窄到 event_type/importance；不得下调阈值 |
| 前端泄漏 target | grep 计数 > 0 | 立即回滚 `server.py` 该路由，blind 断言进 CI |
| P3 无增量 | `lift_cross - lift_single < +0.05` | 关闭 SPEC、保留单资产目标，负向结论入 AUDIT + 认知库 |

## 明确不在本 Plan 内

- 不改 29 域交易与下单链路、不改 DPO/自进化案例库；
- 不改 `contracts/label_schema.v1.json`（schema-of-schema）与 65 的 7 表结构；
- 不做实时推理与在线学习。
