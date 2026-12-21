# PLAN：V15 动态币池（季度刷新）

> 状态：待执行
> 日期：2026-12-21
> 上游依据（缺一不可）：
> - SPEC：[SPEC-V15-动态币池-季度刷新.md](./SPEC-V15-动态币池-季度刷新.md)（**v0.3**）
> - 三图：[arch](./DESIGN-V15-动态币池-arch.md) / [data](./DESIGN-V15-动态币池-data.md) / [frontend](./DESIGN-V15-动态币池-frontend.html)
> - 评审：[REVIEW-V15-动态币池-三图.md](./REVIEW-V15-动态币池-三图.md)（§8 复审=有条件通过，N1/N2/N3 已在 v0.3 落定）
> - 跨域输入：[asset_universe.json](../../40-周期神经网络系统/config/asset_universe.json)（`asset_universe.v1`，已交付 + 5 条测试）
>
> **硬约束**
> 1. 不 import 40 域 Python、不新增 `sys.path.insert`（B-001 / B-003）
> 2. 池写盘必须在云端且经 `--apply --approved-by` 人工确认；本地一律拒绝
> 3. 持仓币永不被剔除（R5）
> 4. `selected[].rank` 禁止消费（N5）
> 5. 不改 `manage_all_positions` / `v15_signal` / 加仓止盈离场；不接止损

---

## 一 · 文件改动清单

### 新增（14 域）

| 文件 | 职责 | 预估 |
|---|---|---|
| `lib/coin_pool_loader.py` | 读 `data/v15_coin_pool.json` → 校验 schema/stale/顺序，失败降级到下一级 | ~140 |
| `scripts/refresh_coin_pool.py` | R1–R5 漏斗 + dry-run 差异 + 写盘闸门 + `--rollback` | ~260 |
| `tests/test_coin_pool_loader.py` | 单测（降级/P1/P2/P8/P16） | ~180 |
| `tests/test_refresh_coin_pool.py` | 单测（R1–R5/P3/P4/P5/P6/P7/P13/P15/P17） | ~260 |

### 修改

| 文件 | 改动 | 风险 |
|---|---|---|
| `lib/token_pool_loader.py` | 优先级链首插池文件（pool.json > env > registry > 硬编码） | 中（影响所有币池消费方） |
| `40-周期神经网络系统/.pre-commit-config.yaml` 或 CI | 加 `export_asset_universe.py --check`（N1 源头治理） | 低 |

### 不改

`core/v15_trader.py`（池通过 loader 生效）、`core/v15_signal.py`、`manage_all_positions`、加仓/止盈/离场、前端。

---

## 二 · 任务分解

### T1 · `coin_pool_loader`（TDD，先 RED）

| # | RED 断言 | 覆盖 |
|---|---|---|
| 1 | 池文件不存在 → 返回 None，调用方回落 env | P1 |
| 2 | `schema` 错 → 返回 None + reason=`pool_schema_mismatch` | P2 |
| 3 | JSON 损坏 → reason=`pool_bad_json` | P2 |
| 4 | `pool` 元素非字符串 / 重复 → reason=`pool_malformed` | 健壮性 |
| 5 | 季度超期 → 仍返回池，reason=`pool_stale` | §5 |
| 6 | 返回顺序 == `crypto.members` 声明序（集合内），非 members 币追加尾部 | P8/P16 |
| 7 | 池级 `degraded` 以 `pool:` 前缀并入运行期 context | P1-6 |

**GREEN**：只读、无副作用；`pool` 缺失时**不得**读取 `asset_classes.py`。

### T2 · 刷新脚本核心（R1–R5，纯函数优先）

| 步骤 | 内容 | 出口 |
|---|---|---|
| T2.1 | `load_universe()` 读 `asset_universe.json`，校验 `source_mtime ≥ asset_classes.py mtime` | `universe_stale` |
| T2.2 | `apply_r1()`：∩ `is_supported(okx)` ∩ `is_martin_safe()` | `dropped` 明细 |
| T2.3 | `apply_r2()`：`valuation_reader` → tier∈{L1,L0.5} 且 V≥min_v；上游全空则不施加 | P3 |
| T2.4 | `apply_r3()`：阶段 A/B 判定（影子覆盖交易日数） | P17 |
| T2.5 | `apply_r4()`：排序 + 截断 `selected ≤ 20` | — |
| T2.6 | `apply_r5()`：`carried_over` ∪ `selected` → members 声明序 | P4 |
| T2.7 | `build_diff()`：新增/剔除/持仓保护三段 | dry-run 输出 |

**门禁**：R2/R3 的"不施加"必须有显式分支与 reason，不允许 try/except 兜底。

### T3 · 写盘闸门

| 步骤 | 断言 |
|---|---|
| T3.1 | 默认 dry-run，绝不写盘（mock `open` 断言 mode 无 `w`） |
| T3.2 | `--apply` 缺 `--approved-by` → exit=3 |
| T3.3 | `--approved-by` ≠ `git config user.email` → exit=3 |
| T3.4 | `--expect-host` ≠ `socket.gethostname()` → exit=3 |
| T3.5 | 本地主机名（非云端）`--apply` → exit=3 |
| T3.6 | `selected < 3` → exit=3，旧文件不变 |
| T3.7 | 同季度重跑 → 除 `generated_at` 外逐字节相同 |
| T3.8 | `--rollback 2026Q3` → 池文件等于 Q3 归档，`pool_history` 不新增 |

