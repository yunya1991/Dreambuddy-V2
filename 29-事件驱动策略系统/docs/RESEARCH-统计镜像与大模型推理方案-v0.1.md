# RESEARCH — 统计镜像 + 大模型受约束推理（v0.1）

> 日期：2026-11-30　用途：为 `SPEC-29二层门禁与新闻驱动-v0.1.md` §5.5 / §5.6 提供依据
> 核心结论：LLM 不直接"读新闻判方向"，而是**在 54 层给出的统计证据包里做情景归类与冲突仲裁**；方向与强度由「矩阵先验 + 统计基线 + LLM 建议」三方融合，LLM 不单独构成方向票。

---

## 1. 为什么需要统计镜像

纯新闻判"利好/利空"不可靠：同一措辞在不同周期相位、不同估值分位、不同相关性结构下方向可能相反；且新闻容易被措辞带偏。可行做法是给事件配一面"统计镜子"：

- 同类事件在历史上、相似宏观状态下的**条件收益**（不是无条件均值）；
- 当前资产在**周期/分位/波动状态**中的位置；
- 事件发生时的**跨资产联动结构**（谁领先、谁跟跌、避险是否生效）。

`54-L1架构能力聚合层` 已具备这些能力，不需要新建统计层。

---

## 2. 54 层可用能力盘点（代码事实）

统一入口：`l1agg.capabilities.stats.run_capability(capability_id, **kwargs)`（`l1agg/capabilities/stats.py:6429`），能力注册表 `capability_manifest.yaml`（94 项）。

| 能力 ID | executor | 用途 | 关键参数 |
|---|---|---|---|
| D-E04 | `event_study` | 同一 event_type 的历史事件窗 CAR 路径 | `prices, events, dates, k, event_type` |
| D-G23 | `event_car_significance` | CAR 显著性（估计窗/事件窗） | `est_window=(-120,-20), event_window=(-5,10)` |
| D-E02 | `percentile_forward` | 当前分位下的前瞻收益分布 | `prices, dates, symbol` |
| D-E01 | `conditional_return` | 给定状态（如波动/相关性）的条件收益 | `factor, prices, k` |
| D-A05 | `zscore` | 当前值相对历史的 z | `values, lookback` |
| D-A04 | `percentile_rank` | 当前分位 | `values` |
| D-J05 | `cycle_spectrum` | 周期频谱/周期位置 | `series, reference_days` |
| D-A11 / D-A12 | `rolling_correlation` / `lead_lag_correlation` | 跨资产相关与领先滞后 | `x, y, window` |
| D-G04 | `dispersion_breadth` | 横截面离散度/宽度 | `rows/returns` |
| D-G01 | `cross_section_profile` | 横截面画像 | `rows` |
| D-E17 | `class_board` | 跨资产类别看板 | `assets` |
| D-G08 | `momentum_12_1` | 中期动量 | `prices` |
| D-A06 / D-A07 | `annualized_volatility` / `drawdown` | 波动与回撤状态 | `prices` |

图表规格 `T1–T4`（`capability_manifest.yaml:20-40`）：T1 分类表、T2 时序序列、T3 跨资产全景树、T4 反思。`l1agg/capabilities/visual.py` 输出结构化 `series/points/annotations`；`aggregate.py` 提供 `aggregate_block / aggregate_curve / class_board`（`:121, :278, :450`）。**优先喂结构化 JSON，不喂图片**，便于引用校验与回放。

---

## 3. 证据包（Evidence Pack）设计

输入：一条已归一化的新闻事件（`event_id / event_type / sub_type / symbols / importance / source_count / published_at`）。
输出：按受影响资产类别（矩阵 `sign≠0`）组织的证据块，每块 ≤8 条证据，每条带 `evidence_id`：

```json
{
  "event_id": "EV-20261130-01",
  "as_of": "2026-11-30T10:50:00+08:00",
  "event": {"event_type": "geopolitical_conflict", "sub_type": "escalation", "importance": 88.5, "source_count": 3},
  "asset_classes": [
    {
      "asset_class": "crypto",
      "state": {"zscore_20d": -1.8, "percentile_1y": 0.12, "drawdown_from_high": -0.34,
                "cycle_phase": "late_down", "annualized_vol": 0.62},
      "conditional": {"hist_event_car_5d": -0.041, "car_t_stat": -2.4, "pct_forward_5d": 0.38},
      "cross_asset": {"corr_with_us_index_60d": 0.71, "lead_lag_us_index": "+1d",
                      "class_rank_today": "worst_3", "breadth": 0.22},
      "evidence_ids": ["EV-...:A05", "EV-...:E04", "EV-...:A11"]
    }
  ],
  "chart_specs": [{"id": "T2", "asset_class": "crypto", "series_ref": "..."}]
}
```

硬约束：
- `as_of` 与所有底层数据均 ≤ 事件时间 + 处理时点，**禁止未来数据**；
- 每项证据必须带 `capability_id`、`sample_n`、`as_of`；样本不足（54 的 `min_n`）则该证据标记 `degraded`；
- 单次证据包限 token（建议 ≤2500），超出则按重要性裁剪，不缩字段。

---

## 4. LLM 的角色与输出契约

