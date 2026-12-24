# DESIGN — 信息汇聚→检索→推理→标注 数据消费图（v0.1）

> 配套 SPEC：[SPEC-20261224-信息汇聚检索推理标注统一闭环-v0.1](./SPEC-20261224-信息汇聚检索推理标注统一闭环-v0.1.md)
> 日期：2026-12-24　｜　性质：评审输入（非实现）

---

## 1. 主链路：源 → 采集 → 存储 → 产物键 → API → 前端

```mermaid
flowchart LR
    subgraph P1["数据源"]
        direction TB
        DS1["FRED / ALFRED vintage"]
        DS2["OKX / Binance 衍生品"]
        DS3["CoinGlass / CoinMetrics / UTXO"]
        DS4["Jin10 / CLS / Odaily / CryptoPanic"]
        DS5["Polymarket / Kalshi"]
        DS6["yfinance / ETF flow / CFTC COT"]
    end

    subgraph P2["18 采集 producer"]
        direction TB
        CL["82 个 collector"]
        DR["DataRecord 契约校验 + 去重"]
    end

    subgraph P3["19 存储 producer 唯一写口"]
        direction TB
        ST1[("mm_metrics 长表")]
        ST2[("mm_events / mm_texts")]
        ST3[("mm_metric_release_calendar")]
        ST4[("mm_metric_vintages")]
        ST5[("pm_* 11 表")]
    end

    subgraph P4["23 材质化"]
        direction TB
        MT[("factor_panel_v1.db 只读快照")]
        AV["可用性 n_calendar_days>=250"]
    end

    subgraph P5["产物键 consumer 只读"]
        direction TB
        K1["**asset_frame.v1**"]
        K2["**retrieval_packet.v1**"]
        K3["**decision_packet.v1**"]
        K4["ring_output.v1 R1/R2/R3 既有"]
        K5["pool_analysis.v2 已有 不改<br/>类内层次聚类 + 跨类 G1"]
    end

    subgraph P6["API 只读"]
        direction TB
        API1["GET /api/visual/frame"]
        API2["GET /api/visual/retrieval"]
        API3["GET /api/visual/decision"]
        API5["GET /api/visual/pool 已有"]
        API6["GET /api/visual/eight-dim 已有"]
        API4["POST /api/tasks/{id}/records 65 已有"]
    end

    subgraph P7["前端 现有入口 不新开页面"]
        direction TB
        UI1["/dashboard/visual · 代币池 Tab<br/>类别 龙头 覆盖"]
        UI2["/dashboard/visual · 八维状态 Tab<br/>C1-C8 raw 锚 偏离"]
        UI3["65 标注台 标注卡 + 横切面卡片"]
    end

    DS1 --> CL
    DS2 --> CL
    DS3 --> CL
    DS4 --> CL
    DS5 --> CL
    DS6 --> CL
    CL --> DR
    DR --> ST1
    DR --> ST2
    DR --> ST3
    DR --> ST4
    DR --> ST5

    ST1 --> MT
    AV --> MT
    ST3 -.->|available_at 截断| K1
    ST4 -.->|vintage 标记| K1
    MT -.->|pivot as_of| K1
    ST1 -.->|类内相关 覆盖状态机 唯一来源| K5
    ST2 -.->|事件与正文| K2
    ST5 -.->|pm_link| K2
    K5 -.->|layer same_cluster| K1
    K1 -.-> K2
    K2 -.-> K3
    K4 -.->|p_mag| K3

    K5 --> API5
    K1 --> API6
    K1 --> API1
    K2 --> API2
    K3 --> API3
    API5 --> UI1
    API6 --> UI2
    API1 --> UI2
    API2 --> UI3
    API3 --> UI3
    UI3 --> API4
    API4 -.->|gold 回喂训练| K4
```

---

## 2. 字段与单位表（产物键 `asset_frame.v1`）

