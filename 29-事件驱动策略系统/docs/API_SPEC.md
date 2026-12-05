# 事件驱动策略系统 — API 规格

> **版本**：v2.3 | **更新日期**：2026-12-02
> §0 为 v2.0 新增 API（已落地）；§1 起为 v1.0 遗留 API（`EventDrivenTrader` 开仓链路已废弃，仅只读）。

## 0. v2.0 新增 API

### 0.1 `event_driven.event_asset_matrix`

| 函数/常量 | 签名 | 说明 |
|---|---|---|
| `canonical_event_type` | `(raw: str, *, topic: str \| None = None, title: str \| None = None) -> str` | 39/点分/关键词 → 20 canonical；未知返回 `unclassified` |
| `infer_sub_type` | `(event_type: str, title: str) -> str \| None` | 关键词推断 sub_type；缺失返回 `None`（只收紧） |
| `sign` | `(event_type: str, sub_type: str \| None, bucket: str) -> int` | 矩阵查表，∈ {-2,-1,0,1,2} |
| `class_directions` | `(event_type: str, sub_type: str \| None) -> dict[str, int]` | 所有 `sign≠0` 的桶 |
| `bucket_of` | `(symbol: str) -> str \| None` | 复用上游标的分类；未知返回 `None` |
| `is_tighten_only` | `(event_type: str, sub_type: str \| None) -> bool` | unclassified/sub_type 缺失 → True |
| `EXPOSURE_BUCKETS` | `tuple[str, ...]` | 12 桶（crypto 拆 L1L2/L3L4，新增 cn_equity） |

### 0.2 `event_driven.news_event_source`

```python
NewsEventSource(path=None, *, window_h=24, min_importance=60.0,
                min_corroboration=0.815, heat_ref=3.0)
    .load(now=None) -> NewsTrack
    .aggregate(items, *, now=None) -> NewsTrack
    .sentiment_for_symbol(track, symbol) -> float   # [0,1]，0.5 中性
```

`NewsTrack`：`targets: dict[bucket, NewsTarget]`、`symbol_hits: dict[symbol, int]`、`sentiment_score`、`as_of`、`degraded`、`degraded_reason`、`tighten_event_ids`。
`NewsTarget`：`asset_class / direction(long|short|neutral) / strength / score / heat / symbols / event_ids`。
文件缺失/解析失败 → `degraded=True`、`targets={}`、`sentiment_score=0.5`（FAIL-OPEN）。

### 0.3 `event_driven.news_writeback`

```python
NewsSentimentWriter(path=None, *, ttl_s=300, min_strength=0.0, source=None)
    .apply(kline_data: dict) -> dict
    .score_for(symbol: str) -> float | None
get_news_sentiment_writer() -> NewsSentimentWriter   # 进程内单例
```

仅当标的所属桶存在 `target` 时覆盖 `news_sentiment_score` / `sentiment` / `news_sentiment_source="29-news-shock"`；否则保留原值。异常返回原 `kline_data`。

### 0.4 `event_driven.event_gate_runner`

```python
EventGateRunner(state_path=None, *, audit_path=None, on=0.75, off=0.55,
                stale_after_s=1800, half_life_h=24, mode="shadow")
    .update(track: NewsTrack | None, *, now=None) -> dict   # VetoState
    .load_state() -> dict | None
```

VetoState schema 1.1：`schema_version / updated_at / mode / state(active|hold|inactive) / thresholds / targets[] / components{macro,news} / reason / audit_id / degraded`。
原子写 `.tmp → os.replace`；审计追加 `event_gate_audit.jsonl`；损坏或过期 → `degraded=True` 并返回 `inactive`（FAIL-OPEN）。

### 0.5 规划中（未实现）

`event_evidence_pack`、`stat_baseline`、`event_llm_reasoner`、`light_model`、`model_trainer` 的接口在 SPEC §4/§5 定义，落地后补入本节。

### 0.6 `event_driven.event_prefilter`（v2.1 已落地）

```python
build_snapshot(row) -> TechSnapshot
prefilter_event(event_type, sub_type, *, title=None, snapshot=None, actor=None,
                credibility=None, source_count=0) -> PrefilterDecision
prefilter_row(row) -> PrefilterDecision
attach_polarity(decision, polarity, type_direction=None, *, consistency=None) -> PrefilterDecision
```