### T4 · 接线与回归

| 步骤 | 内容 | 验证 |
|---|---|---|
| T4.1 | `token_pool_loader` 首插池文件 | 优先级单测 4 级全覆盖 |
| T4.2 | `mode=off` 回归：池存在时 `_iterate_coins()` == 池的 members 序 | P8 |
| T4.3 | `per_coin_budget` 与池大小无关 | P9 |
| T4.4 | 持仓漏管复验：构造"持仓币不在 selected"场景，确认 `pool` 仍含它且 `manage_all_positions` 能管到 | P4 + 原 P0 缺陷 |
| T4.5 | `rank` 禁止消费：AST 扫描 `coin_ranker`/`_iterate_coins`/`_select_budget_multiplier` | P14 |

### T5 · 40 域源头治理（N1）

| 步骤 | 内容 |
|---|---|
| T5.1 | 40 域加 pre-commit 钩子（或 CI 步骤）跑 `export_asset_universe.py --check` |
| T5.2 | 失败提示"members 已变更，请重跑导出并提交产物" |

### T6 · 季度演练（dry-run 全链路）

| 步骤 | 出口 |
|---|---|
| T6.1 | 本地 `--dry-run`：输出差异 + `carried_over_unverified` 标注 |
| T6.2 | 云端 `--dry-run`：差异与本地比对，钓环境差异 |
| T6.3 | 云端 `--apply --approved-by <email> --expect-host VM-0-5-ubuntu` |
| T6.4 | `--rollback` 回滚演练一次，确认可逆 |
| T6.5 | 重启前核对：池文件 `as_of_quarter` / `environment.host` / `degraded` |

**门禁**：演练可用假池（3 个币）在 `--dry-run` 下跑，**不写生产目录**；`--apply` 只在云端真跑。

---

## 三 · 依赖关系

```
T1 ──┬── T2 ── T3 ── T6
     │      │
     └── T4 ┴── T5（可并行）
```

- T4 依赖 T1（loader）与 T3（真实池文件才能验证顺序）
- T5 与 T1–T4 无依赖，可并行
- T6 必须 T1–T4 全绿

## 四 · 验收映射

| SPEC 断言 | 落在 |
|---|---|
| P1 / P2 | T1.1–T1.3 |
| P3 / P17 | T2.3 / T2.4 |
| P4 | T2.6 + T4.4 |
| P5 | T3.7 |
| P6 | T3.6 |
| P7 | T3.2–T3.3 |
| P8 / P16 | T1.6 + T4.2 |
| P9 | T4.3 |
| P10 | 全部新增脚本 grep 断言 |
| P11 / P15 | T3.4–T3.5 |
| P12 | T3.8 |
| P13 | T2.1 |
| P14 | T4.5 |

## 五 · 风险与回退

| 风险 | 缓解 |
|---|---|
| `token_pool_loader` 是多家消费方共用，改优先级可能影响别处 | 新逻辑放在 `coin_pool_loader`，`token_pool_loader` 只做一次转调；改前 grep 全部调用点 |
| 云端无 `data/v15_state.json` 副本（新环境） | 首次 `carried_over` 为空属正常；`env_mismatch` 只在 host 不符时触发 |
| 季度刷新漏跑导致池过期 | `pool_stale` 打 WARN + 季度提醒；不因过期停摆 |
| 影子期未开始导致 R3 永远阶段 A | 属预期；影子覆盖满 20 交易日后自动切 B |

**回退**：`--rollback <quarter>` 或直接删除池文件（loader 自动回落 env，行为回到今天）。

---

## 六 · T7 美股代币观察池（v0.5 增补）

| 任务 | 内容 | 验收 | 状态 |
|---|---|---|---|
| T7.1 | `symbol_mapper` 补齐 `us_stock` 28 只（21 只新增，LARGE + 股票本体上市日 + lot/tick 0.01） | `is_supported(okx)` 28/28 | 完成 |
| T7.2 | `refresh_coin_pool`：`Universe.stocks`、`apply_r2_stock`（`val_uncovered`）、`fetch_tech_scores`（fail-open） | A25/A26/A28 | 完成 |
| T7.3 | `apply_r4_quota`：crypto 15 / stock 5，溢出互相补位，总量 ≤ `pool_max_size`；`watchlist` 只写美股 | A27/P4 无关（不动资金口径） | 完成 |
| T7.4 | `coin_pool_loader` 解析 `watchlist`（只读）；`v15_api_server._decisions_coins` 并集 + `asset_class` + 股票走 `-USDT-SWAP` + `?symbols=` | watchlist 不进 `COINS`（回归） | 完成 |
| T7.5 | `v15_cycle_valuation`：`load_pool_coins` 返回 `(pool, watchlist, reason)`，P3 只加密、P4 并集；前端 P4 徽标 | 前端 6 例 + tsc | 完成 |
| T7.6 | 云端 `--dry-run` 比对 → `--apply` → 重启 v15-api → 前端 P4 出现美股 | 云端验收 | 待执行 |

**回退**：`--stock-quota 0` 重跑即清空 `watchlist`（不必改代码）；`--rollback <quarter>` 恢复旧池。
