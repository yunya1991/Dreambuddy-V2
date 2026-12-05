# 策略知识→基因库三层准入技术设计

> **版本**: v1.17 | **创建日期**: 2026-09-10 | **最后更新**: 2026-12-05
> **定位**: L2 级子系统技术设计，对齐 [DOC_STANDARD.md](../../0-系统文档管理/1-规范体系/DOC_STANDARD.md) §3.2
> **关联**: [KNOWLEDGE_STORAGE_BOUNDARY_MAP.md](../../0-系统文档管理/2-文档地图/KNOWLEDGE_STORAGE_BOUNDARY_MAP.md) · [EVOLUTION_BOUNDARY_MAP.md](../../0-系统文档管理/2-文档地图/EVOLUTION_BOUNDARY_MAP.md) · SPEC-交易知识构建双通道方案.md（未入库）
> **硬约束**: 策略知识不进 CS 评分公式；不改变 BCRM2/力向量决策条件；FAIL-OPEN 铁律
>
> **范围声明**: 本文仅描述“策略知识→基因库三层准入”。23 的交易主链（分层框架、三类信号、开/平仓数据流、关联键与产物）见 [TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md](./TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md)，本文不再重复。

---

## 1. 概述

### 1.1 系统定位

将经典交易策略知识（Livermore/Wyckoff/Darvas/ICT 等）转化为可验证的策略基因，通过三层准入机制（候选区→影子验证→实盘基因库）逐步验证并激活，解决自进化系统冷启动样本不足的问题。

### 1.2 设计目标

- **冷启动**：用 BTC 回测数据（~297 笔信号）快速驱动影子验证，不等实盘慢积累
- **安全渐进**：影子模式不干预交易参数，验证通过才进实盘
- **知识→基因**：把 7 篇经典模式文档的规则转化为 condition gene JSON
- **与现有系统兼容**：不改 CS 公式、不改 BCRM2、不改力向量

### 1.3 业务边界

| 职责 | 归属 |
|:---|:---|
| 策略知识文档编写与蒸馏 | 2-KNOWLEDGE（知识库系统 A） |
| 策略知识→GeneCandidate 转换 | 本模块（基因准入层） |
| 候选区基因管理 | 本模块 |
| 影子验证区样本记录 | 本模块 + polling_trader |
| 实盘基因库管理 | strategy_gene.py + ftc_gene_innovation.py（现有） |
| CS 一致性评分 | ReflectionEngine（不改动） |
| RAG 检索权重反哺 | weight_feedback（独立路径，不进 CS） |

### 1.4 硬约束

1. **策略知识不进 CS 公式**：CS = 0.4·cos(d*) + 0.3·cos(ESS) + 0.3·sign_match(CBR)，不增加 RAG/知识项维度
2. **不改变 BCRM2/力向量决策条件**：策略基因只作为 condition gene 参与 FTC 组合，不直接修改 BCRM 参数
3. **FAIL-OPEN 铁律**：基因准入全链路异常不阻塞交易
4. **影子模式红线**：影子验证区基因只记录不干预参数（与 CBR shadow 一致）

---

## 2. 架构设计

### 2.1 三层准入架构

```
┌──────────────────────────────────────────────────────────────────┐
│                     策略知识源                                     │
│  2-KNOWLEDGE/1-TRADING/经典模式/                                   │
│  Livermore · Wyckoff · Darvas · ICT · 动量反转 · VWAP · 形态       │
└──────────────────────────┬───────────────────────────────────────┘
                           │ 规则提取
                           ▼
┌──────────────────────────────────────────────────────────────────┐
│  Layer 0: 候选区 (candidates/)                                    │
│                                                                    │
│  · GeneCandidate JSON，status="candidate"                          │
│  · N=0，不参与交易决策                                              │
│  · 来源：策略知识文档→expression 转换                                │
│  · 准入门槛：无（转成 expression 即入）                               │
└──────────────────────────┬───────────────────────────────────────┘
                           │ 回测/实盘触发 ≥ N_min_shadow
                           ▼
┌──────────────────────────────────────────────────────────────────┐
│  Layer 1: 影子验证区 (shadow_validation/)                          │
│                                                                    │
│  · status="shadow"，影子模式（只记录不干预参数）                      │
│  · 样本来源：① BTC 回测 ② 实盘自然积累                                │
│  · 准入→实盘：N≥10 且 影子胜率≥50% 且 平均PnL>0                      │
│  · 淘汰：N≥10 且 胜率<30%，或连续5笔亏损                              │
└──────────────────────────┬───────────────────────────────────────┘
                           │ 验证通过
                           ▼
┌──────────────────────────────────────────────────────────────────┐
│  Layer 2: 实盘基因库 (strategy_genes/) — 现有不变                    │
│                                                                    │
│  · status="active"，参与 FTC 组合                                    │
│  · 准入：N≥100 且 ESS≥0.5（现有 L2 门槛不变）                         │
│  · 激活：top_combinations_by_ess() 自动排名                           │
│  · 淘汰：ESS 持续下降→gmax×0.5（现有机制不变）                         │
└──────────────────────────────────────────────────────────────────┘
```

### 2.2 模块关系

