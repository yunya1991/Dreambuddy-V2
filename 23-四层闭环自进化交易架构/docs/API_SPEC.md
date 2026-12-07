# 23-四层闭环自进化交易架构 — 接口规格

> **版本**: v1.2 | **更新日期**: 2026-11-17
> **定位**: 模块级接口规格，对齐 [DOC_STANDARD.md](../../0-系统文档管理/1-规范体系/DOC_STANDARD.md)
> **交易主链**: 分层框架、信号分类与端到端数据流见 [TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md](./TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md)。

---

## 1. KlineEventHandler

**文件**: `engines/kline_event_handler.py`

### 1.1 构造函数

```python
KlineEventHandler(
    mode: str = "MVP",                    # "MVP" | "Phase2"
    build_position_callback: Any = None,   # Phase2 建仓回调
    settlement_bridge: Any = None,          # TradeSettlementBridge
    ripple_kwargs: dict | None = None,     # RippleEngine 门槛参数
    reflection_scanner: Any = None,        # ReflectionScanner
    project_root: str | None = None,        # 项目根目录
)
```

### 1.2 on_kline_close

```python
def on_kline_close(
    kline_data: dict[str, Any],
    alpha: float = 0.0,   # 资金流修饰子权重 [0, 0.2]
    beta: float = 0.0,    # 情绪修饰子权重 [0, 0.2]
    gamma: float = 0.0,   # 叙事修饰子权重 [0, 0.2]
) -> dict[str, Any]
```

**输入 `kline_data` 字段**:

| 字段 | 类型 | 来源 | 必需 |
|:---|:---|:---|:---|
| symbol | str | DataPipelineAdapter | ✅ |
| close | list[float] | OKXMarketAdapter | ✅ |
| high | list[float] | OKXMarketAdapter | ✅ |
| low | list[float] | OKXMarketAdapter | ✅ |
| volume | list[float] | OKXMarketAdapter | ✅ |
| ma_200 | float | OKXMarketAdapter | R_up/down |
| fib_retrace_0786 | float | OKXMarketAdapter | R_up/down降级 |
| bid_ask_spread_bps | float | OKXMarketAdapter | R_reflexivity |
| vol_5 | float | OKXMarketAdapter | RippleEngine |
| vol_20 | float | OKXMarketAdapter | RippleEngine |
| okx_positions | dict{long,short} | OKXMarketAdapter | R_up/down |
| liquidation_buy | list[float] | DataCenterAdapter | R_up/down |
| liquidation_sell | list[float] | DataCenterAdapter | R_up/down |
| liq_index_change | float | DataCenterAdapter | RippleEngine |
| news_sentiment_score | float [0,1] | SentimentBridge | R_reflexivity |
| sentiment | float [0,1] | SentimentBridge | 修饰子 |
| ess_top_direction | str "long"/"short"/"" | ESSDirectionProvider | RippleEngine |
| scale_class | str "Classical"/"Meso"/"Quantum" | SubSystemBridge | RippleEngine |
| ripples | dict{R1,R2,R3} | RippleDataProvider | RippleEngine RI |
| regime | str | TraditionalFinanceBridge | 仓位乘数 |
| capital_flow | float [-1,1] | CapitalRotationAdapter | 修饰子 |
| capital_rotation | float [-1,1] | CapitalRotationAdapter | 修饰子增强 |

**输出**:

