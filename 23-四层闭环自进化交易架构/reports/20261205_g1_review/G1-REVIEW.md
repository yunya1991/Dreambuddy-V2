# G1 阶段评审（WP1.9，2026-12-05）

> 范围：23 域八维动态力学 Phase 1（加密 A 阶段）。
> 评审方式：证据汇总 + 规则复核；**最终 GO/HOLD/NO-GO 由用户裁决**。

## 1. 工作包状态

| WP | 状态 | 关键证据 |
|---|---|---|
| WP1.1 审计基线 | 完成 | `20261205_eight_dim_audit/manifest.json` |
| WP1.2 覆盖台账 | 完成（市场级 + 加密 own） | 34/36 因子可训练；22 标的 OHLCV + C1 |
| WP1.3 PIT | 完成（U5 PASS） | 5 表 `published_at/available_at/revision_id` 全覆盖 |
| WP1.4 donor 实证 | 完成（消融未做） | 21 ALLOW / 0 REJECT，best_lag=0 同步相关 |
| WP1.5 决策入口 | 完成（文档级） | `DECIDE-CALLGRAPH-20261205-v0.1.md` + 计权台账 U7 PASS |
| WP1.6 动态状态 | 首版完成（仅 C1） | 22/22 标的、21,120 行、`state-20261205-1262d8a683c4` |
| WP1.7 一致性 | **PASS** | BTC/ETH/SOL 确定性、未来扰动不变、负控可检出 |
| WP1.8 统计协议 | 完成（阈值待确认） | `stat_protocol.json` hash `035bbb1467c2e797` |
| WP1.9 G1 评审 | 本文档 | — |

## 2. 云端 G1 记分卡

**CONDITIONAL_PASS**：U1–U5、U7–U9 PASS；**U6 PARTIAL**（donor 消融未做）。

## 3. 未关闭问题（按严重度）

| 级别 | 问题 | 影响 |
|---|---|---|
| P0 | 八维 State 仅 C1 有序列，其余 7 维 availability=0 | 不能宣称“八维动态力学”已可评估 |
| P0 | C1 覆盖仅 160/520 天，质量 0.293 | 运动学样本短，统计功效不足 |
| P0 | donor 未做 nested WF + embargo 消融 | U6 不能关闭；同步相关≠可迁移 |
| P1 | SPA/DSR、窗口、费用档阈值未确认 | 统计门无法最终判定 |
| P1 | 现状 ESS 被换算成 return/confidence/resistance（evolution_pipeline.py:796-798） | 与台账“ESS 只做门”不一致，Phase 2 必须整改 |
| P1 | `decide(RunContext)` 未实现，因子仍取 wall-clock | 生产/回放未真正统一 |
| P2 | `stablecoin_total` 无观测、`fed_hold_prob` 零值语义、fred 负时间戳源头 | 数据债 |

## 4. 评审建议

**HOLD（实施） / GO（仅 Phase 2 详细规划）**。

- 允许：编写 Phase 2 详细 Plan、补全八维序列映射、延长 C1 历史、做 donor 消融设计。
- 不允许：把当前 C1-only State 接入生产评分、训练新模型、替换 ckpt、自动 promote。
- 升级 GO 的条件：① 至少 C1/C2/C4/C7/C8/news 有可用序列；② C1 历史 ≥300 天；③ donor 消融通过；④ 统计阈值经用户确认。

## 4.5 补数据后复审（2026-12-05 追加）

| 升级条件 | 结果 |
|---|---|
| ≥6 维有可用序列 | **达成**：C1 own + C2/C3/C4/C7/C8/news（C6 仍缺估值序列） |
| C1 历史 ≥300 天 | **达成**：393 天，覆盖率 0.7558，质量 0.7198（funding 由 Binance 分页补至 400 天，27,698 行） |
| donor 消融 | **已完成：未证实增量，默认禁用** | own=0.5119 / donor=0.5248，Δ=+1.29pp，95%CI **[−0.55pp, +2.74pp] 跨 0**（5040 条样本外预测，purge=embargo=7d）；同步相关未转化为可迁移增量 |
| 统计阈值确认 | **未完成**：SPA/DSR、窗口、费用档待用户确认 |

新增证据：`state-20261205-b67071bd1a64`；WP1.7 一致性在扩展后仍 PASS。

**结论：GO（Phase 2 只读诊断与详细规划）**。四项前置全部关闭：7/8 维有序列、C1 393 天、donor 消融完成并默认禁用、统计阈值经用户确认（协议 v0.2，hash `0ec364a05697b702`）。

边界：Phase 2 全程只读，不改生产评分、不训练、不替换 ckpt；Phase 3 shadow 与 Phase 4 训练/晋级仍需另行授权。

donor 处置：
- 不把 21 个 ALLOW 当作可迁移证据；白名单仅保留为 shadow 观察名单。
- 生产 State 中 donor 字段保持 `availability=0`，直到出现 regime 分层下的显著增量。
- C3/C6 继续全面禁止代填。

注意：Binance 的 OI/多空比/taker 仅 30 天且禁用 startTime/endTime，未用于覆盖 OKX 长序列；OI/LS/taker 的更长历史仍需 Coinglass 或 18 域前向累计。

## 5. 复跑入口

```bash
python3 scripts/audit_eight_dim_coverage.py --as-of 2026-12-05
python3 scripts/pit_isolation_audit.py --as-of 2026-12-05
python3 scripts/crypto_g1_audit.py --as-of 2026-12-05
python3 scripts/donor_empirical_audit.py --as-of 2026-12-05
python3 scripts/state_tensor_readonly.py --as-of 2026-12-05
python3 scripts/state_consistency_check.py
```