`PrefilterDecision` 含 `admitted / tier / family / required_confirmations / confirmed / veto_action / preserve_existing_veto / policy_version / reason`，以及 P1 新增的 `polarity_score / polarity_label / polarity_confidence / type_polarity_consistency`。`prefilter_row` 自动读取样本行 `event_polarity` 已算好的 consistency。

### 0.7 `event_driven.event_consistency`（v2.1 已落地）

```python
build_event_polarity(score, *, confidence=0.5, source="news_archive", as_of=None,
                     scale="auto") -> EventPolarity
aggregate_polarity_by_bucket(rows, *, bucket_field="asset_class",
                             polarity_field="event_polarity") -> dict[str, dict]
type_polarity_consistency(type_direction, polarity) -> str
polarity_market_consistency(polarity, market_direction) -> str
consistency_action(tier, state, *, consumer="execution") -> str
compute_direction_bias(type_direction, polarity, *, scope_weight, state=None,
                       decay=1.0, confidence=None) -> DirectionBias
```

`aggregate_polarity_by_bucket` 按 confidence 加权输出 `{bucket: {score,label,confidence,source,as_of,n}}`，写入样本 coverage 的 `polarity_by_bucket`；不改变单行极性。`normalize_score` 支持 `zero_to_one / minus_one_to_one / auto`；`consistency_action` 的 `consumer="execution"` 返回 veto 动作，`consumer="enhancement"` 返回 `full/shrink/type_only/none`。

### 0.8 `event_driven.event_signal`（v2.1/P3 已落地）

```python
build_event_signal(row, *, now=None) -> dict | None
build_event_signals(rows, *, now=None) -> list[dict]
write_event_signal_state(signals, path=None, *, mode="shadow", as_of=None) -> Path
```

输出 `event_signal.v1`：`signal_id / source / ts / symbol / bucket / direction / confidence / expires_at / payload`；`payload` 含 `direction_bias` 及分量、两个 consistency、`valid_until`、`half_life_h`、`policy_version`。事件类型为空/`none`/`unclassified` 不发布。42 适配器优先消费 `runtime/event_signal_state.json`。

### 0.8b `event_driven.event_signal_publisher`（2026-12-02 已落地）

```python
build_signals_from_veto_state(state, *, now=None) -> list[dict]
publish_event_signal_state(state, path=None, *, now=None) -> list[dict]
```

运行期发布者：每轮 `run.py gate` 落盘 VetoState 后，把逐标的 veto 投影为 `event_signal.v1` 并原子写 `runtime/event_signal_state.json`，供 42 优先消费（`source=29-event`）。

- 唯一真源是 VetoState（`event_veto_state.json`），发布器不新增决策、不改方向。
- 缺失矩阵先验 `type_direction` 置 0，避免 50 误判 `would_reverse`；tier 优先取该目标 `event_ids` 的事件类型，缺失按层保守兜底（symbol=1、sector/class=3）。
- 事件类型为空/`none`/`unclassified` 跳过；默认 TTL 4h；发布失败由调用方 FAIL-OPEN 吞掉，不阻断门禁。
- 跨域契约：`1-ARCHITECTURE/v2/SPEC-20261202-事件源收口-11事件套利退役与29接管-v0.2.md`。

### 0.9 `event_driven.newsflash_weights`（P1 已落地）

```python
load_newsflash_weights(path=None) -> dict[str, dict]
attach_newsflash_weights(events, weights) -> int
```

按 39 `record_id` 关联，附加 `newsflash_weight` / `verify_status` / `newsflash_policy_sentiment`；文件缺失或损坏 FAIL-OPEN。39 产物字段：`record_id/timestamp/event_type/tickers_hit/policy_sentiment/verify_status/price_move_4h/weight`。

---

## 1. EventDrivenStrategy

### 1.1 evaluate(kline_data) -> EventSignal

**输入**：`kline_data: dict[str, Any]`

**返回**：`EventSignal`

**核心逻辑**：
1. 从 `kline_data["event_context"]` 读取事件上下文
2. 计算 5 维评分（surprise / priced_in / real_rate / resilience / cross_asset）
3. 加权平均得到 composite score
4. 阶段动态阈值判断方向（long/short/neutral）
5. 计算弹性系数（事件方向 × 趋势方向）

**FAIL-OPEN**：数据缺失时返回 `neutral_event_signal()`。

---

## 2. EventDrivenTrader

### 2.1 __init__(strategy, config=None)