**角色**（研究结论 §2 范式①）：情景归类 + 证据冲突仲裁 + 强度微调建议；**不是**方向权威。
系统提示词复用 `12-三屏趋势系统/ml/llm_reasoning.py:158-183` 的"严格 JSON + 不确定宁 WAIT"风格。

```json
{
  "per_class": [
    {
      "asset_class": "crypto",
      "direction": "short",
      "strength": 0.78,
      "confidence": 0.72,
      "evidence_ids": ["EV-...:A05", "EV-...:E04"],
      "counter_evidence_ids": ["EV-...:E17"],
      "regime_note": "下跌后段，历史同类事件 CAR 显著为负",
      "abstain": false,
      "abstain_reason": ""
    }
  ],
  "global_note": "地缘升级 + 加密高位回撤，风险偏好收缩"
}
```

硬校验（任一失败即降级到统计基线）：
1. JSON schema 通过；`direction ∈ {long,short,neutral}`；`strength ∈ [0,1]`；
2. 每个非弃权类别 `evidence_ids` ≥2，且全部存在于证据包；
3. 引用证据的实际数值与提示词一致（数值一致性校验）；
4. `abstain=true` 时不得带方向；
5. 温度 0、模型版本固定、超时 ≤30s、单次 max_tokens 固定。

调用约束：仅宏观事件（geopolitical / monetary / trade / sanctions / fiscal / financial_stability）且 `importance≥70` 且 `source_count≥2`；每日上限（建议 50 次）；同 `event_hash + pack_hash` 缓存；LLM 不可用时回退统计基线。

---

## 5. 三方融合

对每个资产类别 `c`：

```
S_matrix = sign(event_type, sub_type, c) / 2          # 矩阵先验（§5.0）
S_stat   = clip(stat_score(c), -1, 1)                  # 统计基线（下式）
S_llm    = llm.strength × sign(llm.direction)          # LLM 建议（可缺省）

stat_score = 0.5·tanh(car_t_stat/2)·sign(hist_car)
           + 0.3·(pct_forward_5d - 0.5)·2
           + 0.2·(-zscore_20d/2)                       # 均值回归项，可按类别配置

融合（LLM 生效时）：
S = clip(0.40·S_matrix + 0.40·S_stat + 0.20·S_llm, -1, 1)
若 sign(S_llm) ≠ sign(S_stat) 且 |S_llm - S_stat| > 0.25 → 降低 LLM 权重至 0（冲突降级）
若 LLM abstain / 校验失败 → S = 0.5·S_matrix + 0.5·S_stat
再叠加 §5.1 的 heat 与 §5.2 的脉冲衰减得到最终 strength
```

- 一致时加 `+0.05`（上限 1）；冲突且两者均 ≥0.75 → `conflict`，该类别不动作；
- LLM 只允许在 `S_stat` 附近 ±0.20 的范围内调整最终值（超出按边界截断），避免"模型一言堂"。

---

## 6. 评估与准入（上线前硬门禁）

1. **离线回放**：取近 90 天宏观事件（39 历史 + 人工标注），按事件时间重放证据包，禁止未来数据。
2. **对照**：A=矩阵先验；B=矩阵+统计基线；C=B+LLM。三组同数据同阈值。
3. **指标**：方向命中率、Brier、覆盖-精度曲线、弃权率、误平成本（平仓后 4h/24h 反向收益）、漏拦成本。
4. **准入门槛（建议）**：C 相对 B 的 Brier 改善 ≥5%，且误平成本不高于 B；否则 LLM 只保留"解释/审计"角色，不参与融合。
5. **灰度**：C 先 shadow 30 天，仅当满足准入门槛才允许进入 live 平仓；LLM 版本变更需重新回放。

---

## 7. 失效与降级

| 故障 | 行为 |
|---|---|
| 54 能力超时/样本不足 | 该证据标 `degraded`；缺关键证据的类别不产生 target |
| LLM 超时/JSON 非法/引用校验失败 | 回退 `0.5·S_matrix + 0.5·S_stat`，审计标 `llm_degraded` |
| LLM 与统计基线强冲突 | 该类别 `conflict`，不拦不平 |
| 成本超限 | 当日降级为纯统计；次日恢复 |
| 模型/提示词变更 | 版本固定 + 回放验证后才生效 |

---

## 8. 与现有 SPEC 的接口

- 输出仍是 `targets[]`（`asset_class / direction / strength / pulse / symbols`），**门禁与平仓零改动**；
- 证据包与 LLM 审计落 `runtime/event_evidence/*.json` 与 `runtime/llm_reason_audit.jsonl`，可回放；
- 新闻 tab 侧只需保证字段：`event_id/event_type/sub_type/symbols/importance/source_count/published_at`（sub_type 缺失时由矩阵关键词推断，缺失则只收紧）。

---

## 9. 待确认

1. LLM 选型：沿用 DeepSeek（已有 `DEEPSEEK_API_KEY`）还是 Qwen 百炼（已有客户端）；需固定版本与成本上限。
2. 是否需要对 `MACRO` 事件做"每类别一次"还是"合并成一次多类别推理"（后者省 token，但引用校验更复杂）。
3. `stat_score` 的三项权重（CAR / 分位前瞻 / z 均值回归）需用回放标定，当前为经验初值。
4. 是否引入 vision（图表 PNG）作为补充；建议 P2 再评估，P0/P1 只用结构化 JSON。
