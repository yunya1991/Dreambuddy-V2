# RESEARCH 实验报告 — 趋势一致性 Stage 0（v0.1）

> 日期：2026-12-02　对应设计：[RESEARCH-趋势一致性共振背离-v0.3.md](./RESEARCH-趋势一致性共振背离-v0.3.md) §8 Stage 0
> 性质：只读测量；未改生产代码、未写生产状态
> 脚本：[research_trend_consistency.py](../scripts/research_trend_consistency.py)　单测：[test_research_trend_consistency.py](../tests/test_research_trend_consistency.py)（7/7 通过）

---

## 1. 执行内容

```bash
python3 scripts/research_trend_consistency.py --horizon 24h
python3 scripts/research_trend_consistency.py --horizon 4h \
  --out 29-事件驱动策略系统/runtime/stage0_trend_consistency_4h.json
```

| 项 | 值 |
|---|---|
| 样本 | `ml_data/event_samples_365d.jsonl`，7066 条（2024-11-17 ~ 2025-11-13） |
| 事件方向口径 | `matrix_score` 符号（>0 long / <0 short） |
| 前瞻收益 | `forward_return`（24h）/ `forward_return_4h`，按事件方向取符号 |
| 趋势源 A' | `features.mom20` 符号（**生产 A 的代理，非等价**） |

---

## 2. 结果

### 2.1 A'（mom20 代理）基线

| 口径 | n | IC (Pearson) | IC (Spearman) | 共振组(+1.0)均值/胜率 | 背离组(−0.7)均值/胜率 | 组差 95% CI |
|---|---|---|---|---|---|---|
| 24h | 7066 | **−0.0212** | −0.0350 | +0.0001 / 52.4% | +0.0009 / 56.0% | [−0.00152, +0.00010] **跨 0** |
| 4h | 2234 | **−0.0093** | −0.0123 | +0.0007 / 51.9% | +0.0009 / 56.8% | [−0.00126, +0.00077] **跨 0** |

**判读**：以 mom20 符号作为趋势方向时，弹性与前瞻收益**无正向预测力**（IC 微负、组差为 0 且不显著）。这不否定共振/背离思路，但说明：

- 趋势源的**信号质量**是该机制成立的前提，不能默认「20 周期动量/斜率类」足够；
- 主分析必须对比 A0（ESS）与 B（40），而不是拿一个弱基线自证。

### 2.2 一致率（24h，事件方向 × A'）

| 事件 \ 趋势 | long | short | neutral |
|---|---|---|---|
| long | 3360 | 2146 | 3 |
| short | 825 | 732 | 0 |

- 事件方向分布：long 5509 / short 1557（**多头偏置明显**）
- 事件与 A' 反向占比：`(2146+825)/7066 ≈ 42.1%`，共线性不严重，共振/背离有区分度
- A' 几乎不输出 neutral（仅 3 条）

---

## 3. 阻塞项（未伪造、未降级）

| 路径 | 原因 | 影响 |
|---|---|---|
| **A0（ESS）** | 无历史快照：23 域 ESS 方向由**当前**基因库 `top_combinations_by_ess()` 实时计算，不存逐时刻方向 | 无法回溯真实生产基线，主分析不可做 |
| **A（精确斜率）** | 样本无 symbol / close 序列 | 无法复刻生产 `close[-1] vs close[-20]`，仅能用 A' 代理 |
| **B（40 编码器）** | 无逐事件预测文件；E3 `ready=false`；12 `algo_ensemble` 未注册编码器；样本无 symbol 无法与 `token_sequence.parquet` 对齐 | B 组不可跑 |
| **C（43）** | `load_encoder_outputs()` 恒返回 `{}` | 不可跑 |

---

## 4. 结论

1. **Stage 0 只完成「A' 基线」与「阻塞盘点」；主分析（B vs A0 at N=4）不可做**，原因是 A0 与 B 均无可用历史数据。
2. 现有信号（mom20 代理）对未来 24h/4h 方向收益**无增益**，说明后续必须先解决趋势源的**可得性 + 质量**，再谈接入 40。
3. 若此时直接在 29 生产替换趋势源，属于**无依据变更**；建议保持现状。

---

## 5. 下一步（按依赖）

1. **ESS 方向每日快照**：在 23 域写 `ess_top_direction` 的生产路径旁落盘 `ts, asset_class, direction, ess_top1_score`（只读旁路），累计 ≥30 天后 A0 可回溯。
2. **样本回连 symbol + close**：在 `build_event_samples.py` 输出中加入 `symbol` 与 `close_window[-20:]`（或直接存 A 的首尾比较结果），使 A 精确可算。
3. **40 就绪后**：E3 shadow 通过 + 12 注册候选 → 生成 `encoder_trend_predictions.jsonl`（`ts, symbol, direction`），再跑本脚本的 `--predictions`。
4. 上述 1–2 完成后重跑 Stage 0，得到 A0 vs A' vs A 的基线质量对照，再决定是否投入 B。

---

## 6. 产物

| 文件 | 说明 |
|---|---|
| `29/runtime/stage0_trend_consistency.json` | 24h 完整报告（分组、一致率、阻塞、verdict） |
| `29/runtime/stage0_trend_consistency_4h.json` | 4h 报告 |
| `29/scripts/research_trend_consistency.py` | Stage 0 脚本（`--self-check` 可自检） |
| `29/tests/test_research_trend_consistency.py` | 7 项单测 |

**免责**：A' 是 mom20 符号代理，与生产 A 的首尾比较不等价；本报告所有 A' 结论不得直接外推为「生产基线无效」。
