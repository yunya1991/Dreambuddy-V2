# SPEC：V15 动态币池（季度刷新）

> 状态：v0.5（v0.2 修 P0×3 / P1×7；v0.3 修复审核出的 N1/N2/N3，并收 N4/N5；v0.4 收云端演练暴露的 N6；**v0.5 收「美股代币」需求：宽池含 `us_stock`、独立配额、`watchlist` 只读观察池**）
> 日期：2026-12-21
> 域：14-V15经典马丁策略
> 上游：`SPEC-V15-周期资产配比与估值选币.md`（v0.3）、
> **`40-周期神经网络系统/config/asset_universe.json`（v1，本 SPEC 新增依赖）**、
> `config/token_registry.json`
> 三图：[arch](./DESIGN-V15-动态币池-arch.md) / [data](./DESIGN-V15-动态币池-data.md) / [frontend](./DESIGN-V15-动态币池-frontend.html)
> 评审：[REVIEW-V15-动态币池-三图.md](./REVIEW-V15-动态币池-三图.md)（3 个 P0 已落地；复审 §8 结论=有条件通过）
> 认知依据：`VM-1797791964718-f15f473e`

---

## 0 · v0.1 → v0.2 变更

| 评审项 | 修法 |
|---|---|
| P0-1 跨域读取不可行 | 40 域已交付 `scripts/export_asset_universe.py` + `config/asset_universe.json`（`asset_universe.v1`，含 `source_sha256`）。14 域**只读该 JSON**，不再尝试 `ast.literal_eval` |
| P0-2 池顺序污染 off 等价性 | `pool` 改为**稳定序**（40 域 `crypto.members` 声明序），名次只存 `selected[].rank`；每季度换池不再重排开仓优先级 |
| P0-3 持仓源路径错 / 跨环境串味 | 路径更正为 `data/v15_state.json`；新增环境一致性校验，不一致拒绝写入 |
| P1-1…P1-7 | 见 §4 R4、§5、§7、§9 |
| **N1** 漂移校验自证 | 删除 `declared vs member_counts` 比较；改为 `generated_at` 与 `asset_classes.py` **mtime** 比较（`universe_stale`）；40 域 CI/pre-commit 跑 `--check` 管源头 |
| **N2** R3 无数据源 | R3 阶段化：影子日志覆盖 <20 交易日 → R3 不施加（`tech_unavailable`）；≥20 → 用近 20 日中位数 |
| **N3** environment 无字段 | 改为脚本侧指纹 `capital_mode` + `hostname`；`--apply` 要求 host 与 `--expect-host` 一致，本地主机一律拒绝写盘 |
| **N4** members 顺序变更 | 定义为「口径变更」：顺序变而集合不变 → 池顺序跟随 members 并记 `universe_order_changed`，需人工复核 |
| **N5** `rank` 双真相 | 明写"禁止消费"，并加 AST/签名断言（验收 P14） |
| **N6** 中性兜底占位被当真值 | 云端 T6.2 实测：`valuation_health.neutral_all=true`、`coverage_ratio=0`，各币 `pct=50.0 → V=0.0` 是占位值；若照常施加 R2 会把池切空并触发 fail-closed。改为判"上游不可用"，R2 不施加并记 `val_neutral_all`；同时 R4 在估值不可用时**不做估值排序**（按 members 声明序截断），避免占位 `tier=L1/V=0` 决定末尾名额 |
| **A25** 美股代币纳入（v0.5） | 宽池 = `classes.crypto.members ∪ classes.us_stock.members`（28 只，40 域 SSoT）；14 域只读 JSON，**不硬编码个股清单** |
| **A26** 美股无估值覆盖（v0.5） | 11 域估值只覆盖加密 → 美股 **R2 整层不施加**，记 `val_uncovered`（常态，非异常） |
| **A27** 独立配额（v0.5） | `quota{crypto:15, stock:5}`，总量上限仍 `--pool-max-size`(20)；一类不满额由另一类溢出补位；美股只进 `watchlist`，**`pool` 语义不变（仅加密交易池）** |
| **A28** 美股排序与展示（v0.5） | 美股按 `tech_conf` 降序（来源 = v15-api `/api/v15-ct/decisions?symbols=`，fail-open），进前端 P4 并带 `asset_class` 徽标；**禁止进入 V15 下单**（sim/dry-run 也不下） |

## 1 · 问题

`V15_COINS` 是静态 env 列表（本地 9 币 / 云端走注册表 26 币），与 40 域研究范围不同步、不可审计。用户口径：

> 代币池可以丰富，但周期策略筛选的资产范围要大一些，进入估值或技术指标模块，然后动态写入 V15 的代币池；V15 池属于动态更新，周期为长周期（约按季度）。

## 2 · 目标 / 非目标

**目标**

