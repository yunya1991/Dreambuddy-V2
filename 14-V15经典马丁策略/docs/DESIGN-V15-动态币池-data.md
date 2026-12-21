# DESIGN-V15-动态币池 · 数据消费图

> 配套：[SPEC-V15-动态币池-季度刷新.md](./SPEC-V15-动态币池-季度刷新.md) v0.5
> 日期：2026-12-21

## 1 · 端到端数据流

```mermaid
flowchart LR
    subgraph 源["数据源（全部只读）"]
        S1["40/config/asset_universe.json<br/>asset_universe.v1<br/>classes.crypto + classes.us_stock"]
        S3["11 BDSM 快照<br/>coins.SYM.valuation_v2（仅加密）"]
        S4["14 data/shadow/select_*.jsonl<br/>tech_conf 历史（≥20 交易日）"]
        S5["14 data/v15_state.json<br/>positions（仅云端可信）"]
        S6["14 v15-api<br/>/api/v15-ct/decisions?symbols=<br/>美股 tech_conf（HTTP 只读）"]
    end

    subgraph 采["采集（scripts/refresh_coin_pool.py）"]
        C1["R1 宽池<br/>crypto: ∩ okx ∩ martin_safe"]
        C1S["R1-stock<br/>us_stock: ∩ okx ∩ martin_safe"]
        C2["R2 估值<br/>V≥0.2 且 tier∈{L1,L0.5}"]
        C2S["R2-stock<br/>不施加（val_uncovered）"]
        C3["R3 技术否决<br/>阶段A 不施加 / 阶段B 中位数≥60"]
        C4["R4 配额<br/>crypto 15 席（tier,V）"]
        C4S["R4-stock<br/>stock 5 席（tech_conf 降序）"]
        C5["R5 持仓并入 + 稳定序"]
    end

    subgraph 存["产物键"]
        K1["data/v15_coin_pool.json<br/>schema=v15_coin_pool.v1<br/>pool=加密 · watchlist=美股 · quota"]
        K2["data/pool_history/YYYYQn.json"]
    end

    subgraph 用["消费方"]
        U1["token_pool_loader<br/>→ COINS（只读 pool）"]
        U2["coin_ranker [不改]<br/>tier 组序 + V 降序"]
        U3["v15_trader 开仓<br/>budget_multiplier"]
        U4["v15_trader 持仓管理<br/>for coin in COINS [不改]"]
        U5["v15-api /decisions<br/>pool ∪ watchlist（展示）"]
        U6["BFF v15_cycle_valuation<br/>P3=加密货币 · P4=并集"]
    end

    S1 --> C1 --> C2 --> C3 --> C4 --> C5 --> K1
    S1 --> C1S --> C2S --> C4S --> K1
    S4 --> C3
    S5 --> C5
    S6 --> C4S
    C5 --> K2
    K1 --> U1 --> U2 --> U3
    U1 --> U4
    K1 --> U5 --> U6
```

> `alloc_params.v2.json`（`saa` / `rel_delta`）**不在本链路**：它是 `allocation_reader` → `k_class` 的输入，与"选哪些币"无关。
> **红线（A27）**：`watchlist` 只出现在展示侧（U5/U6），`token_pool_loader` 与下单链路只读 `pool`。

## 2 · 字段与单位

