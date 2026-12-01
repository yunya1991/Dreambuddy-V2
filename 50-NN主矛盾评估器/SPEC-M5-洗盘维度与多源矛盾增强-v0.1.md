# SPEC-M5 洗盘维度与多源矛盾增强 v0.1

- 状态：待评审（Draft）
- 日期：2026-12-01
- 域：50-NN主矛盾评估器（主），联动 40 / 11 / 42 / 43
- 关联：SPEC-M2（宏观力传导）、PLAN-NN闭环链施工-v0.2、SPEC（50 主规范）

---

## 1. 背景与问题

50 当前是“单维度决策”：

| 现象 | 证据 |
|---|---|
| 方向只由 `11-bcrm-tactical` 决定 | 最近 200 条决策中路径源仅 11-bcrm-tactical 有非零方向力；w4.force 恒 0 → 恒 short |
| 矛盾评估只有 D1/D2/D4 | `core/contradiction.py::_macro_components` 仅返回 `{"D1","D2","D4"}`，**不含 washout** |
| 矛盾评估不在 live 路径 | `tools/run_live.py` 无任何 contradiction 调用；矛盾仅存在于 core + 测试/影子 |
| 洗盘恒 unknown | 40 `washout_verdicts.json` 9/9 `unknown/conf=0`；回测显示触发门历史命中 132/1628≈8.1% 交易日 |
| BDSM 恒中性 | 42 总线 `bdsm` 10 条全 `neutral/conf=0`，`data_quality=insufficient` |
| 43 只进包络 | 文档定义 43 为“约束→只进包络”；`shadow=True`；G1 权重=0；分组只命中 BTC/MULTI |

结论：只有 **≥2 个独立维度**、且会发生**反向冲突**时，50 的“矛盾评估”才有信息量。当前连“第二个维度”都不存在。

## 2. 目标与非目标

### 2.1 目标
- **G1（Phase A）**：让 washout 成为矛盾的第二个宏观维度，并在影子路径统计“维度数/冲突率”，**不改变 live 方向**。
- **G2（Phase B）**：修复 BDSM 上游数据，使 BDSM 恢复“每币一票”的外部证据维度。
- **G3（Phase C）**：在回测达标前提下，评估 washout / 43 是否可作为**有界方向维度**参与 w4。

### 2.2 非目标
- 不在 Phase A/B 改变 live 方向、仓位、SL/TP。
- 不新增交易产品/交易所接入。
- 不调参（阈值/权重）除非进入 Phase C 且回测通过。

## 3. 阶段划分与门禁

```
Phase A（本 SPEC 重点）  洗盘激活 + 矛盾维度增强（影子）
      │  门禁 A-Gate：影子统计达标、live 零影响
      ▼
Phase B  BDSM 数据修复（每币外部证据恢复）
      │  门禁 B-Gate：非中性覆盖率达标
      ▼
Phase C  washout/43 方向参与 + A/B 回测
      │  门禁 C-Gate：回测显著优于基线
      ▼
      live（带开关与回滚）
```

---

## 4. Phase A：洗盘激活 + 矛盾维度增强

### 4.1 A1 洗盘“激活”（40 / 11）

**已完成前置（2026-12-01）**
- `WashoutTriggerGate.diagnose()`：输出 runup/drawdown/ma200/fail_reasons（语义不变）。
- `WashoutDetector` 未触发时 `reason=trigger_gate_not_met:<条件>`，`feature_snapshot` 带指标。
- 40 `p3_washout_integration.py` 资产池改为 `asset_classes.ASSET_CLASSES` 全量（73 标的/9 类）。

**A1 待做：增加“下跌市 weakness 影子分支”**
- 现状：触发门仅覆盖“上涨后回调”，下跌市永远 unknown，导致 washout 无法成为第二维度。
- 方案：新增独立判定分支（**仅影子产出，不入 50 方向**）：
  - 条件（建议，待定）：`close < MA200` 且 `30d 回撤 ≥ WEAK_DD`（默认 20%）且 `30d 涨幅 < 15%`。
  - 输出：`label=weakness`，`confidence = clamp(f(回撤, 距 MA200 偏离, 成交量))`（具体函数待评审）。
  - `source_branch` 字段区分 `trigger_gate` / `weakness_branch`，便于统计与回滚。
- 开关：`WASHOUT_WEAKNESS_BRANCH=1`（默认 0，Phase A 仅在影子汇总中使用）。