```python
{
    "symbol": str,
    "trace_id": str,            # v1.2：N1 生成的推理段链路 id
    "r_vector": dict,           # 9字段: R_up, R_down, R_smooth, R_flow, R_reflexivity, quality_score, ...
    "d_star": str,              # "long" | "short" | "WAIT"
    "action": str,              # "long" | "short" | "WAIT"
    "ri": float,                # [0, 1] 最终RI
    "ripple_ri": float,         # 涟漪RI
    "reflection_ri": float,     # 反思RI
    "reflection_eligible": bool,
    "signal_source": str,       # "ripple" | "reflection"
    "tier": str,                # "probe" | "standard" | "trend" | "none"
    "position_mult": float,     # base_tier × regime_mult
    "regime": str,
    "regime_position_mult": float,
    "modifiers_applied": bool,
    "auto_execute": bool,        # Phase2 only
    "inference_formed": bool,
    "is_ripple_source": bool,
    "ripple_source_path": str,       # "liq_accel" | "vol_proxy" | "both" | "none"（D 方案归因）
    "liq_floor_hit": bool,           # A 路 liq_accel≥阈值 是否命中
    "dir_mismatch_penalty": bool,    # True = soft 模式 dir_mismatch 解锁的源，ripple_ri 已打折（C 方案 v1.52）
    # v1.2 语义链路输出
    "path_info": {
        "primary_contradiction": dict | None,
        "cross_validation": dict | None,
        "elastic_result": dict | None,
        "statistical_validation": dict | None,
        "structural_break": dict | None,
        "shift_result": dict | None,
        "elastic_position_mult": float | None,
    },
    "l4_v": float,
    "l3_sample_count": int,
    # AGI 只读增强
    "agi_signature": dict | None,
    "agi_pattern": dict | None,
    "agi_btc_regime": dict | None,
    "agi_path_integral": dict | None,
    "agi_uncertainty": dict | None,
    "agi_gate_decision": dict | None,
    "agi_transfer": dict | None,
    "agi_counterfactual": dict | None,
}
```

### 1.3 建仓回调签名

```python
build_position_callback(
    symbol: str,
    action: str,        # "long" | "short"
    u_open: float,      # 仓位乘数 (0.4/0.7/1.0 × regime_mult)
    d_star: str,        # Level0 方向
    confidence: float,  # = ri
    tier: str,          # "probe" | "standard" | "trend"
    source_tag: str | None = None,   # v1.2：来源标签
    signal: dict | None = None,      # v1.2：FinalDecisionSignal v1.2（含 payload.trace_id）
)
```

---

## 2. RippleEngine

**文件**: `engines/ripple_engine.py`

### 2.1 构造函数

```python
RippleEngine(
    vol_ratio_threshold: float = 2.0,    # 放量倍数门槛
    liq_change_threshold: float = 0.30,  # 清算变化率门槛
)
```

### 2.2 龙头源检测（D 方案双门禁 OR + 路径归因）

主方法（返回归因标签）：
```python
def detect_ripple_source_tagged(
    source: dict[str, Any], vol_ratio_threshold: float | None = None
) -> dict[str, Any]
```

兼容方法（仅返回 bool，委托主方法取 `is_source`）：
```python
def detect_ripple_source(
    source: dict[str, Any], vol_ratio_threshold: float | None = None
) -> bool
```

**输入**：
```python
{
    "symbol": str,
    "r_vector": dict,               # R_up, R_down, ...
    "ess_top_direction": str,       # "long" | "short" | ""
    "vol_5": float,
    "vol_20": float,
    "liq_index_change": float,      # 仅供 N9 诊断，不再参与源判定
    "liq_accel": float,             # A1 斜率指标：24h 清算总额 OLS 斜率 × 3600 / 均值（分数/小时）
    "scale_class": str,             # "Classical" | "Meso" | "Quantum"
}
```

**判定逻辑**（dir_match 双模式 + 双门禁 OR，C 方案 v1.52）：

`dir_match` 行为由 `EVOLUTION_RIPPLE_DIR_MATCH_MODE` 控制（默认 `strict`，未知值 FAIL-CLOSED 回退 `strict`）：