1. 消费 40 域 `asset_universe.json` 作为宽池（唯一跨域输入，JSON 边界）
2. 新增池产物 `data/v15_coin_pool.json` 与季度刷新脚本 `scripts/refresh_coin_pool.py`
3. 写入过人工确认闸门，幂等、可归档、**可回滚**
4. 持仓币永不被剔除
5. **（v0.5）美股代币 `us_stock`（28 只）以独立配额进入观察池 `watchlist`，仅展示与排名**

**非目标**

- 不做自动定投/换仓；**美股代币不进 V15 下单**（`pool` 与 `COINS` 仍只含加密），贵金属仍 T10 另开
- 不改 `v15_signal` 门槛、加仓/止盈/离场
- 不新增前端 Tab；P4 仅在既有行内加资产类别徽标
- 不 import 40 域 Python（B-001）；不新增 `sys.path.insert`（B-003）

## 3 · 池文件契约

路径：`14-V15经典马丁策略/data/v15_coin_pool.json`（`data/` gitignore）

```json
{
  "schema": "v15_coin_pool.v1",
  "as_of_quarter": "2026Q4",
  "generated_at": "2026-12-21T03:00:00+08:00",
  "approved_by": "zhangjiangtao <x@y.com>",
  "approved_commit": "1737872e61",
  "universe": {
    "source": "40-周期神经网络系统/config/asset_universe.json",
    "source_sha256": "053a65e2...",
    "generated_at": "2026-12-21T10:55:00+08:00",
    "source_mtime": "2026-12-21T10:40:12+08:00",
    "declared": 23,
    "tradable": ["BTC", "ETH", "..."],
    "dropped": {"X": "not_supported_okx"},
    "stocks_declared": 28,
    "stocks_tradable": ["NVDA", "AMD", "..."],
    "stocks_dropped": {"FOO": "not_supported_okx"}
  },
  "filters": {
    "valuation": {"min_v": 0.2, "tiers_allowed": ["L1", "L0.5"], "degraded": []},
    "technical": {"min_conf": 60, "window_days": 20, "role": "veto_only", "phase": "A_skip"},
    "stock": {
      "valuation": "not_applied",
      "order": "tech_conf_desc",
      "tech_source": "v15-api:/api/v15-ct/decisions",
      "degraded": []
    }
  },
  "quota": {"crypto": 15, "stock": 5},
  "selected": [{"coin": "BTC", "asset_class": "crypto", "rank": 1, "tier": "L1", "V": 0.62}],
  "watchlist": [{"coin": "NVDA", "asset_class": "us_stock", "rank": 1, "tech_conf": 78}],
  "carried_over": ["ZEC"],
  "pool": ["BTC", "ETH", "ZEC"],
  "previous_pool": ["BTC", "ETH", "SOL"],
  "degraded": [],
  "environment": {"capital_mode": "dynamic", "host": "VM-0-5-ubuntu"}
}
```

**字段规则**

| 字段 | 规则 |
|---|---|
| `schema` | 必须 `v15_coin_pool.v1`，否则整份忽略并降级 |
| `as_of_quarter` | `YYYYQn`；同季度重跑**覆盖**，不追加 |
| `universe.declared` | 必须等于 `member_counts.crypto`（导出器自洽校验）；**真正的漂移校验看下一行** |
| `universe.source_mtime` | 必须 ≥ `asset_classes.py` 的 mtime，否则 `universe_stale` 拒绝写入（N1） |
| `selected[].rank` | 季度名次，**仅供审计与展示，禁止消费**；不得进入任何排序路径（N5） |
| `pool` | **稳定序**：按 40 域 `crypto.members` 声明序排列；不在 members 的持仓币追加到末尾 |
| `pool` 规模 | `selected` ≤ `V15_POOL_MAX_SIZE`(20)；`pool` = `selected ∪ carried_over`，上限 `MAX_CONCURRENT_POSITIONS + V15_POOL_MAX_SIZE` |
| `pool` 下限 | ≥3，不足则拒绝写入（fail-closed） |
| `watchlist` | **美股观察池**（v0.5）：只写 `us_stock`，按 `tech_conf` 降序；**禁止进入 `pool` / `COINS` / 下单链路**（A27/A28）；消费方仅 v15-api `/decisions` 与前端 P4 |
| `quota` | `{crypto, stock}` 两类配额；`crypto+stock ≤ V15_POOL_MAX_SIZE`（默认 15+5=20）；一类不满额由另一类溢出补位 |
| `environment` | 脚本侧自算指纹：`capital_mode`（读 14 域配置）+ `host`（`socket.gethostname()`）；`--apply` 要求 `host == --expect-host`，本地主机一律拒绝（N3） |

## 4 · 筛选漏斗（顺序固定）