**A1 验收**
- 影子期（≥20 个交易日）内，至少 3 个标的出现非 unknown（`washout` 或 `weakness`）。
- `washout_verdicts.json` 中 `unknown` 占比 < 80%（当前 100%）。
- 关闭开关时，产出与当前字节等价。

### 4.2 A2 矛盾维度：把 washout 纳入 `_macro_components`

- 修改点：`core/contradiction.py::_macro_components`
  - 新增 `"washout": mf.washout`（符号语义见 4.3）。
  - 保持 D1/D2/D4 原逻辑不变。
- 新增矛盾类型（可选，建议）`washout_micro_conflict`：
  - 触发：`sign(F_washout) != sign(F_micro_direction)` 且 `|F_washout| ≥ 阈值(0.3)` 且 `|F_micro| ≥ 0.3`。
  - 输出字段沿用现有矛盾对象：`type/symbol/dimension/f_macro/f_micro/...`。
- 去重：同标的同维度只保留一个矛盾对象（沿用 M2-5 去重规则）。

### 4.3 washout 的“带符号”语义（必须先定）

| label | 含义 | 方向语义 | 符号 |
|---|---|---|---|
| `washout` / `reversal` / `shakeout` / `accumulation` | 上涨中洗筹、尾部吸筹 | 洗盘后延续偏多 | **+conf** |
| `weakness` | 真弱势 | 加速离场偏空 | **-conf** |
| `unknown` | 未触发/不确定 | 不构成维度 | 0（不参与矛盾） |

说明：该符号仅用于“矛盾/维度”表达，Phase A 不进入 w4 方向。

### 4.4 A3 影子运行与统计

- 新增影子步骤（不阻塞 live）：对每条决策计算矛盾，写入：
  - `50-NN主矛盾评估器/runtime/shadow/contradiction_stats.json`
  - 字段：`generated_at`、`window`、`decisions`、`dimension_count_hist`、`conflict_rate`、`by_asset_class`、`washout_coverage`、`degraded`。
- 开关：`50_CONTRADICTION_SHADOW=1`（默认 0）。
- 失败：影子异常 **FAIL-OPEN**，只记录 `degraded`，不影响 live 决策与 outbox。

### 4.5 A-Gate（进入 Phase B 的条件）

- 影子 ≥20 个交易日；`dimension_count ≥ 2` 的决策占比 ≥ 30%。
- `washout_coverage`（非 unknown 占比）≥ 20%。
- live 行为零变化：开关关闭时 `outbox.jsonl` 与基线逐字节一致（抽样回归）。
- 矛盾统计可按 `asset_class` 拆分且无持续异常。

---

## 5. Phase B：BDSM 数据修复（每币外部证据）

### 5.1 问题
42 总线 `bdsm` 全 `neutral/conf=0`，payload `data_quality=insufficient`，被 `confidence<=0` 过滤，无法成为第二个连续维度。

### 5.2 工作项
- 排查 `11` BDSM 判定为何恒 insufficient（数据输入、阈值、状态写入）。
- 修复后 BDSM 按 SPEC §2.1 作为“每币一票”的外部证据维度进入矛盾/维度统计。
- 不改 washout、不改 w4 方向。

### 5.3 B-Gate
- 连续 ≥10 个交易日，≥50% 的活跃标的 BDSM 为非中性。
- 矛盾统计中 BDSM 维度参与率 ≥ 30%，且不引入异常冲突率（相对基线漂移在预设区间）。

---

## 6. Phase C：washout / 43 方向参与 + 回测

### 6.1 C1 washout 作为有界方向维度（D5）
- 从 `washout_verdicts` 合成方向路径：`washout类→long`、`weakness→short`、`unknown→无路径`。
- 权重：初值 0.05–0.10（预注册，不调参），进入 w4 融合，按源归一。
- **防双计**：若 D5 启用，则 `f_macro.washout` 不再重复计入同一决策（二选一，写死规则）。
- 默认 **shadow**：先只写影子决策，不执行。

### 6.2 C2 43 接入修正（如决定让 43 参与）
- 修 `bus_reader`/`run_live` 的 source 归一：`strategic_extension` ↔ `43-strategic`。
- `shadow=True` 的处理需产品决策：保持约束-only（推荐）或放开为方向维度（需改 SPEC）。
- 若放开，需先解决 `40-cycle=short` 与 `43=long` 的仲裁口径。