- `strict`（默认，现状不变）：`dir_match=False`（ESS_top 方向与 R 向量方向不一致）→ **阻断**，`is_source=False`、`blocked_reason="dir_mismatch"`，直接返回。
- `soft`（新）：`dir_match=False` → **不阻断**，继续 A/C 路判定；但 C 路 `vol_proxy` 门槛收紧为 `base × EVOLUTION_RIPPLE_DIR_MISMATCH_VOL_MULT`（默认 1.25，替换常规的 1.2），并置 `dir_mismatch_penalty=True`（供下游 ri 打折 / tier 降级）。`ess_dir` 为空也不阻断（FAIL-OPEN）。
- 前置 `scale_included`：Quantum 档默认纳入（`EVOLUTION_RIPPLE_INCLUDE_QUANTUM=0` 排除），否则 `blocked_reason="scale_excluded"`；
- **A 路 `liq_accel`**：`liq_accel ≥ EVOLUTION_RIPPLE_LIQ_ACCEL`（默认 0.02）且 `vol_ratio ≥ base 门槛`；
- **C 路 `vol_proxy`**：`vol_ratio ≥ base 门槛 × vol_proxy_mult`，`vol_proxy_mult` = 常规 `EVOLUTION_RIPPLE_VOL_PROXY_MULT`（默认 1.2），但 `soft` + `dir_mismatch` 时换为 `EVOLUTION_RIPPLE_DIR_MISMATCH_VOL_MULT`（默认 1.25）；liq 数据不可靠时的放量代理；
- `is_source = (A ∨ C) ∧ scale_included`；`strict` 下另需 `∧ dir_match`。

`base 门槛` = 调用方传入的 `vol_ratio_threshold`（按 20 日波动率校准）或实例默认 `EVOLUTION_RIPPLE_VOL_RATIO`（2.0）；Quantum 档取 `min(base, EVOLUTION_RIPPLE_QUANTUM_VOL_RATIO=1.5)`。

**`detect_ripple_source_tagged` 返回**：
```python
{
    "is_source": bool,
    "ripple_source_path": str,      # "liq_accel" | "vol_proxy" | "both" | "none"
    "liq_floor_hit": bool,          # A 路是否命中
    "vol_proxy_hit": bool,          # C 路是否命中
    "dir_match": bool,
    "dir_mismatch_penalty": bool,   # True = soft 模式下发生了 dir_mismatch（供下游 ri 打折）
    "blocked_reason": str | None,   # "dir_mismatch" | "scale_excluded" | None
    "liq_accel": float,             # 诊断回显
    "vol_ratio": float,
    "vol_threshold": float,
}
```

**下游消费（`kline_event_handler.on_kline_close`，C 方案第二阶段 v1.52）**：取 `dir_mismatch_penalty`，若为 True 则对 `ripple_ri` 打 `EVOLUTION_RIPPLE_DIR_MISMATCH_RI_MULT` 折（默认 0.6，clamp [0,1]），在 `ri = max(ripple_ri, reflection_ri)` 与 `signal_source` 选择**之前**生效——使方向不一致的源降权，严重时让出信号源给 reflection。`dir_mismatch_penalty` 同步写入 `FinalDecisionSignal`（return）与 N9 data（主路径 + 降级路径）。FAIL-OPEN：tagged 缺该字段或为 False 时不打折；`strict` 默认下 penalty 恒 False，本段不生效。

### 2.3 compute_ri

```python
def compute_ri(ripples: dict[str, Any]) -> float
```

**输入**:
```python
{
    "R1": {"hits": int, "candidates": int, "delta_t_hours": float, "tau": float},
    "R2": {"hits": int, "candidates": int, "delta_t_hours": float, "tau": float},
    "R3": {"hits": int, "candidates": int, "delta_t_hours": float, "tau": float},
}
```

**返回**: RI ∈ [0, 1]，空ripples → 0.50

### 2.4 get_ri_action

```python
def get_ri_action(ri: float) -> dict[str, Any]
```

**返回**: `{"cbr_boost": float, "ess_temp_mult": float, "trigger_a2": bool}`

---

## 3. ReflectionScanner

**文件**: `engines/reflection_scanner.py`

### 3.1 构造函数

```python
ReflectionScanner(
    trades_path: str | None = None,     # 已废弃，保留兼容
    project_root: str | None = None,     # 项目根目录
)
```

### 3.2 scan

```python
def scan(force: bool = False) -> dict[str, dict[str, Any]]
```

**返回**:
```python
{
    "BTC": {
        "win_rate": float,
        "n_trades": int,
        "avg_pnl_pct": float,
        "reflection_ri": float,        # [0.50, 0.80]
        "eligible": bool,
        "sources": {"bcrm": int, "evolution": int, ...},
    },
    ...
}
```

### 3.3 get_coin_stats

```python
def get_coin_stats(symbol: str, force: bool = False) -> dict[str, Any]
```