```
R1 宽池   = asset_universe.json → classes.crypto.members
            ∩ is_supported(okx) ∩ is_martin_safe()
R2 估值   = tier ∈ {L1, L0.5} 且 V ≥ V15_POOL_MIN_V(默认 0.2)
R3 技术   = 阶段 A（默认）：影子日志覆盖 <20 交易日 → R3 不施加，记 tech_unavailable
            阶段 B：覆盖 ≥20 交易日 → 近 window_days(默认 20) 日 tech_conf 中位数 ≥ 60
            仅否决，不排序
R4 配额   = crypto: (tier 组序 L1 先, V 降序) 取前 crypto_quota(15) → selected
            us_stock: tech_conf 降序取前 stock_quota(5) → watchlist
            任一类不满额由另一类溢出补位，总量 ≤ pool_max_size(20)
R5 持仓   = pool = sort_members_order(selected ∪ carried_over)
```

**美股支线（v0.5，A25–A28）**

```
R1-stock = asset_universe.json → classes.us_stock.members
           ∩ is_supported(okx) ∩ is_martin_safe()      # 28 只（symbol_mapper 已全量注册）
R2-stock = 不施加（11 域估值无美股覆盖）→ 记 val_uncovered
R3-stock = 影子日志无美股样本 → 不否决
R4-stock = tech_conf 降序取 stock_quota → watchlist（仅展示/排名）
```

- 美股 `tech_conf` 来源：`GET http://127.0.0.1:8771/api/v15-ct/decisions?symbols=NVDA,AMD,...`
  （`--tech-api` 可覆盖；不可用 → `tech_api_unavailable` / `tech_api_bad_json` / `tech_api_empty`，
  **fail-open**：技术分缺失不阻断刷池，美股按 members 声明序截断）
- 美股决策交易对为永续 `{coin}-USDT-SWAP`（无现货对），加密沿用 `{coin}-USDT`（v15-api 内部处理）
- **越界红线**：`watchlist` 不得进入 `coin_pool_loader.load_coin_pool().pool`、`token_pool_loader`
  与 `v15_trader` 的下单链路；`v15_api_server._decisions_coins()` 可消费（展示侧并集）

- **R2 降级口径**：估值不可用时 R2 **整层不施加**，绝不因上游空清空池。判据两类：
  ① 降级码 `val_all_disabled` / `val_no_snapshot` / `val_stale` / `val_bad_json` / `key_missing`；
  ② **中性兜底占位**：快照 `valuation_health.neutral_all=true` 或 `coverage_ratio=0`（此时各币
  `V=0.0` 是占位值而非真实估值），记 `val_neutral_all`（N6）
- **R3 与 A22**：A22 只禁止技术分进入 `rank_coins` 排序键；本处仅否决入池，不改变池内相对序
- **R3 采样**：用中位数而非单日值；当前无 `tech_conf` 历史落盘（`data/shadow/` 尚不存在），故默认走阶段 A 不施加，影子期覆盖满 20 个交易日后自动具备阶段 B 条件（N2）

## 5 · 读取优先级

```
v15_coin_pool.json（schema 有效）
  > V15_COINS env
  > config/token_registry.json（enabled）
  > 硬编码兜底
```

- 过期判定：`季度末 + 30 天`；超期记 `pool_stale` 打 WARN，**仍使用**
- 损坏/缺 schema：整份忽略，`pool_bad_json` / `pool_schema_mismatch`
- **池生效与 `V15_SELECT_MODE` 无关**：mode 只控制排序与系数，不控制池
- 池级 `degraded` 在 loader 读取时并入运行期 context，前缀 `pool:`

## 6 · 边界与越界点

| 项 | 约定 |
|---|---|
| 40 域输入 | **只读** `config/asset_universe.json`；不读 `asset_classes.py`、不 import |
| 11 域快照 | 复用 `lib/valuation_reader.py`（A18） |
| 写盘范围 | 仅 `data/v15_coin_pool.json` + `data/pool_history/*.json` |
| 云端 | 写入必须在云端执行并经人工确认；本地只 `--dry-run` |
| 持仓管理 | 不改 `manage_all_positions`，由 R5 在写入侧兜住 |
| 美股观察池 | 只读产物内的 `watchlist`；`pool` / `COINS` / 下单链路**一律不含美股**（A27） |

## 7 · 人工确认闸门

1. 默认 `--dry-run`：输出 `pool` 与 `previous_pool` 差异（新增/剔除/持仓保护），不写盘
2. 写盘需 `--apply --approved-by <git email>`，且该 email 必须等于 `git config user.email`，否则 exit=3
3. 写盘同时记录 `approved_commit = git rev-parse --short HEAD`
4. 写盘前把旧池复制到 `data/pool_history/<旧 as_of_quarter>.json`（已存在则不覆盖）
5. `--rollback <as_of_quarter>`：从 `pool_history` 恢复并写审计行，不做筛选重算
6. 写盘后打印 `pool` / `degraded` / 差异摘要，并 `_log` 留审计

