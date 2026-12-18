# REVIEW · 自主进化双层护栏总纲 SPEC v0.1（六维评审）

| 项 | 值 |
|---|---|
| 评审对象 | `1-ARCHITECTURE/SPEC-DUAL-GUARDRAIL-AUTONOMOUS-EVOLUTION-v0.1.md` |
| 评审日期 | 2026-12-12 |
| 评审法 | 48 域 REVIEW-CHECKLIST 六维（引用存在性 / 数据健康度 / 版本一致性 / 存量盘点 / 门禁强制等级 / 可观测性） |
| 结论 | **有条件通过（文档层）**——P0 项可进入落地，落地须附真实证据；不得宣称金融护栏"已生效" |

## 一、六维检查结果

| 维度 | 结果 | 证据 / 说明 |
|---|---|---|
| 1 引用存在性 | ✅ 通过 | 实测 12/12 存在：7 个路径（61 台账、48、45、35、18、31 update.sh、46）+ 5 个 skill（capability-enhancement / case-ingest / safe-service-restart / dreamos-dev / backtest-verify） |
| 2 数据健康度 | ✅ 通过 | 无臆造指标数值：Sharpe floor 等以基线登记值为准；NN 阈值（t>3/DSR/PBO）以 45 现行值为准未硬编码；代码护栏 active 12 / draft 5 与 61 台账一致 |
| 3 版本一致性 | ✅ 通过 | v0.1、日期 2026-12-12、SSoT 引用声明清晰；§9 决策点已裁决并留痕 |
| 4 存量盘点 | ✅ 通过 | 已盘点既有零件（45 评测、48 实验纪律、capability-enhancement workflow、evolution-case-ingest、G0-G5、写工具治理、C10/B-001/B-003），未重复建设 |
| 5 门禁强制等级 | ✅ 通过 | 每条 GR-F 标执行体 + 证据 + 优先级；晋级 G0-G4 标明人确认点（D4）；代码护栏执行体（pre-commit + CI）明确 |
| 6 可观测性 | ✅ 通过 | 提案单 schema、实盘回写字段（信号一致性/滑点/收益偏差）、有效性 metrics（拦截率/返工率/白名单递减）、监控告警 + 人通知 |

## 二、问题清单（须处理，不影响文档层通过）

| 编号 | 级别 | 问题 | 处理要求 |
|---|---|---|---|
| R1 | P1 | GR-F1~F6 当前全为 draft，无一条有 CI/运行时强制证据 | 落地时必须附真实命令 + 证据落盘；落地前不得宣称"已生效" |
| R2 | P1 | 沙箱"逼真度"缺量化校准口径（如何判定足够逼真） | 落地沙箱前补逼真度校准指标（数据覆盖、成本模型、流动性、pit 合规率） |
| R3 | P2 | 提案单 schema 无机器校验器（目前靠流程约束） | 后续把提案单校验做成 DreamOS G0 门禁的一部分 |
| R4 | P2 | D2 收编留痕依赖人/流程，尚无机器强制 | 后续把 `--write-whitelist` 包装为需授权 + 自动留痕的命令 |

## 三、裁决记录（§9，用户确认"按建议来"）

D1 并入 61 域 / D2 收编授权+留痕+递减 / D3 NN 阈值以 45 为准 / D4 提案自动+上线人确认 / D5 沙箱用云端只读快照。详见 SPEC §9。

## 四、下一步（P0，评审放行范围）

1. **GR-F3 增量价值 ratchet**：45 评测接入基线 floor 登记 + 对照实验强制（含一次"不优于基线被拦截"的负向验证）。
2. **GR-F1 数据语义入库硬校验**：18 采集入库校验（pit/复权/时区/单位）。

P0 落地完成并附证据后，方可启动 P1（统计门禁强制 + 沙箱晋级 runner）。

## 五、状态更新（2026-12-12，P0 落地后）

| 编号 | 原问题 | 现状 |
|---|---|---|
| R1 | GR-F1~F6 全为 draft、无强制证据 | **大部分关闭**：GR-F1（18 入库语义，CI `gr-f1-data-semantics`）、GR-F3（`value-gate` + eval 报告 + `deploy/preflight-eval-gate.sh` 实盘阻断）、GR-F2（金融回测统计强制 + **NN 链路 F-H8 purged CV/成本假设**，缺证据 fail-closed INCONCLUSIVE）、GR-F6（`core/optimization_gate.py` + `evalctl optimize-gate` 参数调优防过拟合三态裁决）、GR-F5（`core/reflection_gate.py` + `evalctl case-admission-gate` 4 维价值评估 + 认知四禁入）、GR-F4（`core/consistency_gate.py` + `evalctl live-consistency` 实盘一致性三态比对）均已 active；**F1~F6 全部落地**（F4 待真实影子/实盘数据运行） |
| R2 | 沙箱逼真度缺量化口径 | 未处理，仍是沙箱 runner（P1）前置 |
| R3 | 提案单 schema 无机器校验器 | 未处理 |
| R4 | `--write-whitelist` 收编缺授权+留痕 | 未处理 |

P0 证据：`61-工程护栏工程/acceptance/20261212_gr_f3_f1/`（F3/F1 门禁与 18 全域回归）、`61-工程护栏工程/acceptance/20261212_gr_a1_a2/`（F3 凭证链实盘阻断 + 真实基线登记受阻证据）。

**遗留阻塞**：GR-F3 的“首个真实基线”未能登记——本地成交源（trade_index 182 笔、position_ledger fills）均为 `entry_price/px=0` 的占位数据，快照库 `tr_trades` 为 0 行；登记脚本已按防伪门禁拒绝（rc=2）。须待云端真实成交快照或指定真实回测产物后再登记，期间不得宣称“已具备生产基线”。