| 参数 | 类型 | 说明 |
|------|------|------|
| strategy | EventDrivenStrategy | 策略实例 |
| config | dict \| None | 配置（base_position 等） |

### 2.2 on_kline_close(kline_data) -> EventSignal

**主入口**：每 K 线调用。返回 EventSignal 并执行交易决策。

**流程**：
1. `strategy.evaluate(kline_data)` 获取信号
2. 写入 shadow
3. 离场检查优先（若有持仓）
4. 开仓检查（若无持仓）

### 2.3 _should_open(signal) -> bool

开仓条件：
- `signal.signal != "neutral"`
- 无持仓
- strength ≥ 阶段阈值
- confidence ≥ 0.5

### 2.4 _compute_position_size(signal) -> float

```
仓位 = base × strength × phase_mult × (1 + elasticity × 0.3)
```

base 默认 250 USDT。

### 2.5 _compute_sl_tp(signal, kline_data) -> tuple[float, float]

- SL = max(0.04, min(0.15, 5.0 × ATR / close))
- TP = min(0.30, SL × 3.0)
- FAIL-OPEN：ATR=0 时返回 (0.04, 0.12)

### 2.6 _should_exit(signal, kline_data) -> bool

离场条件（满足任一）：
- 脉冲衰减：`days_since > 3 × τ`
- 信号反转：`signal.signal != 持仓方向`
- SL/TP（由执行层处理）

---

## 3. EventSignal (frozen dataclass)

| 字段 | 类型 | 说明 |
|------|------|------|
| signal | str | "long" / "short" / "neutral" |
| confidence | float | [0, 1] 置信度 |
| strength | float | [0, 1] 信号强度 |
| elasticity | float | [-1, 1] 弹性系数 |
| event_type | str | "fomc" / "nfp" / "cpi" / "ppi" / "none" |
| event_phase | str | 事件阶段 |
| scores | dict | 5 维评分明细 |
| reason | str | 决策理由 |
| composite | float | 综合得分 |

**方法**：
- `to_dict() -> dict`
- `from_dict(d: dict) -> EventSignal`（classmethod）

---

## 4. compute_impulse(event_type, days_since, strength) -> float

单点脉冲指数衰减函数：

```
impulse = strength × exp(-days_since / τ)
```

τ 来自 `EVENT_IMPULSE_TAU`（e-folding 时间常数，t=τ 保留 36.8%，非半衰期）。FAIL-OPEN：τ≤0 或 days_since<0 返回 0.0。

---

## 5. ConvictionScorer

### 5.1 score(kline_data, macro_signal) -> ConvictionResult

6 因子加权置信度评分。

**ConvictionResult 字段**：
| 字段 | 类型 | 说明 |
|------|------|------|
| conviction | float | [0, 1] |
| factors | dict[str, float] | 各因子得分 |
| filter_level | str | "hard" / "soft" / "none" |
| direction | str | "long" / "short" / "neutral" |
| position_params | dict \| None | 仓位映射参数 |

---

## 6. EventDominanceController

### 6.1 is_enabled() -> bool (classmethod)

双层门控检查：`enable_contradiction_driven_layer` && `enable_event_dominance`。
FAIL-OPEN：异常返回 False。

### 6.2 evaluate(conviction, macro_direction) -> DominanceDecision

| conviction | filter_level | modifier |
|-----------|-------------|----------|
| ≥ 0.85 | hard | 覆盖子系统 |
| 0.70-0.85 | soft | ±0.10-0.15 加权 |
| < 0.70 | none | 不过滤 |

### 6.3 安全机制

- `record_loss()`：连续 3 笔亏损降档
- `check_drift(current_conviction)`：1h 漂移 >0.15 降档
- `reset_downgrade()`：人工重置

---

## 7. EventCaseLibrary

### 7.1 load() / save()

案例库持久化（JSON）。

### 7.2 add_case(case: EventCase)

新增案例。

### 7.3 get_pattern_winrate(cycle_phase, decision) -> dict

按阶段+决策检索案例胜率统计。

### 7.4 EventCase 字段

| 字段 | 类型 | 说明 |
|------|------|------|
| event_date | str | ISO8601 |
| cycle_phase | str | 事件阶段 |
| decision | str | hike/cut/hold |
| hike_prob_before | float | 事件前加息概率 |
| market_reaction | dict | 各资产反应 |
| relief_or_reversal | str | "relief"/"reversal"/"" |
| pnl_30d | float \| None | 事件后 30 天盈亏 |