## 8 · 验收标准

| # | 断言 | 类型 |
|---|---|---|
| P1 | 池文件不存在 → 走 env，行为与今天一致 | 等价性 |
| P2 | `schema` 错 → 忽略，`pool_schema_mismatch` | 降级 |
| P3 | 估值不可用（`val_all_disabled` 等码 / `key_missing` / 中性兜底 `neutral_all`）→ R2 不施加，池不为空，`degraded` 含对应码（中性兜底记 `val_neutral_all`） | 降级 |
| P4 | 持仓币未入选 → 出现在 `carried_over` 且 `pool` 含它 | P0 风险 |
| P5 | 同季度重跑两次 → 除 `generated_at` 外逐字节相同 | 幂等 |
| P6 | 选出 <3 币 → 拒绝写入 exit=3，旧文件不变 | fail-closed |
| P7 | `--apply` 缺 `approved_by` 或与 git email 不符 → exit=3 | 闸门 |
| **P8** | **池存在 + `mode=off`：`_iterate_coins()` 返回 `pool` 的 members 声明序**（非季度名次序） | 接线 |
| P9 | 池变更后 `per_coin_budget` 不变 | 资金口径 |
| P10 | 脚本内无 `sys.path.insert`、无跨域 import | 护栏 |
| **P11** | `data/v15_state.json` 的 `environment` 与目标不符 → 拒绝写入，`env_mismatch` | P0-3 |
| **P12** | `--rollback 2026Q3` → 池文件等于 Q3 归档，`pool_history` 不新增 | 回滚 |
| **P13** | `asset_classes.py` 的 mtime > `universe.source_mtime` → `universe_stale` 且拒绝写入 | 漂移（N1） |
| **P14** | `rank` 不出现在 `coin_ranker` / `_iterate_coins` / `_select_budget_multiplier` 的任何入参与读取路径（AST 断言） | 双真相（N5） |
| **P15** | 本地主机 `--apply` → exit=3；`--expect-host` 不匹配 → exit=3 | 环境（N3） |
| **P16** | members 集合不变但顺序变 → 池顺序跟随 members，且记 `universe_order_changed` | 口径（N4） |
| **P17** | 影子日志 <20 交易日 → `filters.technical.phase=A_skip` 且 `degraded` 含 `tech_unavailable` | 阶段（N2） |
| **A25** | `classes.us_stock.members` 存在 → `Universe.stocks` 读到 28 只（大写、去空）；缺失 → `()` 且不报错 | 宽池 |
| **A26** | 美股候选过 R1 后 **R2 不施加**，`degraded` 含 `val_uncovered`；美股不会被 `tier=None` 剔空 | 降级 |
| **A27** | `selected` 全部 `asset_class=crypto`，`watchlist` 全部 `us_stock`；`pool` 与 `watchlist` **交集为空**；`quota` 写入且 `crypto+stock ≤ pool_max_size` | 隔离（P0） |
| **A28** | 美股按 `tech_conf` 降序（同分/无分保持 members 声明序）；`tech_api` 不可用 → `degraded` 含 `tech_api_unavailable` 且刷池成功；前端 P4 行带 `asset_class` 徽标 | 排序/展示 |

## 9 · 刷新节奏

- **目标窗口：季度首月**（1/4/7/10 月），过期线 = 季度末 + 30 天
- 触发方式：**手动 + 季度提醒**，不挂 systemd timer（写池=改交易行为）
- 宽池漂移：40 域 members 变更后需重跑导出器；`--check` 退出码 1 即表示产物过期。**40 域须在 pre-commit/CI 跑 `--check`**，14 域侧再用 mtime 兜底（N1）
- 顺序变更：40 域重排 members（集合不变）视为口径变更，需在变更说明标注；14 域据此复核开仓优先级是否受影响（N4）
- 配额调整：`--crypto-quota` / `--stock-quota` 改变两类席位数（默认 15/5，总量受 `--pool-max-size` 约束）；
  `--stock-quota 0` 即回滚为"无美股观察池"，无需改代码

## 10 · 未决事项

1. ~~代币化股票（`us_stock` 28 个）何时纳入~~ → **v0.5 已纳入观察池**（仅展示/排名，不进下单）
2. 贵金属（`precious_metal` 4 个）何时纳入：T10 另开 SPEC
3. `cn_equity`（16 个，含 CSI300/TENCENT）在 40 域确实存在（v0.1 曾误判为无），但 V15 无对应可交易合约，本期不纳
4. `T3` 影子期第 ⑤ 项（顺序 ≠ 原序）依赖云端估值，云端 P3 已 `ok`，待复核后可能可满足
5. 美股若要进入下单：需先补 11 域估值覆盖与马丁参数（`strategy_params`），并另开 SPEC 评审
