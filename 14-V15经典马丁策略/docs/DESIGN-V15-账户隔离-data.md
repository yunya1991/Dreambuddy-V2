# DESIGN-V15-账户隔离-data（数据消费图）

> 关联计划：[PLAN-V15-账户隔离与波动率止盈.md](./PLAN-V15-账户隔离与波动率止盈.md)
> 单位约定：价格=USDT；比例字段（`take_profit_pct`/`pnl_pct`）=小数（0.04=4%）；`atr_pct`=百分数（如 1.8 表示 1.8%）

```mermaid
flowchart LR
  subgraph 数据源["数据源"]
    K1["OKX 4H K线<br/>limit=1500"]
    K2["OKX ticker / mark_px"]
    K3["OKX fills（成交明细）"]
  end

  subgraph 采集["采集"]
    C1["lib/market_data.py<br/>producer"]
    C2["strategy_params.calc_atr_pct<br/>输出 atr_pct(%)"]
  end

  subgraph 决策["决策（producer）"]
    D1["core/v15_trader.py<br/>TP_pct=clamp(TP_K×atr_pct/100,0.04,0.08)×tp_mult"]
    D2["时间衰减<br/>0–24h 保持；24–72h 线性→0.04；>72h 固定 0.04"]
    D3["加仓判定<br/>APPON 档距不变（本次不改）"]
  end

  subgraph 执行["执行（writer）"]
    E1["lib/okx_client.py place_order<br/>tag=v15martin"]
    E2["加仓网格 limit<br/>tag=v15addongrid"]
    E3["OCO 止盈<br/>tag=v15martintp"]
  end

  subgraph 存储["存储 / 产物键"]
    S1["data/v15_state.json<br/>positions[coin].take_profit_pct / original_tp_pct"]
    S2["data/trade_history.json<br/>pnl_pct / exit_reason"]
    S3["logs/v15/v15_YYYYMMDD.log"]
    S4["data/backtest_tp_{A,B,C}.json（新增）"]
  end

  subgraph 对账["对账（本次改造点）"]
    R1["fills → exit_price<br/>真实成交价替代快照价"]
    R2["剔除测试夹具<br/>pnl_usdt=-60000 / hold=0"]
  end

  subgraph 服务["API"]
    P1["GET /api/v15-ct/status"]
    P2["GET /api/v15-ct/account-overview"]
    P3["GET /api/v15-ct/decisions"]
  end

  subgraph 消费["前端 / 监控（consumer）"]
    F1["3.1-FRONTEND V15 面板"]
    F2["15 监控告警 ScreenAdapter / V15Adapter"]
  end

  K1 --> C1 --> C2 --> D1
  K1 --> D3
  D1 --> D2 --> E1
  D3 --> E2
  D2 --> E3
  E1 --> S1
  E3 --> S1
  S1 --> S3
  K3 --> R1 --> S2
  R2 --> S2
  S1 --> P1
  S1 --> P2
  S1 --> P3
  P1 --> F1
  P2 --> F1
  P3 --> F2
  D1 --> S4
  S4 --> F1

  降级1["API 失败 → 保留 state，不判外部平仓"] -.-> S1
  降级2["ATR 缺失 → 回退 BASE_TP_PCT=0.04"] -.-> D1
  降级3["SL 非法 → 仅挂止盈（本次保留）"] -.-> E3
  降级4["fills 缺失 → 沿用快照价并标 estimated"] -.-> R1
```

## 字段与单位契约

| 字段 | 位置 | 单位 | producer | consumer |
|---|---|---|---|---|
| `take_profit_pct` | v15_state.positions | 小数 | v15_trader | okx_client / API |
| `original_tp_pct` | v15_state.positions | 小数 | v15_trader | 超时提 TP（×2 上限） |
| `atr_pct` | 内存/回测 | 百分数 | calc_atr_pct | TP 计算 |
| `pnl_pct` | trade_history | 小数 | 平仓路径 | 统计 / L4 |
| `exit_price` | trade_history | USDT | **本次改为 fills 成交价** | 统计 |
| `tag` | 交易所订单 | 字符串 | okx_client | 对账识别来源 |

## 数据一致性要求

1. 衰减后的 `take_profit_pct` 单调不增且 ≥ 0.04；每次更新需同步重挂 OCO（变化 > 0.5% 才重挂）
2. `trade_history` 中 `external_close` 必须能关联到 fills（`ordId`/`tradeId`），否则标 `estimated=true`
3. 回测 A/B/C 三份 JSON 需共用同一份 K 线缓存指纹（避免数据漂移）