| 字段 | 来源 | 单位 / 值域 | producer | consumer |
|---|---|---|---|---|
| `classes.crypto.members` | 40 域导出 | 币种符号列表（23 个） | 40 (`export_asset_universe.py`) | 刷新脚本 |
| `classes.us_stock.members` | 40 域导出 | 美股符号列表（28 个，SSoT，14 域不硬编码） | 40 | 刷新脚本（R1-stock） |
| `source_sha256` | 40 域导出 | 64 位十六进制（源码指纹） | 40 域 | 刷新脚本（漂移检测） |
| `source_mtime` | 40 域导出 | ISO 时间；必须 ≥ `asset_classes.py` 的 mtime | 40 域 | 刷新脚本（`universe_stale`） |
| `V` | `valuation_reader` | 无量纲，`[-1, 1]`，正=低估 | 11 域快照 | 刷新脚本 / `coin_ranker` |
| `fundamental_valuation_percentile` | 11 域快照 | `0–100`（历史分位） | 11 域 | `valuation_reader` |
| `tier` | `valuation_reader` | 枚举 `L1 / L0.5 / L2 / L3 / null` | 14 | 刷新脚本 / 排序 |
| `tech_conf` | `data/shadow/select_*.jsonl` | `0–100`，近 20 交易日中位数；无历史时阶段 A 不施加 | 14（影子日志） | 刷新脚本（仅否决） |
| `environment` | 刷新脚本自算 | `{capital_mode, host}`；`host=socket.gethostname()` | 14 | 写盘闸门（N3） |
| `rel_delta` | 40 域 allocation_plan | 比率（`0.2167` = +21.67%），**非百分点**；本链路不消费 | 40 域 | `allocation_reader` |
| `k_class / k_coin / k_global` | reader / ranker | 无量纲，`k_class∈[0.7,1.3]`（可配）、`k_coin∈[0.8,1.2]` | 14 | `capital_manager` |
| `pool` | 刷新脚本 | 币种列表，**members 声明序**（稳定序） | 14 | `token_pool_loader` |
| `selected[].rank` | 刷新脚本 | 整数，1=最优；仅审计，不参与运行期排序 | 14 | 人 / 前端（预留） |
| `carried_over` | `data/v15_state.json` 的持仓键 | 币种列表 | 14（仅云端可信） | 审计 |
| `watchlist[].tech_conf` | v15-api `/decisions?symbols=` | `0–100`；缺失=无分（排末尾） | 14（v15-api） | 刷新脚本（仅美股排序）/ 前端 P4 |
| `quota` | 刷新脚本 | `{crypto:15, stock:5}`；和 ≤ `pool_max_size` | 14 | 审计 / 回滚开关 |
| `watchlist` | 刷新脚本 | 美股符号列表（`us_stock`），**禁止进入 `pool`** | 14 | v15-api `/decisions`（展示）/ BFF P4 |

## 3 · 降级分支

| 触发 | 行为 | 产物标记 |
|---|---|---|
| 池文件不存在 | 落到 `V15_COINS` env（今天的行为） | 无 |
| `schema` 不匹配 | 整份忽略，落下一级 | `pool_schema_mismatch` |
| JSON 损坏 | 整份忽略，落下一级 | `pool_bad_json` |
| 估值全不可用 | **R2 不施加**（全通过），池不为空 | `val_all_disabled` / `key_missing` |
| 技术分缺失（影子覆盖 <20 交易日） | 阶段 A：R3 不施加 | `tech_unavailable` |
| 40 域产物缺失 | 拒绝刷新，保留上一版 | `universe_missing` |
| `asset_classes.py` mtime > `source_mtime` | 拒绝写入（产物落后于源码） | `universe_stale` |
| members 集合不变但顺序变 | 池顺序跟随 members，记审计 | `universe_order_changed` |
| `capital_mode`/`host` 与 `--expect-host` 不符，或本地主机 `--apply` | 拒绝写入 | `env_mismatch` |
| `v15_state.json` 环境与目标不符 | 拒绝写入（防跨环境串味） | `env_mismatch` |
| 本地 dry-run 读不到云端持仓 | 输出占位并标注，不写盘 | `carried_over_unverified` |
| 选出的币 < 3 | 拒绝写入，exit=3 | 无（fail-closed） |
| 季度超期（季度末+30 天） | 仍使用，打 WARN | `pool_stale` |
| 持仓币未被选中 | 追加进 `carried_over` 与 `pool` | 无 |
| 美股无估值覆盖 | **R2-stock 不施加**（不因 `tier=None` 剔空） | `val_uncovered` |
| 美股技术分拉取失败 | 美股按 members 声明序截断，刷池继续（fail-open） | `tech_api_unavailable` / `tech_api_bad_json` / `tech_api_empty` |
| 美股配额为 0 | `watchlist` 为空，交易池不受影响（回滚开关） | 无 |

## 4 · 读写边界

- 刷新脚本：**只读** 40 域配置文本、11 域快照、14 域 state；**只写** `data/v15_coin_pool.json` + `data/pool_history/*.json`
- `token_pool_loader`：只读池文件，不写
- 云端为唯一生产写入口；本地仅 dry-run