```
2-KNOWLEDGE (策略知识)              质变事件 (CrossValidationGate)
       │                                    │
       ▼                                    ▼
knowledge_to_gene_converter.py      ftc_evolution_bridge.py
       │                           (run_gene_innovation)
       ▼                                    │
gene_data/candidates/           ← Layer 0    ▼
       │                           ftc_gene_innovation.py
       ▼                           (GeneInnovationEngine)
shadow_validator.py             ← 新增        │
       │                  ↕                    ├─ GeneAuditGate (三级门禁)
       │          BTC回测引擎 + polling_trader │   1. Schema 校验
       │                  (样本来源)           │   2. 统计门槛 N≥100/ESS≥0.5
       ▼                                      │   3. 相对提升 ESS>baseline×1.1
gene_data/shadow_validation/    ← Layer 1     │
       │                                      ├─ GeneVersionManager (版本控制)
       ▼                                      │   snapshot / rollback / list_versions
ftc_gene_innovation.py          ← 现有（write_gene_to_library）
       │
       ▼
gene_data/strategy_genes/      ← Layer 2（现有，不变）
       ├── conditions/
       ├── actions/
       ├── versions/            ← v1.13 新增（版本快照）
       └── audit_log.jsonl      ← v1.13 新增（审核日志）
```

---

## 3. 核心算法

### 3.1 候选基因生成（策略知识→GeneCandidate）

**输入**：经典模式文档中的触发条件
**输出**：GeneCandidate JSON

**转换规则**：

| 经典策略 | expression | category | tags |
|:---|:---|:---|:---|
| Livermore 关键点 | `price_break_20d_high AND vol_ratio > 1.5` | trend | livermore, pivotal_point, breakout |
| Wyckoff Spring | `price_swing_low_below_range AND vol_ratio < 0.8 AND rsi_14 < 35` | reversal | wyckoff, spring, accumulation |
| Darvas Box | `donchian_20_high_break AND atr < 1.5 * ma_atr` | trend | darvas, box, breakout |
| ICT Order Block | `price_return_to_ob AND fvg_exists AND killzone_active` | reversal | ict, order_block, fvg |
| 头肩顶 | `head_is_highest AND shoulders_symmetric AND neck_break` | reversal | chart_pattern, head_shoulders |
| VWAP 回归 | `zscore_price_vwap < -2 AND rsi_2 < 5` | reversal | vwap, mean_reversion |
| 动量突破 | `roc_20d > 0.05 AND vol_20d_quantile > 0.8` | momentum | momentum, breakout |

**伪代码**：
```python
def convert_knowledge_to_candidate(doc_path: Path) -> GeneCandidate:
    """从策略知识文档提取触发条件，转为基因候选"""
    md = read_markdown(doc_path)
    trigger_rules = extract_trigger_section(md)  # 从"触发条件"章节提取
    expression = rules_to_expression(trigger_rules)
    return GeneCandidate(
        gene_id=f"CD-KNOW-{slug(doc_path.stem)}",
        gene_type="condition",
        category=classify_category(trigger_rules),
        condition_type="indicator",
        description=extract_summary(md),
        expression=expression,
        parameters=extract_parameters(trigger_rules),
        source="knowledge_distill",
        tags=["knowledge", doc_path.stem],
    )
```

### 3.2 影子验证逻辑

**准入判断**：
```python
def check_shadow_promotion(gene_id: str, samples: list) -> dict:
    """检查影子基因是否达到准入标准"""
    n = len(samples)
    if n < SHADOW_MIN_SAMPLES:  # 10
        return {"promote": False, "reason": f"N={n} < {SHADOW_MIN_SAMPLES}"}
    
    wins = sum(1 for s in samples if s["pnl"] > 0)
    win_rate = wins / n
    avg_pnl = sum(s["pnl"] for s in samples) / n
    consecutive_losses = max_consecutive(samples, lambda s: s["pnl"] <= 0)
    
    # 淘汰条件
    if win_rate < SHADOW_MIN_WIN_RATE:  # 0.30
        return {"promote": False, "retire": True, "reason": f"win_rate={win_rate:.0%} < 30%"}
    if consecutive_losses >= SHADOW_MAX_CONSEC_LOSS:  # 5
        return {"promote": False, "retire": True, "reason": f"consecutive_losses={consecutive_losses}"}
    
    # 准入条件
    if win_rate >= SHADOW_PROMOTE_WIN_RATE and avg_pnl > 0:  # 50%, >0
        return {"promote": True, "win_rate": win_rate, "avg_pnl": avg_pnl}
    
    return {"promote": False, "reason": f"win_rate={win_rate:.0%} < 50%"}
```

### 3.3 BTC 回测驱动样本

**方式**：不是重跑 BCRM 回测，而是对候选基因做独立的模式触发回测

```python
def backtest_gene_candidates(
    kline_data: pd.DataFrame,  # BTC 1440根4h K线
    candidates: list[GeneCandidate],
) -> dict[str, list[dict]]:
    """对每个候选基因逐bar计算是否触发，记录模拟交易结果"""
    results = {}
    for gene in candidates:
        triggers = []
        for i in range(LOOKBACK, len(kline_data)):
            bar = kline_data.iloc[i]
            if eval_expression(gene.expression, bar):
                # 模拟开仓：入场价=close，固定持有N根bar后平仓
                entry = bar["close"]
                exit_bar = kline_data.iloc[i + HOLD_BARS]
                pnl_pct = (exit_bar["close"] - entry) / entry
                triggers.append({"entry_time": bar["timestamp"], "pnl": pnl_pct, ...})
        results[gene.gene_id] = triggers
    return results
```

---

## 4. 数据流

### 4.1 主数据流

