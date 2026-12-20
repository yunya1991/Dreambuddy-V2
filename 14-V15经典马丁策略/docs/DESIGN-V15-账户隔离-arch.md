# DESIGN-V15-账户隔离-arch（架构链路图）

> 关联计划：[PLAN-V15-账户隔离与波动率止盈.md](./PLAN-V15-账户隔离与波动率止盈.md)
> 生成时间：2026-12-20

```mermaid
flowchart TB
  subgraph 入口层["入口层（硬约束：只允许云端下单）"]
    L1["云端 systemd timer<br/>v15-light-poll 300s"]
    L2["云端 systemd timer<br/>v15-orchestrator 900s"]
    M0["本地手工循环 pid 3718<br/>（本次立即停用）"]
    L9["本地 launchd v15_*<br/>（本次卸载禁用）"]
  end

  subgraph V15域["14-V15 经典马丁域（本次只改 tag/凭据）"]
    R["run.py<br/>poll_light / orchestrator"]
    TR["core/v15_trader.py<br/>信号→仓位→TP计算"]
    OC["lib/okx_client.py<br/>place_order / place_stop_loss_take_profit"]
    BT["core/v15_backtest.py<br/>三组 TP 对照（A/B/C）"]
  end

  subgraph 交易所["OKX 子账户（V15 专属，新建）"]
    A1["持仓（long_short_mode）"]
    A2["限价加仓网格<br/>tag=v15addongrid"]
    A3["OCO 挂单<br/>tag=v15martintp"]
    A4["市价开仓<br/>tag=v15martin"]
  end

  subgraph 其它域["其它域（本次不改策略代码，仅改账户/profile 配置）"]
    D11["11 域 polling_trader<br/>币池含 BTC/ETH/SOL/UNI/HYPE"]
    D12["12 域 market_data<br/>okx --profile screen_trade"]
    DAB["experiments/ab-trading<br/>screen_executor"]
    D6["6 域 dream-tactical-executor<br/>okx swap close"]
  end

  subgraph 写盘["写盘产物（单位：价格=USDT，比例=小数）"]
    S1["data/v15_state.json<br/>positions[*].take_profit_pct"]
    S2["data/trade_history.json<br/>pnl_pct"]
    S3["logs/v15/v15_YYYYMMDD.log"]
    S4["data/orchestrator_state.json"]
  end

  L1 --> R
  L2 --> R
  M0 -.立即停止（不再下单）.-> 本地禁用["本地无实盘进程<br/>pgrep run.py 为空"]
  L9 -.卸载.-> 本地禁用
  R --> TR --> OC
  OC -->|market 开仓 tag=v15martin| A4
  OC -->|limit 加仓 tag=v15addongrid| A2
  OC -->|oco 止盈 tag=v15martintp| A3
  A4 --> A1
  A2 --> A1
  A3 --> A1
  TR --> S1
  TR --> S2
  TR --> S3
  R --> S4
  BT -.只读回测.-> S2

  D11 -.越界点①：同账户扫平 V15 仓位.-> A1
  D12 -.越界点②：同 profile 共用 key.-> A1
  DAB -.越界点③：reduceOnly 市价平仓 tag=CLI.-> A1
  D6 -.越界点④：okx swap close.-> A1
```

## 本次不改（必须标注）

| 模块 | 现状 | 本次 |
|---|---|---|
| 入场信号（fib/波浪/时机评分） | 已上线 | 不改 |
| 加仓金字塔（ADDON1~4） | 0.05/0.10/0.20/0.35 | 不改 |
| BTC 风向标 regime 止损 | 非 BTC 加密唯一止损来源 | 不改（用户决策：不做止损接线） |
| 分层超时 + FIX-B 硬闸 | 30h/37.7h、硬闸×3 | 不改 |
| OCO 只挂止盈的降级路径 | SL 非法时仅挂 TP | 不改（同上） |

## 越界点（P0 风险）

1. 11 域 `polling_trader`：同 API key、币池与 V15 重叠 5 个，`tag=yijingsim` 与 V15 默认 tag 完全相同
2. 12 域：`data/market_data.py:49` 使用 `okx --profile screen_trade`
3. experiments/ab-trading：`screen_executor.py` 用同一 profile，`reduceOnly` 市价平仓
4. 6 域：`scripts/okx_cli.py` 封装 `okx swap close`

> 结论：不改这 4 个越界点，V15 的 tag 唯一化 + 子账户隔离无法形成闭环。