**返回**: 同scan单个币种结果，无数据时返回默认值

---

## 4. TradeIndexBuilder

**文件**: `engines/trade_index_builder.py`

### 4.1 构造函数

```python
TradeIndexBuilder(
    project_root: str | Path | None = None,
    index_path: str | Path | None = None,  # 默认 .workbuddy/trade_index/all_trades_index.jsonl
)
```

### 4.2 get_trades

```python
def get_trades(force: bool = False) -> list[dict[str, Any]]
```

**返回**: 交易记录列表，每条含:
```python
{
    "trade_id": str,
    "coin": str,
    "inst_id": str,
    "direction": str,
    "entry_price": float,
    "exit_price": float,
    "pnl": float,
    "pnl_pct": float,
    "source_system": str,
    "entry_time": str,
    "exit_time": str,
}
```

### 4.3 build_index

```python
def build_index(force: bool = False) -> dict[str, Any]
```

**返回**: `{"total_trades": int, "sources": list, "coins": int}`

---

## 5. ReflectionEngine

**文件**: `engines/reflection_engine.py`

### 5.1 create_snapshot

```python
def create_snapshot(
    symbol: str, u_open: float, action: str,
    level0_dstar: str, ess_id: str, ess_dir: str,
    cbr_sim: float, cbr_top1_outcome: str, cluster_id: str,
) -> dict[str, Any]
```

### 5.2 calculate_cs

```python
def calculate_cs(snapshot: dict, outcome: dict) -> float
```

**outcome输入**: `{"real_direction": str, "real_outcome": str}` (TP/SL)

**返回**: CS ∈ [-1.0, +1.0]

### 5.3 apply_reward

```python
def apply_reward(cs: float, outcome: str, cluster_id: str, ess_id: str, gmax: float) -> dict[str, Any]
```

**返回**: `{"ess_delta": float, "gmax_mult": float, "cluster_weight_mult": float, "anti_pattern_flag": bool}`

---

## 6. TradeSettlementBridge

**文件**: `engines/trade_settlement_bridge.py`

### 6.1 store_snapshot

```python
def store_snapshot(symbol: str, snapshot: dict) -> None
```

### 6.2 retrieve_snapshot

```python
def retrieve_snapshot(symbol: str) -> dict | None
```

### 6.3 on_trade_settled

```python
def on_trade_settled(trade_rec: Any) -> dict[str, Any]
```

**trade_rec属性**: `direction`, `pnl`, `symbol`/`inst_id`

**返回**: `{"cs": float, "ess_delta": float, "gmax_mult": float, "cluster_weight_mult": float, "anti_pattern_flag": bool}`

---

## 7. DataPipelineAdapter

**文件**: `adapters/data_pipeline.py`

### 7.1 构造函数

```python
DataPipelineAdapter(
    okx_client: Any,
    trader: Any = None,
    data_center_db: str | None = None,
    gene_data_root: str | None = None,
    sentiment_engine: Any = None,
    min_sample: int = 0,           # Phase0 降级
    cognitive_db: str | None = None,
    cognitive_enabled: bool = False, # Phase3 解冻
)
```

### 7.2 assemble

```python
def assemble(symbol: str, inst_id: str) -> dict[str, Any]
```

**返回**: KlineEventHandler.on_kline_close 所需的 kline_data dict

---

## 8. CoinScanner

**文件**: `adapters/coin_scanner.py`

### 8.1 scan_top_coins

```python
def scan_top_coins(top_n: int = 50) -> list[dict[str, Any]]
```

**返回**: `[{"symbol": str, "inst_id": str, "volume_usdt": float, "is_us_stock": bool}, ...]`

**常量**:
- `US_STOCK_COINS`: 130+ 美股代币白名单
- `US_STOCK_RATIO = 0.5`: 美股配额50%
- 美股成交量门槛: 300K USDT
- 加密成交量门槛: 5M USDT

---

## 9. ResistanceVector

**文件**: `core/resistance_vector.py`

### 9.1 calculate

```python
def calculate(symbol: str, data: dict[str, Any]) -> dict[str, Any]
```