### 6.3 C3 回测对照（硬门槛）
- 数据：BTC + 9 类代表标的，日线（≥2 年）。
- 对照：基线（无 washout 方向） vs 实验（D5 启用）。
- 指标：胜率、盈亏比、最大回撤、TP/SL/超时分布、换手、冲突率。
- 预注册通过线（示例，待确认）：
  - 胜率或盈亏比提升 ≥5% 相对值；
  - 最大回撤不劣化 >10%；
  - 交易次数不异常放大（≤+20%）。

### 6.4 C-Gate
- 回测达到预注册通过线；影子期无异常；方可小仓位灰度。

---

## 7. 数据契约

### 7.1 `40/washout_verdicts.json`
```json
{
  "generated_at": "ISO8601",
  "universe_source": "40/asset_classes.py::ASSET_CLASSES",
  "asset_classes": ["crypto", "precious_metal", "..."],
  "n_assets": 73,
  "verdicts": {
    "XAU/USDT": {
      "label": "washout|weakness|unknown",
      "confidence": 0.0,
      "trigger_activated": false,
      "reason": "trigger_gate_not_met:runup,ma200",
      "feature_snapshot": {"runup": 0.047, "drawdown": 0.266, "ma200": 71528.0, "above_ma200": 0.0},
      "asset_class": "precious_metal",
      "samples": 400
    }
  }
}
```
- 键统一为 `BASE/USDT`（50 以 `f"{base}/USDT"` 查询，`normalize_symbol` 兼容）。

### 7.2 矛盾对象（沿用现有）
`{type, symbol, dimension, f_macro, f_micro, horizon, priority}`

### 7.3 影子统计
`{generated_at, window, decisions, dimension_count_hist, conflict_rate, washout_coverage, by_asset_class, degraded}`

## 8. 开关与回滚

| 开关 | 默认 | 作用 |
|---|---|---|
| `WASHOUT_WEAKNESS_BRANCH` | 0 | 40 下跌市 weakness 影子分支 |
| `50_CONTRADICTION_SHADOW` | 0 | 50 矛盾影子统计 |
| `50_WASHOUT_DIM_ENABLED` | 0 | Phase C：washout 作为方向维度（shadow→live） |

回滚：关闭对应开关即可，无 schema 迁移、无数据删除。

## 9. 测试计划（TDD）

**单元**
- `_macro_components` 含 `washout`，且 D1/D2/D4 不变。
- 符号映射：washout→+、weakness→-、unknown→0（不参与）。
- 冲突判定：同号不报、异号且达阈值报；unknown 不报。
- 开关关闭时输出与基线等价（黄金样例）。
- 防双计：D5 启用时 `f_macro.washout` 不重复计。

**集成**
- 影子跑批：给定 fixture 产出 `contradiction_stats.json`，字段完整。
- 40 → 50 键对齐：`BASE/USDT` 能被 `get_snapshot` 命中。

**回归**
- 50 现有测试全绿；40 资产池测试全绿；11 washout 诊断测试全绿。

## 10. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| washout 稀疏（8% 交易日） | 第二维度常缺席 | 先做 weakness 分支，再看覆盖率门禁 |
| 语义歧义（洗盘=多？） | 方向错判 | 先在影子验证符号与冲突率，不直接 live |
| 双计 | 权重被放大 | D5 与 f_macro.washout 二选一 |
| 矛盾不在 live | “价值”无法体现 | Phase A 先影子统计，Phase C 再决定是否入 live |
| 43 与 40 方向冲突 | 仲裁不清 | 暂保持 43 约束-only，放后讨论 |

## 11. 里程碑

- **M5-1**：A1 weakness 影子分支 + 开关（40/11）
- **M5-2**：A2 washout 纳入矛盾 + 符号规则（50 core）
- **M5-3**：A3 影子统计产出 + A-Gate 看板
- **M5-4**：BDSM 数据诊断与修复（11/42）
- **M5-5**：C1/C2/C3 设计与回测（另出 SPEC-C）

## 12. 待决策（评审问题）

1. A1 weakness 的回撤阈值默认 20% 是否合适？是否按 `asset_class` 分档？
2. 矛盾是否需要在 Phase A 就接入 live 的 `payload`（只读展示、不改方向）？
3. Phase C 的 D5 权重初值取 0.05 还是 0.10？通过线如何预注册？
4. 43 是否保持约束-only（推荐），还是进入方向维度的候选？