```
策略知识md → 知识转换器 → candidates/*.json → 影子验证器 → shadow_validation/*.json
                                                                  │
                                                     ┌────────────┴────────────┐
                                                     │                         │
                                              BTC回测样本                   实盘影子样本
                                              (快速积累N)                   (自然积累N)
                                                     │                         │
                                                     └────────────┬────────────┘
                                                                  ▼
                                                        准入判断(N≥10,胜率≥50%)
                                                                  │
                                                    ┌─────────────┼─────────────┐
                                                    ▼             ▼               ▼
                                               准入→Layer2      继续验证        淘汰→retired
                                               write_gene_to
                                               _library()
```

### 4.2 数据结构

**Layer 0 候选基因 JSON**：

| 字段 | 类型 | 说明 |
|:---|:---|:---|
| `gene_id` | str | `CD-KNOW-{SLUG}` |
| `status` | str | `candidate` |
| `category` | str | trend/reversal/momentum |
| `expression` | str | 触发条件表达式 |
| `parameters` | dict | 参数定义+范围 |
| `source_doc` | str | 策略知识文档路径 |
| `tags` | list | 策略标签 |
| `created_at` | str | 创建时间 |
| `n_samples` | int | 已触发次数（初始0） |

**Layer 1 影子验证 JSON**：

| 字段 | 类型 | 说明 |
|:---|:---|:---|
| `gene_id` | str | 同候选基因 |
| `status` | str | `shadow` / `promoted` / `retired` |
| `samples` | list | 触发样本列表 |
| `n_samples` | int | 样本总数 |
| `win_rate` | float | 影子胜率 |
| `avg_pnl` | float | 平均盈亏 |
| `consecutive_losses` | int | 当前连续亏损数 |
| `promoted_at` | str | 准入实盘时间（或null） |
| `retired_reason` | str | 淘汰原因（或null） |

**Layer 2 实盘基因**：使用现有 `strategy_genes/conditions/*.json` 格式，不修改。

---

## 5. 接口设计

### 5.1 内部接口

| 函数 | 签名 | 说明 |
|:---|:---|:---|
| `convert_knowledge_to_candidate` | `(doc_path: Path) → GeneCandidate` | 从策略知识文档生成候选基因 |
| `check_shadow_promotion` | `(gene_id: str, samples: list) → dict` | 检查影子基因准入/淘汰 |
| `backtest_gene_candidates` | `(kline_data, candidates) → dict` | BTC回测驱动样本 |
| `promote_to_active` | `(gene_id: str) → bool` | 影子验证通过→写正式基因库 |
| `GeneVersionManager.snapshot` | `(trigger_source: str) → str \| None` | 快照当前基因库，返回 version_id |
| `GeneVersionManager.rollback` | `(version_id: str) → bool` | 回滚到指定版本（回滚前自动快照） |
| `GeneVersionManager.list_versions` | `() → list[dict]` | 列出所有版本元数据 |
| `GeneAuditGate.audit` | `(gene_data, n_samples, ess, baseline_ess) → dict` | 三级门禁综合审核 |
| `GeneAuditGate.validate_schema` | `(gene_data: dict) → dict` | 门禁1: Schema 校验 |
| `GeneAuditGate.validate_statistical` | `(n_samples, ess, min_samples=100, min_ess=0.5) → dict` | 门禁2: 统计门槛 |
| `GeneAuditGate.validate_relative_improvement` | `(ess: float, baseline_ess: float) → bool` | 门禁3: 相对提升 |

### 5.2 与现有系统的接口

| 现有模块 | 交互方式 | 说明 |
|:---|:---|:---|
| `ftc_gene_innovation.py` | 调用 `write_gene_to_library()` | 准入时写入正式基因库 |
| `strategy_gene.py` | 调用 `load_gene_library()` | 加载时自动包含新基因 |
| `reflection_engine.py` | **不改动** | CS 公式不增加知识维度 |
| `weight_feedback.py` | 独立路径 | 策略知识权重反哺走 RAG 路径 |
| `polling_trader.py` | 记录影子样本 | 模式触发时记录到 shadow_validation |
| `evolution_pipeline.py` | `quality_change=True` → `run_gene_innovation()` | 质变事件触发基因创新（v1.13） |
| `cross_validation_gate.py` | 输出 `quality_change` 信号 | 驱动 FTCEvolutionBridge 基因创新 |

---

## 6. 状态管理

### 6.1 状态文件

| 文件 | 作用 | 格式 |
|:---|:---|:---|
| `gene_data/candidates/` | 候选基因 JSON 文件 | 每基因一个 JSON |
| `gene_data/shadow_validation/` | 影子验证基因+样本 | 每基因一个 JSON |
| `gene_data/shadow_validation/{gene_id}_samples.jsonl` | 触发样本逐条记录 | JSONL |
| `gene_data/strategy_genes/conditions/` | 实盘基因（现有） | 现有格式不变 |

### 6.2 基因状态机

```
candidate → shadow → promoted (进入实盘基因库)
                 ↘ retired (淘汰)
```

### 6.3 目录结构