**返回**:
```python
{
    "R_up": float,           # [0, 1]
    "R_down": float,         # [0, 1]
    "R_smooth": float,        # [0, 1]
    "R_flow": float,          # [0, 1]
    "R_reflexivity": float,   # [0, 1]
    "quality_score": float,   # [0, 1]
    "flags": dict,            # 降级标记
}
```

---

## 10. Level0 路径代价

**文件**: `core/level0_path_cost.py`

### 10.1 compute_d_star

```python
def compute_d_star(r_vector: dict) -> dict[str, Any]
```

**返回**:
```python
{
    "d_star": str,         # "long" | "short" | "WAIT"
    "costs": dict,          # {"long": float, "short": float, "wait": float}
    "confidence": float,   # [0, 1]
}
```

### 10.2 compute_g_diag

```python
def compute_g_diag(r_vector: dict) -> np.ndarray  # 5×5 对角阵
```

---

## 11. 策略基因库 API

**文件**: `core/strategy_gene.py`

### 11.1 load_gene_library

```python
def load_gene_library(root: str | Path) -> dict[str, Any]
```

**返回**: `{"conditions": list, "actions": list, "combinations": list, "counts": dict}`

### 11.2 calculate_ess

```python
def calculate_ess(combination_meta: dict) -> float  # [0, 1]
```

### 11.3 top_combinations_by_ess

```python
def top_combinations_by_ess(library: dict, min_sample: int = 30) -> list[dict]
```

### 11.4 search_genes_by_category

```python
def search_genes_by_category(root: str | Path, category: str) -> list[str]
```

---

## 12. 紧耦合编排器

**文件**: `engines/tight_coupling_orchestrator.py`

```python
TightCouplingOrchestrator(mode: str = "MVP")
```

| 方法 | 输入 | 输出 |
|:---|:---|:---|
| `observe(market_data)` | dict | `{ri, is_ripple_source, ess_top_direction}` |
| `hypothesize(obs)` | dict | `{inference_formed, ri, cbr_boost, ess_temp_mult}` |
| `experiment(r_vector, hyp, symbol, ess_id, cbr_sim, cluster_id)` | dict | `{action, u_open, d_star, pre_trade_snapshot}` |
| `measure(exp, outcome_direction, outcome_result)` | dict | `{real_direction, real_outcome, u_open}` |
| `reflect(snapshot, measure)` | dict | `{cs, ess_delta, gmax_mult, cluster_weight_mult}` |
| `learn(refl)` | dict | `{ess_delta, gmax_mult, anti_pattern_flag}` |
| `feedback(learned)` | dict | `{ess_delta, updated_ess_direction, gmax_updated}` |

---

## 13. EvolutionPipeline

**文件**: `evolution_pipeline.py`

```python
EvolutionPipeline(gene_root: Path | str | None = None)
```

### run_symbol

```python
def run_symbol(symbol: str, market_data: dict, rv=None) -> dict[str, Any]
```

**返回**:
```python
{
    "symbol": str,
    "regime": str,                       # v1.2：市场状态
    "l1_r_vector": dict,
    "path_discovery": {                  # v1.2：路径发现与双链路语义
        "all_paths": list,
        "path_scores": dict,
        "optimal_path": dict | None,
        "path_info": dict,
        "statistical_validation": dict,
        "primary_contradiction": dict | None,
        "cross_validation": dict | None,
        "elastic_result": dict | None,
        "n_paths": int,
        "dimension_predictions": dict,
    },
    "level0_d_star": str,
    "level0_confidence": float,
    "level0_costs": dict,
    "l2_top_combo": dict | None,
    "aligned": bool,
    "action": str,
    "l3_sample_count": int,
    "l4_v": float,
    # AGI 阶段4 只读增强
    "agi_deep_reasoning": dict | None,
    "agi_strategy_synth": dict | None,
    "agi_transfer": dict | None,
    "agi_counterfactual": dict | None,
}
```

---

## 12. GeneVersionManager

**文件**: `adapters/gene_version_manager.py` | **版本**: v1.13

基因库版本控制：快照、回滚、版本清单。

### 12.1 构造函数

```python
GeneVersionManager(strategy_genes_dir: str | Path | None = None)
```