| 块 | 字段 | 单位 | 来源 | 缺失时 |
|---|---|---|---|---|
| price | `close` | 报价币种原值 | 行情 | `null` |
| price | `ret_1d/5d/20d` | 小数（0.0123 = 1.23%） | 派生 | `null` |
| price | `ma200_dev_pct` | 小数 | 派生 | `null` |
| price | `vol_20d_pct_rank` | [0,1] 分位 | 派生 | `null` |
| C1 | `etf_total_flow` | 美元 | 18 etf_flow | `null, mask=0` |
| C1 | `funding_rate` | 百分比 | 18 okx_derivatives | `null` |
| C1 | `long_short_ratio` | 比值（1.0 = 中性） | 18 long_short_ratio | `null` |
| C2 | `fear_greed` | 0–100 | 18 fear_greed | `null` |
| C3 | `active_addresses` / `tx_count_24h` / `hashrate` | 个/笔/TH·s⁻¹ | 18 blockchain_info | `null`（cov≈0.5） |
| C4 | `cpi_z_momentum` / `ppi_z_momentum` | z 值 | FRED | `null`（`pit_unsafe`） |
| C4 | `fed_funds` | 百分比 | FRED | `null`（`pit_unsafe`） |
| C6 | `mvrv` / `nupl` / `puell_multiple` | 倍数 / 无量纲 / 倍数 | 18 cycle_signals | `null` |
| C7 | `stablecoin_total` | 十亿美元 | 18 stablecoin_supply | `null` |
| C8 | `us10y` / `dxy_broad` / `vix` | 百分比 / 指数 / 指数 | FRED | `null`（`pit_unsafe`） |
| market_implied | `pm_implied_bps` | **基点**（100 = 1%） | 19 `pm_outcome_quotes` | `null, mask=0` |
| market_implied | `pm_liquidity` | 美元 | 19 `pm_market_snapshots` | `null` |
| cycle | `quadrant` | 枚举 4 值 | 29 cycle_regime | `unknown` |
| cycle | `quadrant_prob.*` | [0,1] 概率 | 29 cycle_regime | `null` |
| cycle | `c6_cycle_pos` | **[0,1]** 三年滚动分位均值 | 23 域 C6 三因子（算法见 SPEC §6.2） | `null`（非 null 因子 <2） |
| mask | `mask.<dim>` | 0/1 | builder | — |
| layer | `layer` | 枚举 anchor/leader/member | **3.1 `pool_analysis.v2`** | `member` |
| layer | `same_cluster` | true/false | **3.1 `pool_analysis.v2` intra_class** | `null` |
| lineage | `truncated_future_rows` | 行数 | builder | `0` |
| lineage | `analysis_ref` | 字符串 | builder | `visual_pool.v2#pool_analysis.v2` |
| lineage | `as_of` / `raw_as_of` | 交易日 EOD / 原始时间戳 | builder | `as_of` 必有 |
| retrieval | `text_evidence[].body` | ≤500 字 | 29 正文 join | `"unknown"` |
| retrieval | `text_evidence[].body_available` | 布尔 | 29 正文 join | `false`（**分层评估唯一切分变量**） |

---

## 3. producer / consumer 权责

```mermaid
flowchart TB
    P18["18 数据获取中心<br/>角色 producer 写"] --> P19["19 DAL<br/>角色 唯一存储"]
    P19 --> P23["23 材质化<br/>角色 快照 + 可用性判定"]
    P23 --> P29["29 事件驱动<br/>角色 consumer 只读 pivot"]
    P40["40 asset_classes<br/>角色 资产分层 SSoT"] --> P29
    P40 --> P31["3.1 前端 visual_pool.py<br/>角色 聚类池 producer"]
    P19 --> P31
    P31 -->|pool_analysis.v2| P29
    P29 -->|asset_frame 只读投影| P31
    P64["64 契约<br/>角色 标签口径 SSoT"] --> P65["65 标注系统<br/>角色 标注执行"]
    P29 -->|LabelTask payload| P65
    P65 -->|gold_*.jsonl| P29
    P19 -.禁止.-> P29
    P29 -.禁止写.-> P23
```

| 对象 | producer | consumer | 写权限 |
|---|---|---|---|
| `mm_metrics` / `pm_*` | 18 | 23 / 29 / 3.1 | 仅 18（云端 `sudo -u luke`） |
| `factor_panel_v1.db` | 23（快照同步） | 29 / 3.1 | 只读副本 |
| `asset_classes.py` / `asset_universe.json` | 40 | 29 / 3.1 前端 | 40 独占 |
| **`pool_analysis.v2`（聚类池）** | **3.1 前端 `visual_pool.py`** | **29（`layer`/`same_cluster`/`corr_cluster`）/ 代币池 Tab** | 3.1 独占，29 只读 |
| `label_schema.v1.json` | 64 | 65 / 各训练域 | 64 独占 |
| `asset_frame` / `retrieval_packet` / `decision_packet` | **29 域**（运行时 JSON，`runtime/{frames,packets,decisions}/`） | 3.1 代理 / 65 / 29 内部 | 29 独占；3.1 只 `readFile` 透传 |
| `/api/visual/{frame,retrieval,decision}` | **3.1 前端**（只读代理，见 SPEC §3.6） | 浏览器 | 零重算，不得在内联算统计 |

---

## 4. 降级分支（数据消费视角）

```mermaid
flowchart LR
    D0["请求 symbol + as_of"] --> D1{"面板有该键?"}
    D1 -->|否| D2["mask=0 reason=no_source<br/>整维剔除"]
    D1 -->|是| D3{"T0 当日有值?"}
    D3 -->|否| D4["value=null mask=1<br/>reason=missing_at_as_of"]
    D3 -->|是| D5{"timestamp > T0?"}
    D5 -->|是| D6["丢弃并计数<br/>truncated_future_rows+1"]
    D5 -->|否| D7["采用"]
    D7 --> D8{"pm 流动性够?"}
    D8 -->|否| D9["pm_implied 只做参考<br/>不进 analog 权重"]
    D8 -->|是| D10["计入 analog pm_implied_bps 0.20 权重"]
    D4 --> D11["返回 frame + degraded"]
    D2 --> D11
    D6 --> D11
    D9 --> D11
    D10 --> D11
```

**空态约定**：前端拿到 `degraded` 非空的 frame，**必须**渲染"降级"徽标并列出原因，禁止静默显示空白图表。