```
gene_data/
├── candidates/                    ← Layer 0 (新增)
│   ├── CD-KNOW-LIVERMORE-PP.json
│   ├── CD-KNOW-WYCKOFF-SPRING.json
│   ├── CD-KNOW-DARVAS-BOX.json
│   ├── CD-KNOW-ICT-ORDERBLOCK.json
│   ├── CD-KNOW-HEAD-SHOULDERS.json
│   ├── CD-KNOW-VWAP-REVERSION.json
│   └── CD-KNOW-MOMENTUM-BREAK.json
├── shadow_validation/            ← Layer 1 (新增)
│   ├── CD-KNOW-LIVERMORE-PP.json
│   ├── CD-KNOW-LIVERMORE-PP_samples.jsonl
│   └── ...
├── strategy_genes/               ← Layer 2 (现有，不变)
│   ├── conditions/
│   ├── actions/
│   ├── gene_index.json
│   ├── versions/                 ← v1.13 新增（版本快照）
│   │   └── v{timestamp}_{uuid}/
│   │       ├── manifest.json
│   │       ├── conditions/
│   │       ├── actions/
│   │       └── library.json
│   └── audit_log.jsonl           ← v1.13 新增（审核日志）
├── strategy_combinations/
│   └── library.json
└── evolution_snapshots.json
```

---

## 7. 配置管理

| 配置项 | 默认值 | 说明 |
|:---|:---|:---|
| `SHADOW_MIN_SAMPLES` | 10 | 影子验证最少样本数 |
| `SHADOW_PROMOTE_WIN_RATE` | 0.50 | 影子准入胜率门槛 |
| `SHADOW_MIN_WIN_RATE` | 0.30 | 影子淘汰胜率下限 |
| `SHADOW_MAX_CONSEC_LOSS` | 5 | 连续亏损淘汰数 |
| `L2_MIN_SAMPLES` | 100 | 实盘基因库准入N（现有不变） |
| `L2_MIN_ESS` | 0.5 | 实盘基因库准入ESS（现有不变） |
| `BACKTEST_HOLD_BARS` | 12 | 回测模拟持有bar数（4h×12=48h） |
| `BACKTEST_LOOKBACK` | 20 | 计算指标所需回看bar数 |
| `enable_gene_innovation` | True | 质变事件触发基因创新（v1.13） |
| `enable_gene_version_snapshot` | True | 新基因写入前自动快照（v1.13） |
| `enable_gene_audit_gate` | True | 三级审核门禁（v1.13） |
| `RELATIVE_IMPROVEMENT_FACTOR` | 1.1 | 相对提升系数：新ESS > 均值×此值（v1.13） |

---

## 8. 错误处理

### 8.1 异常场景

| 场景 | 处理策略 |
|:---|:---|
| 策略文档格式不合规 | skip + log，不阻塞其他文档 |
| expression 解析失败 | 标记 `status="parse_error"`，不进候选区 |
| 回测数据不足 | 记录 N=触发次数，不够时不准入 |
| 影子验证写入失败 | FAIL-OPEN，不影响交易 |
| 基因入库写入失败 | FAIL-OPEN，基因留在影子区 |

### 8.2 降级机制

```
BTC回测可用 → 快速积累样本 → 正常流程
     ↓ 不可用
实盘自然积累 → 慢速但安全 → 正常流程
     ↓ RAG不可用
策略知识不影响交易 → 交易正常运行 → 无降级需要
```

---

## 9. 扩展性设计

### 9.1 如何添加新策略知识基因

1. 在 `2-KNOWLEDGE/1-TRADING/经典模式/` 新增策略文档（含触发条件章节）
2. 运行 `convert_knowledge_to_candidate()` 生成 JSON 到 `candidates/`
3. 等待回测或实盘触发，样本自动记录到 `shadow_validation/`
4. 达到门槛后自动准入或淘汰

### 9.2 与 RAG 检索的协同

未来可在 RAG 检索到经典策略文档时，同时触发对应候选基因的样本计数+1，实现"知识检索→基因验证"联动。当前不实现，留后续波次。

---

## 10. 与传统金融的对应

| 量化流程 | 本系统对应 | 评估 |
|:---|:---|:---|
| 因子假设 | 策略知识文档 | 百年验证的经典理论 |
| 因子工程化 | GeneCandidate expression | 规则量化为可计算表达式 |
| 纸面交易验证 | 影子验证区（影子模式） | 只记录不干预，安全 |
| 小仓位实盘试错 | 影子验证通过→实盘基因库 | ESS 权重自动调整 |
| 正式因子配置 | top_combinations_by_ess | 按 ESS 降序自动排名 |
| 因子退役 | gmax×0.5 | ESS 持续下降自然淘汰 |

---

## 11. 执行计划

| 阶段 | 内容 | 前置条件 |
|:---|:---|:---|
| **Step 1** | RAG 代码确认完好（无需恢复） | ✅ 已完成 |
| **Step 2** | 创建 7 个候选基因 JSON（candidates/） | ✅ 已完成 |
| **Step 3** | 用 BTC 回测数据跑影子验证 | ✅ 已完成（1500 bar，8 个月） |
| **Step 4** | 通过影子验证的基因→实盘影子模式 | ✅ 5 个基因已 promote |
| **Step 5** | 积累到 N≥100→正式入库 | ⏳ 自然积累 |
| **Step 6** | ShadowRL Phase3 自动激活 | ✅ 3104 样本≥2000，已激活 |
| **Step 7** | REINFORCE 策略训练 | ✅ train_policy 已实现 |
| **Step 8** | 趋势跟踪+网格+RegimeGate 落地 | ✅ 665 测试全绿 |

### 11.1 影子验证回测结果（2026-09-11 更新）

BTC 4H 1500 bar 回测（2026-01-04 至 2026-09-11，8 个月），总样本 3104：