参数 `strategy_genes_dir` 默认指向 `gene_data/strategy_genes/`。

### 12.2 snapshot

```python
def snapshot(trigger_source: str, note: str = "") -> str | None
```

快照当前 `conditions/`、`actions/`、`library.json` 到 `versions/v{timestamp}_{uuid}/`。

**返回**: version_id（如 `"v20261007_120000_a1b2c3"`），失败返回 `None`。

### 12.3 rollback

```python
def rollback(version_id: str) -> bool
```

回滚到指定版本。**回滚前自动快照当前状态**（`trigger_source="pre_rollback"`），防止误操作丢数据。

**返回**: `True` 成功，`False` 失败。

### 12.4 list_versions

```python
def list_versions() -> list[dict]
```

按时间倒序返回所有版本元数据：
```python
[{
    "version_id": "v20261007_120000_a1b2c3",
    "timestamp": "2026-10-07T12:00:00",
    "n_genes": 42,
    "trigger_source": "gene_innovation:CD-XXX",
    "note": "",
}]
```

---

## 13. GeneAuditGate

**文件**: `adapters/gene_audit_gate.py` | **版本**: v1.13

基因审核门禁：三级校验（Schema + 统计 + 相对提升）。

### 13.1 构造函数

```python
GeneAuditGate(gene_root: str | Path | None = None)
```

### 13.2 audit（综合审核）

```python
def audit(gene_data: dict, n_samples: int, ess: float, baseline_ess: float = 0.0) -> dict
```

依次执行三级门禁，返回综合结果：
```python
{
    "passed": bool,
    "gates": {
        "schema": {"passed": bool, "reason": str},
        "statistical": {"passed": bool, "reason": str},
        "relative": bool,
    },
    "reason": str,
}
```

同时写入 `strategy_genes/audit_log.jsonl`。

### 13.3 validate_schema（门禁1）

```python
def validate_schema(gene_data: dict) -> dict[str, Any]
```

校验基因数据是否符合 `schemas/condition.json`（`additionalProperties: false`）。
`jsonschema` 未安装时降级为通过。

### 13.4 validate_statistical（门禁2）

```python
def validate_statistical(n_samples: int, ess: float, min_samples: int = 100, min_ess: float = 0.5) -> dict[str, Any]
```

统计门槛：`N ≥ min_samples` 且 `ESS ≥ min_ess`。

### 13.5 validate_relative_improvement（门禁3）

```python
def validate_relative_improvement(ess: float, baseline_ess: float) -> bool
```

相对提升：`ess > baseline_ess × 1.1`。`baseline_ess ≤ 0` 时降级为 `ess ≥ 0.5`。

---

## 14. FinalDecisionSignal v1.2 执行契约

**权威文件**: [final_decision_signal.v1.2.json](../../49-交易框架协议/contracts/final_decision_signal.v1.2.json)

### 14.1 顶层字段

```text
signal_id, source, symbol, direction, confidence, expires_at,
decision_id, action, pos_side, sz, sl_px, tp_px, reason, tier
```

`source="23-evolution"` 时，22 网关按 v1.2 做 JSON Schema 校验；观察期 `EXECUTION_CONTRACT_MODE=alert` 只告警不拒单。

### 14.2 payload 必需字段

```text
action, position_tier, position_mult, d_star, ri, l4_v, regime,
primary_contradiction, contradiction_shift, elastic_result,
cross_validation, path
```

`action` 枚举：

```text
open, close, reduce, stop_loss, take_profit,
long, short, light_long, light_short, WAIT
```

### 14.3 扩展字段（当前实现写入）

| 字段 | 说明 |
|---|---|
| `payload.trace_id` | N1 生成的推理段链路 id |
| `payload.chain_id` | N10 首个 `decision_id`，复盘主键 |
| `payload.upstream_decision_id` | N10 → N12 的上游 id |
| `payload.coin` / `sl_pct` / `tp_pct` | 执行侧定价与落账辅助 |

`payload` 允许扩展字段（`additionalProperties=true`）；新增扩展字段必须同步本文与 [TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md](./TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md)。

---

**文档版本**: v1.2
**最后更新**: 2026-11-17