| 基因 | N | 胜率 | 平均PnL | 方向 | 状态 |
|:---|:---|:---|:---|:---|:---|
| CD-ADX-GT25-TREND | 888 | 47% | +0.08% | long | ⏳ |
| CD-BOLL-WIDTH-NARROW | 757 | 50% | -0.20% | long | ⏳ |
| CD-ADX-LT25-RANGE | 491 | 50% | -0.15% | long | ⏳ |
| CD-ATR-EXPANDING | 303 | 53% | +0.75% | long | ✅ promote |
| CD-DONCHIAN-10-BREAK | 177 | 42% | -0.21% | long | ⏳ |
| CD-DONCHIAN-20-BREAK | 112 | 39% | -0.19% | long | ⏳ |
| CD-DONCHIAN-55-BREAK | 67 | 31% | -0.36% | long | ⏳ |
| CD-KNOW-ICT-ORDERBLOCK | 100 | 55% | +0.46% | long | ✅ promote |
| CD-NECKLINE-BREAK | 62 | 53% | +1.14% | short | ✅ promote |
| CD-KNOW-HEAD-SHOULDERS | 45 | 56% | +0.78% | short | ✅ promote |
| CD-KNOW-DARVAS-BOX | 43 | 30% | -0.08% | long | ⏳ |
| CD-KNOW-LIVERMORE-PP | 23 | 39% | +0.25% | long | ⏳ |
| CD-KNOW-VWAP-REVERSION | 19 | 37% | -1.00% | long | ⏳ |
| CD-KNOW-MOMENTUM-BREAK | 17 | 59% | +2.64% | long | ✅ promote |
| CD-KNOW-WYCKOFF-SPRING | 0 | - | - | long | ⏳ |

关键发现：
- 5 个基因已 promote（ATR 扩张、ICT OrderBlock、颈线跌破、头肩顶、动量突破）
- 颈线跌破做空信号 PnL +1.14%（顶部下跌识别有效）
- 动量突破 PnL +2.64%（最高收益）
- ShadowRL Phase3 已激活（3104 样本≥2000 阈值）

### 11.2 ShadowRL 训练闭环验证（2026-09-11）

| 能力 | 状态 | 说明 |
|:---|:---|:---|
| 样本记录 | ✅ | 3104 条 (s,a,R,s') 样本 |
| Phase3 自动激活 | ✅ | ≥2000 样本触发 |
| REINFORCE 训练 | ✅ | SimplePolicy 纯 numpy 实现 |
| 策略预测 | ✅ | predict() → 动作概率 |
| Beta 参数更新 | ✅ | alpha=985, beta=1017 |
| Thompson 采样 | ✅ | Beta 分布采样 |
| gmax 变异 | ✅ | ±0.01~0.05 随机扰动 |
| FAIL-OPEN | ✅ | 训练异常→降级返回 |

### 11.3 RAG 热路径状态确认

| 组件 | 行号 | 状态 |
|:---|:---|:---|
| `_RAG_CLIENT` / `_RAG_EXECUTOR` | L95-97 | ✅ 存在 |
| `_rag_hotpath_lookup()` | L386-429 | ✅ 存在 |
| `_rag_record_to_memory()` | L432-446 | ✅ 存在 |
| `_distill_trade_to_knowledge()` | L453-496 | ✅ 存在 |
| `_rag_feedback_on_close()` | L523-583 | ✅ 存在 |
| 接入点A: `[RAG-PRE-OPEN]` | L13208 | ✅ 今日26次调用 |
| 接入点B: `[RAG-PRE-EVO-OPEN]` | L8924 | ✅ 今日1次调用 |
| 接入点C: `[RAG-PRE-EXIT]` | L9535 | ✅ 今日351次调用 |

> **部署模式说明**：自进化监控（`yijing_monitor`）为 **oneshot 脚本**，非持久 daemon。
> - **本地（macOS）**：由 launchd 定时调度执行 `python3 -m scripts.memory_l4.yijing_monitor`
> - **云端（Linux）**：由 `yijing-monitor.timer`（systemd）每 4 小时触发 `yijing-monitor.service`（Type=oneshot）
> - 每次执行完成健康检查 → 自进化学习 → PR 评论 → 飞书汇总后退出

---

## 12. L3 路径计算层 — HJB/变分法最优路径求解器（v1.5 新增）

### 12.1 模块定位

L3 路径计算层是自进化系统 AGI Core 的数学核心，对齐架构图"L3 路径计算层（新增·多路径+最优）"设计。本章节记录 Phase 2.6 HJB/变分法求解器的技术实现。

**代码路径**: `dreambuddy_evolution/core/hjb_solver.py`

### 12.2 架构层级

```
L3 路径计算层
├── 多路径蒙特卡洛采样 (PathIntegralEngine.sample_paths)  — 已有
├── 路径阻力计算 (PathIntegralEngine.compute_action)      — 已有
├── 最优路径求解
│   ├── Level 1: HJBPathSolver.solve()                    — v1.5 新增
│   ├── Level 2: VariationalPathOptimizer.optimize()     — v1.5 新增
│   └── Level 3: PathIntegralEngine.find_least_resistance_path() — 已有 argmin 兜底
└── 统一入口: solve_optimal_path() 三级降级链 (HC-AGI-17)  — v1.5 新增
```

### 12.3 HJBPathSolver 数学原理

**HJB PDE 离散化**:

```
连续: ∂V/∂t + min_u { L(s,u) + ∇V·f(s,u) } = 0
离散: V(p,t) = min_u { L(p,u)·dt + Σ_{p'} P(p→p'|u)·V(p',t+dt) }
```

- **状态空间**: 价格 p ∈ [p_min, p_max] × 时间 t ∈ [0, T]
- **策略空间**: u ∈ {long, short, wait}
- **终端条件**: V(:, T) = 0（无仓位代价为 0）
- **转移概率**: GBM 对数收益率高斯窗 ±2σ 截断
- **Lagrangian**: 对齐 level0_path_cost.py 的 R_up/R_down/R_smooth·R_reflexivity

### 12.4 VariationalPathOptimizer 数学原理

**变分法梯度下降**:

```
作用量: S[γ] = Σ_i L(γ_i, Δγ_i)
梯度:   ∂S/∂γ_i ≈ (S(γ+ε·e_i) - S(γ-ε·e_i)) / (2ε)    （中心差分）
更新:   γ_{k+1} = γ_k - η·∇S
约束:   起点 anchoring γ[0]=const, 价格 clip(p_min, p_max)
```

- `compute_action` 严格复用 PathIntegralEngine 公式（α·成本+β·风险+γ·不确定性）
- 梯度裁剪 [-10, 10] 防爆炸

### 12.5 硬约束

| 约束 | 含义 | 代码位置 |
|:---|:---|:---|
| HC-AGI-15 | HJB 网格分辨率下限（价格≥32, 时间≥16） | `HJBPathSolver.MIN_PRICE_GRID/MIN_TIME_GRID` |
| HC-AGI-16 | 收敛阈值 1e-6 持续≥3轮 | `CONVERGENCE_TOL/CONVERGENCE_ROUNDS` |
| HC-AGI-17 | 异常强制降级到 argmin（FAIL-OPEN 不可跳过） | `solve_optimal_path()` 三级降级链 |

### 12.6 集成点

| 集成位置 | 文件 | 行号 | 说明 |
|:---|:---|:---|:---|
| DeepReasoningEngine | `engines/deep_reasoning_engine.py` | L302-347 | `find_min_resistance_path` 优先 HJB，FAIL-OPEN 降级 argmin |
| EvolutionPipeline | `evolution_pipeline.py` | L1602-1606 | `_select_optimal_path` 注入 HJB 值函数（30%/70% 可切换；`enable_hjb_dominant=True` 时 70%） |
| AGI 开关 | `agi_config.py` | L49-50 | `enable_hjb_solver` + `enable_variational_opt` |

### 12.7 哲学差距分析 — "主要矛盾→阻力最小"逻辑链

**哲学逻辑链**: 多路径(矛盾) → 识别主要矛盾 → 趋势延续性 → 回测/小仓验证 → 最小阻力

| 环节 | 实现度 | 差距 |
|:---|:---:|:---|
| ①多路径=多矛盾 | 85% | 路径间并行收集，无对抗/共振分析 |
| ②识别主要矛盾 | **30%** | **核心断裂**: 独立评分取最高，非矛盾间比较识别主导者 |
| ③趋势延续性 | 40% | trend_strength/ADX 未回流路径发现层 |
| ④回测+小仓验证 | 50% | 验证结果未回流闭环 |
| ⑤最小阻力计算 | 70% | HJB Lagrangian 未融入矛盾强度调制 |

**核心结论**: 数学算法层完备，但哲学意图层存在核心断裂 — 当前是"所有矛盾平均化下求最小阻力"，不是"识别出的主要矛盾下求最小阻力"。

**完善方案**: 详见 [SPEC-主要矛盾识别与最小阻力路径设计.md](../SPEC-主要矛盾识别与最小阻力路径设计.md)

---

## 13. 基因创新治理 — 版本控制与三级审核门禁（v1.13 新增）

### 13.1 设计目标

解决基因创新上线的风险问题：
1. **可回退**：新基因写入前自动快照，表现变差可一键回滚
2. **可审核**：三级门禁过滤噪声/不合格基因
3. **可追溯**：审核日志记录所有通过/拒绝决策

### 13.2 版本控制 (GeneVersionManager)

**文件**: `adapters/gene_version_manager.py`

**快照结构**:
```
strategy_genes/versions/
└── v{timestamp}_{uuid}/
    ├── manifest.json      # {version_id, timestamp, n_genes, trigger_source, note}
    ├── conditions/        # 完整复制
    ├── actions/           # 完整复制
    └── library.json       # 完整复制
```

**核心方法**:

| 方法 | 签名 | 说明 |
|:---|:---|:---|
| `snapshot` | `(trigger_source: str, note: str = "") → str \| None` | 快照当前基因库，返回 version_id |
| `rollback` | `(version_id: str) → bool` | 回滚到指定版本。**回滚前自动快照当前状态**，防止误操作丢数据 |
| `list_versions` | `() → list[dict]` | 按时间倒序返回所有版本元数据 |

**触发时机**: `GeneInnovationEngine.write_gene_to_library()` 写入新基因**之前**自动调用 `snapshot()`。

### 13.3 三级审核门禁 (GeneAuditGate)

**文件**: `adapters/gene_audit_gate.py`

| 门禁 | 校验内容 | 拒绝条件 | 目的 |
|:---|:---|:---|:---|
| 1. Schema | 符合 `schemas/condition.json`（`additionalProperties: false`） | 字段缺失/多余/类型错误 | 防止 bad_genes 类型错误（历史 38310 条） |
| 2. 统计 | N ≥ 100 且 ESS ≥ 0.5 | 样本不足或效果差 | 防止小样本噪声基因 |
| 3. 相对提升 | 新 ESS > 现有均值 × 1.1 | 新基因不比现有好 | 确保创新有价值而非退化 |

**审核结果**:
```python
{
    "passed": bool,
    "gates": {
        "schema": {"passed": bool, "reason": str},
        "statistical": {"passed": bool, "reason": str},
        "relative": bool,
    },
    "reason": str,  # 综合原因
}
```

**审核日志**: `strategy_genes/audit_log.jsonl`，每条记录包含 timestamp/gene_id/passed/reason。

### 13.4 写入流程

```
候选基因 → validate_candidate (门禁2: N/ESS)
         → write_gene_to_library
              ├─ audit() 门禁1(Schema) + 门禁3(相对提升)
              │   └─ 未通过 → return False + 写 audit_log
              ├─ snapshot() 版本快照
              └─ 写入 conditions/{gene_id}.json
```

### 13.5 触发链路

```
CrossValidationGate.evaluate()
    → quality_change = {"detected": True, ...}
    → evolution_pipeline._select_optimal_path()
         → FTCEvolutionBridge.run_gene_innovation()
              → detect_anomalies → validate_candidate → write_gene_to_library
```

### 13.6 回滚操作示例

```python
from dreambuddy_evolution.adapters.gene_version_manager import GeneVersionManager

mgr = GeneVersionManager()
versions = mgr.list_versions()          # 查看所有版本
mgr.rollback(versions[0]["version_id"]) # 回滚到上一版（自动先快照当前）
```

## 14. 维度数据生命周期（Dimension Data Lifecycle，v1.15 新增）

> 背景：C6/C7/news 三个外生维度长期「训练无效果」，根因在数据链路而非模型结构。本节固化维度从采集到门禁的口径。

**链路**：18 采集 → 19-DAL 落库（按 `source`）→ 因子面板导出（维度源白名单）→ 归一化（PIT / 滚动分位 / z-score）→ 训练窗切分（维度起点对齐）→ 模型消费 → OOS 评估门禁。

| 环节 | 关键口径 | 反模式（禁止） |
|:---|:---|:---|
| 采集/落库 | 同 metric 保留 `source`，查数按 source 白名单/优先级 | `query_metric_by_time` 不按 source → LSR/ETF 多源混排 |
| 面板导出 | 按「维度源白名单」导出全部指标，而非仅 36 因子清单 | 只导清单 → 漏 bgeometrics/deribit/mempool/defillama 等 |
| 归一化 | 慢变量用长窗口分位；跨市场用收益率变化；PIT 用发布时点 | 训练段常量列整列置 0 后仍当有效因子 |
| 训练窗 | 维度从自身首个有效点做 walk-forward（`dim_train_start`） | 统一前 70% → 新维度全被推入 OOS |
| 评估 | horizon 匹配维度语义（估值 5–20d、广度 1–5d、新闻 6–48h） | 用单一 20h 评估慢变量、忽略重叠样本 |
| 门禁 | 维度 IC 的 bootstrap CI 不含 0 且跨区间同号；消融 ΔSharpe>0 | 训练段无样本时靠加大正则「制造」效果 |

**现状**（2026-12-04）：C6 `halving_cos` 在 2017+ 日线上通过 FDR，但 253 天模型/组合层验证均无可用增益；overlay 须 ≥4 年跨周期 OOS 后重验。news 可由 odaily 归档回填，原训练窗覆盖 90/90 天；C7 dominance 仅 27 天且无法由现有数据派生，本轮训练排除，C7 仅保留长历史 `stablecoin_total`。详见
[SPEC-DimensionMoE-20261203.md](./SPEC-DimensionMoE-20261203.md) §8.4、
[news 回填研究](./RESEARCH-20261204-news-backfill.md)、
[C6 overlay 结果](./RESULT-20261204-C6-overlay.md) 与
[C7 dominance 研究](./RESEARCH-20261204-c7-dominance.md)。

**云端候选训练隔离**：候选 ckpt 必须写入独立路径，禁止覆盖 `neural_sde_v1.pt`；news 回填只写 2026-10-01 前的 `social_volume/news_count_24h` 空档，使用发布时刻小时桶、id 去重与幂等写入，写前备份生产库。OOS 门禁须同时比较 online/prod、冻结 benchmark、candidate 并做逐维消融；候选只有在 Sharpe、MDD、换手全面优于基线且在线不退化时才允许 promote。周期重训只生成新候选并滚动复验，不自动上线。

---

## 15. 八维动态力学目标态对齐（v1.17 新增，规划中）

> **状态**：CONDITIONAL 规划目标态，**不是现行实现**。仅允许 Phase 1 只读审计；生产接入、训练、部署、ckpt 替换和 promote 均 NO-GO。
> **上游文档**：[SPEC v0.2](../SPEC-20261205-八维动态力学与最小阻力闭环-v0.2.md) · [Plan v0.2](../PLAN-20261205-八维动态力学与最小阻力闭环-v0.2.md) · [评审报告](./SPEC-REVIEW-20261205-八维动态力学闭环-v0.2.md) · [架构图](./ARCH-20261205-八维动态力学闭环.svg)

### 15.1 与现有技术设计的落点关系

新方案不新建平行路径系统，而是补齐本文已有两节的上游与调制环节：

| 本文现有章节 | 现行能力 | 新方案补充 | 关系 |
|---|---|---|---|
| §12 L3 路径计算（HJB/变分/argmin） | `hjb_solver.py`、`PathIntegralEngine`、`solve_optimal_path()` 三级降级 | 候选路径由八维状态与主矛盾情景生成；`J(path)` 消费随时间变化的阻力场 | **扩展输入与目标函数**，求解器与 HC-AGI-15/16/17 不变 |
| §12.7 哲学差距 ② 主矛盾识别（30%） | 路径独立评分取最高，非矛盾间比较 | `pre_path_pc[t]` 只由 t 及以前八维状态识别主要对立维度；路径生成后再做 `post_path_check` | **直接关闭该断裂**；同 tick 禁止互相回写 |
| §12.7 哲学差距 ⑤ HJB 未融入矛盾强度（70%） | Lagrangian 使用 R_up/R_down/R_smooth·R_reflexivity | 阻力组成显式拆分矛盾强度、轨迹不稳定性和数据不确定性，且唯一计权 | **扩展 Lagrangian 分量**；不得重复计权 |
| §14 维度数据生命周期 | source 白名单、PIT、维度起点 walk-forward、逐维门禁 | 增加逐标的 `symbol × dim × time` 真实覆盖台账、vintage/revision、五类时间戳和 donor 拒绝规则 | **收紧 §14 口径**，不替代现有归一化与门禁 |
| §2.1 三层准入 / §13 基因治理 | 候选区→影子→实盘，快照回滚与三级门禁 | 无改动 | **不涉及**，基因准入与 CS 公式保持原样 |

### 15.2 新增状态契约与硬边界

- 状态对象：`State[s,d,t]` 同时保留 raw/smoothed/estimated、运动学量、availability/quality/freshness、source、补维置信度和 `as_of/snapshot_id`。
- 数据来源优先级：own → 白名单 peer/leader 公共分量 → unavailable/Shared 回退；补维不增加本标真实观测。
- C3/C6 原值、标准化值及全部派生值**禁止** donor 代填；C1 本标合约事实同样不得伪造。
- 唯一决策入口：HJB 只选路径，`d_star` 只定方向，ESS 只做一致性门；决策输出 `direction`，与 `FinalDecisionSignal.action` 分离。
- 现行 `level0_path_cost.py` 的 `d_star` 语义、`enable_dstar_path_override=False` 默认、22 网关与 13 风控 veto/执行职责均不变。

### 15.3 与现有硬约束的兼容性

| 现有约束 | 新方案是否改变 | 说明 |
|---|---|---|
| HC-AGI-15/16/17（网格下限/收敛/FAIL-OPEN 降级） | 否 | 新方案只改变候选与 Lagrangian 输入，降级链保持 |
| §1.4 策略知识不进 CS 公式 | 否 | 新方案不新增 CS 项 |
| §13 基因版本快照与三级审核 | 否 | 八维状态不写入基因库 |
| §14 云端候选训练隔离、禁止覆盖 `neural_sde_v1.pt` | 否，且强化 | 新状态/补维/MoE/路径模型版本不得自动 promote |
| FAIL-OPEN 铁律 | 否 | 缺维、补维失败、质量不足一律降级，不伪造观测 |

### 15.4 文档与实施边界

- 总架构职责映射见 [ARCH §17](./ARCH-20261204-23域设计架构与信号决策梳理.md#17-总架构对齐与八维动态力学目标态2026-12-05)；本文只记录技术设计落点，不重复全局分层。
- Phase 1 只读审计产物（覆盖/PIT/donor/计权台账）完成前，不进入 Phase 2 力场与路径诊断。
- 任何改变 §12 集成点、§14 归一化口径或 §13 基因写入的设计，均须重新评审并更新本文档版本。

---

## 变更记录

| 版本 | 日期 | 变更内容 |
|:---|:---|:---|
| v1.0 | 2026-09-10 | 初始版本：三层准入设计、知识→基因转换、影子验证逻辑、BTC回测驱动 |
| v1.1 | 2026-09-10 | 补充：影子验证回测结果、RAG热路径状态确认、执行计划更新 |
| v1.2 | 2026-09-11 | 更新：1500 bar 扩展数据（8个月）、3104 样本 ShadowRL Phase3 激活、REINFORCE 训练闭环、5 基因 promote、趋势跟踪+网格+RegimeGate 落地、665 测试全绿 |
| v1.3 | 2026-09-11 | 更新：P2 CBR 扩展（pattern+case_type）、P3 AGI 模块懒初始化接入 pipeline（CausalEngine/SignatureEngine/PathIntegralEngine/UncertaintyQuantifier/MetaCognitionGate）、692 测试全绿、技术债务全部清零 |
| v1.5 | 2026-09-11 | 新增：§12 L3 路径计算层 HJB/变分法最优路径求解器、HC-AGI-15/16/17 硬约束、哲学差距分析、715 测试全绿 |
| v1.13 | 2026-10-07 | 新增：§13 基因创新治理（GeneVersionManager 版本快照/回滚 + GeneAuditGate 三级审核门禁 + FTCEvolutionBridge 接入质变事件）、6 治理测试全绿 |
| v1.15 | 2026-12-03 | 新增：§14 维度数据生命周期（采集→DAL→导出→归一化→训练窗→门禁口径）；登记 SPEC-DimensionMoE 与 RESEARCH-20261203 |
| v1.16 | 2026-12-04 | 更新：§14 三 Agent 数据结论与云端候选训练隔离；news 可回填、C6 待跨周期复验、C7 dominance 排除训练 |
| v1.17 | 2026-12-05 | 新增：§15 八维动态力学目标态对齐（CONDITIONAL）——映射 §12 L3 路径层与 §14 数据生命周期，明确关闭 §12.7 主矛盾/HJB 调制差距，登记 HC-AGI 与基因准入不变；仅规划，不改生产行为 |
