# SPEC — 29 PM 接入事件风控（v0.1）

> **状态**：v0.1 已评审通过（见 `REVIEW-SPEC-29-PM接入事件风控-v0.1.md`）；**P0/P1/P2 已落地**——off 默认、shadow 链路就绪、enforce 由门禁 `PM_OVERLAY_ALLOW_ENFORCE` 门控（当前未过保持 shadow_only）；不 live、不改方向、不接 M1。
> **日期**：2026-12-05
> **范围**：29-事件驱动策略系统（只读接入）；22/50 消费端零改动
> **关联**：
> - `SPEC-29-PM准确性与预期差-N4-v0.1.md`（PM 准确性 + 共识预期差，G-CAL/G-N4 均未通过）
> - `SPEC-29-PM共识校准与交叉验证-v0.1.md`（N5 四对象校准，`pm_consensus_calibration_not_passed`）
> - `SPEC-29-PM多场加权共识-v0.1.md`（**共识口径：多场加权 `p_mkt`；本 SPEC 的消费对象**）
> - `event_driven/rate_expectation_chain.py`、`event_driven/event_gate_runner.py`、`event_driven/veto_reader.py`

---

## 0. 一句话结论

PM 不接管方向、不产生概率、不参与定仓。本 SPEC 只把 PM 作为**第二意见/冲突预警**接入事件门禁：当 **PM 与系统方向（分析师共识/FedWatch 得出）或多场加权共识 `p_mkt` 明显分歧**时，给风控一个"收紧/禁开"的提示；默认 `off`，先 `shadow` 只记录，证据足够才允许配置开关进入 `enforce`。**PM 只增加否决，不增加开仓。**

> **共识口径**：以 `SPEC-29-PM多场加权共识-v0.1.md` 的 `p_mkt`（多场按规模加权）为主；分析师共识 `p_cons` 降为可选第二意见，缺失时不再导致 overlay 失效。

---

## 1. 背景与代码事实

### 1.1 现有事件链路（已生效）

| 层 | 位置 | 行为 |
|---|---|---|
| 事前方向 | `rate_expectation_chain._pre_event`（L201–263） | `consensus` + FedWatch `prob_change_7d` + DFII10 + 跨资产 → `MacroView.direction/open_block` |
| 预期缺失/不明/冲突 | 同上 L209–237 | `no_consensus` / `unclear_expectation` / `signal_conflict` → `open_block="both"`（禁开） |
| 事后方向 | `rate_expectation_chain._post_event`（L386+） | `surprise_z=(actual−F)/σ`；in-line 不动，超预期定向 |
| 状态落盘 | `event_gate_runner.EventGateRunner`（L204–302） | 组装 `targets / open_block / components / state` → `runtime/event_veto_state.json` |
| 消费拦截 | `veto_reader.check_open_block` / `check_veto`（L263–313、L415+） | `open_block=both` 拦新开；`hard_veto` 只拦**与预测方向相反**的新开 |

风控落点是**只拦新开、不平仓、不反手**；缺数据时走 `tighten_only`（FAIL-OPEN，只收紧不封锁）。

### 1.2 PM 现状（未接入）

- `prediction_market_features.py` 仅被实验脚本 `scripts/experiments/exp_29_pm_gain.py` 与单测引用；
- N0–N5 全部是离线只读评测，**没有进入 `event_veto_state.json`，也没有进入 `veto_reader`**。

### 1.3 已有证据（决定"只做否决、不做方向"）

| 证据 | 数字 | 结论 |
|---|---|---|
| N4 云端 | 有效配对 36（NFP 34/CPI 2）；Brier `p_pm` 0.1809、`p_cons` 0.2109、base 0.1389 | PM 略优于共识，但都劣于基准 |
| N5 分歧桶 | 最大桶 n=19，edge +0.105，CI [−0.211,0.421]，p=0.307 | 分歧方向"看起来对"但不显著 |
| PM 特征消融 | 4 轮 24h 收益无增益 | 不允许注入方向/收益矩阵 |
| 事件样本匹配 | 0/36 | 无法做收益结论 |

因此：**PM 不能用于方向、定仓、M1**；唯一可用的是"分歧即风险"的否决语义——它只需要方向/秩，不需要概率校准。

---

## 2. 接入定位（为什么是"否决"而不是"方向"）

| 方案 | 是否采纳 | 理由 |
|---|---|---|
| A. PM 方向注入 `MacroView.direction` | **否** | 4 轮消融已证伪；PM 与共识一致时已被定价，无 alpha |
| B. PM 概率定仓 / 接 M1 | **否** | N5 校准未过；Brier 劣于基准 |
| C. PM 冲突否决（收紧/禁开） | **是** | 只需"分歧"信号；只减少风险暴露，失败成本是机会成本而非本金 |
| D. PM 与共识一致时加仓 | **否** | 一致=已定价；且会放大方向风险 |

**边界**：PM overlay 只能让 `open_block` 从 `none → both`（block），或把 `execution_hint.tighten_only` 置为 `true`（tighten）；**永远不能**把 `both → none`、不能新增/修改 `targets`、不能设置 `hard_veto`、不能触发平仓/反手。

---

## 3. 设计

### 3.1 新增纯函数模块 `event_driven/pm_overlay.py`

```python
pm_conflict(p_pm, p_cons, action) -> {
    "state": "agree" | "conflict" | "insufficient",
    "gap": float | None,          # |p_pm - p_cons|
    "dir_pm": -1 | 0 | 1,         # 鹰派方向
    "dir_cons": -1 | 0 | 1,
    "reason": str,
}

overlay_hint(conflict, *, gap_threshold, mode) -> {
    "mode": "none" | "tighten" | "block",
    "reason": str,
}
```

规则（先定死，禁止事后调）：

| 条件 | 结果 |
|---|---|
| `p_pm` 或 `p_cons` 缺失 / PIT 不合法 / 过旧 | `insufficient` → hint `none`（FAIL-OPEN，不因缺 PM 而拦） |
| `action ∈ {between, exact}` | 只比 `gap`，不做方向冲突 |
| `dir_pm == dir_cons`（同向） | `agree` → `none` |
| `dir_pm != dir_cons` 且 `gap ≥ 0.10` | `conflict` → `block` |
| `dir_pm != dir_cons` 且 `0.05 ≤ gap < 0.10` | `conflict` → `tighten` |
| `gap < 0.05` | `agree`（无实质分歧）→ `none` |

> 阈值取 N5 分桶边界（0.05/0.10），先验固定；任何调整必须新版本 + 重跑门禁。

### 3.2 接入点：`EventGateRunner` 可选 provider（加法式）

对齐现有 `m1_provider` / `jev_provider` 模式（`event_gate_runner.py` L270–284）：

```python
pm_overlay_provider: Callable[[datetime, dict], dict] | None = None
```

- provider 返回 `{"state": "off|shadow|enforce", "component": {...}, "veto_hint": {...}}`；
- 无论何模式，都写 `components.pm_overlay`（审计可追溯）；
- 仅当 `state == "enforce"` 且 `veto_hint.mode in {"tighten","block"}` 且非 degraded 时才生效：
  - `block` → `open_block = {"mode": "both", "reason": "pm_conflict: ..."}`；
  - `tighten` → `execution_hint.tighten_only = True`（复用现有字段，见 `event_gate_runner.py` L303–310）；
- `state ∈ {off, shadow}`：`open_block/targets/execution_hint` 字节不变（保证零回归）；
- provider 异常/超时/None：写 `{"available": false, "degraded": true}`，`open_block` 不变。

### 3.3 模式与配置

| 开关 | 默认 | 行为 |
|---|---|---|
| `PM_OVERLAY_MODE` | `off` | `off` 不调用；`shadow` 只写 component；`enforce` 才允许改 `open_block` |
| `PM_OVERLAY_GAP_BLOCK` | `0.10` | 分歧封锁阈值 |
| `PM_OVERLAY_GAP_TIGHTEN` | `0.05` | 分歧收紧阈值 |
| `PM_OVERLAY_MAX_STALE_H` | `24` | `p_pm` 过旧即 `insufficient` |

非法值 fail-closed（拒绝启动/降级 off），不静默改成 enforce。

### 3.4 数据契约与 PIT

| 数据 | 来源 | 约束 |
|---|---|---|
| `p_mkt`（主） | `SPEC-29-PM多场加权共识-v0.1.md`：多场 `p_i` + PIT 规模加权；**预期共识快照 E1 = T−24h** | `N_eff≥2` 才视为共识；`N_eff<2` 只作参考；禁止事后/结算价 |
| `p_pm` | 云端 `pm_proposition_link.p_pre`（只读）；事件前最后一点 | `t < event_ts`；`p∉{0,1}`；距事件 ≤24h；否则 `insufficient` |
| `p_cons`（可选） | N4 报告 `p_cons` 或 `pm_expectation_gap` 现算 | `forecast.available_at ≤ release`；缺 `σ` 不造数；缺失不阻断 overlay |
| `action` | 市场命题 | `above/below/hike/cut` 参与方向冲突；`between/exact` 只比 gap |
| `y` / 收益 | 结算与事件窗收益 | **只用于离线评估**，运行时禁止读取 |

---

## 4. 评估口径（否决价值，不考核概率精度）

### 4.1 主指标

| 指标 | 定义 |
|---|---|
| 冲突率 | `conflict` 事件 / 有效事件 |
| 否决价值 | `avoided_loss − missed_gain`（按 `enforce` 反事实） |
| 误封率 | 被封事件中事后本可盈利的比例 |
| 分歧方向命中 | 冲突桶内 PM 一侧命中率 vs 共识一侧（bootstrap CI） |
| 成本敏感性 | 0/1/2/5bp 下结论是否翻转 |

校准（Brier/ECE）只作**诊断**，不作为接入门禁。

### 4.2 门禁

| 编号 | 条件 | 未过标记 |
|---|---|---|
| **G-PMV-1** | 有效冲突事件 `n≥100`（含事件窗收益） | `insufficient_conflict_sample` |
| **G-PMV-2** | 冲突桶 `n≥30`，PM 侧重命中率/收益的 95% CI 下限 >0，BH 后显著 | `conflict_not_predictive` |
| **G-PMV-3** | `avoided_loss − missed_gain > 0`（5bp 后）；最大回撤不劣化；误封率 ≤30% | `veto_value_negative` |
| **G-PMV-4** | 默认 `off/shadow`；无 live；无 M1；无 `targets` 改动；fail-open | `boundary_violated` |

任一未过 → `pm_overlay_shadow_only`，PM 只留在 `components.pm_overlay`，不得进入 `enforce`。

> 当前事实：事件窗匹配 0/36、冲突桶最大 n=19，**G-PMV-1/2/3 必然不过**；本 SPEC 落地后预期结果是 "shadow 可运行、enforce 不允许"。

---

## 5. 实现计划

| 步骤 | 文件 | 内容 |
|---|---|---|
| P0 | `event_driven/pm_overlay.py`（新增） | `pm_conflict` / `overlay_hint` 纯函数；无 I/O |
| P1 | `tests/test_pm_overlay.py`（新增） | 同向/反向/阈值/缺数 FAIL-OPEN/过旧/`between-exact` |
| P2 | `event_driven/event_gate_runner.py`（改动） | 新增可选 `pm_overlay_provider`；写 `components.pm_overlay`；`enforce` 才改 `open_block` |
| P3 | `tests/test_event_gate_runner_pm.py`（新增） | off 字节不变；shadow 只写；enforce 才 block；异常 fail-open |
| P4 | `scripts/pm_overlay_eval.py`（新增） | 用 N4/N5 rows + 事件样本做反事实否决价值与门禁 |
| P5 | 本地 dry-run + 云端只读 | 只读；输出 `ml_data/experiments/pm_overlay_eval_*.json`；未过门禁写负向决策 |

**不做**：不改 22/50 消费端；不改 `veto_reader` 逻辑；不新增 schema 必填字段（`components.pm_overlay` 为可选加法字段）。

---

## 6. 验收标准

1. `PM_OVERLAY_MODE=off` 时，`event_veto_state.json` 与改造前**字节一致**（除时间戳/audit_id）。
2. `shadow` 时只新增 `components.pm_overlay`，`open_block/targets` 不变。
3. `enforce` 时只可能 `block`（`open_block.mode=both`）或 `tighten`（`execution_hint.tighten_only=true`），绝不产生方向 target、绝不解除已有封锁。
4. 缺 PM/缺共识/过旧/异常 → `insufficient` + `none`，不拦截。
5. 评估脚本输出冲突率、否决价值、误封率、CI、BH；未过门禁写 `pm_overlay_shadow_only`。
6. 原有 29/22/50 测试零回归。

---

## 7. 反模式（禁止）

- 用 PM 覆盖 `MacroView.direction` 或新增 `targets`；
- 用 PM 解除已有 `open_block`；
- 缺 PM 时反而封锁（应 FAIL-OPEN）；
- 用全样本/事后收益反推 `p_pm` 或阈值；
- `shadow` 未跑够样本就切 `enforce`；
- 把误封率当"风险低"忽略不计；
- 用概率 Brier 结果否定/肯定否决价值（两者考核对象不同）。

---

## 8. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-05 | v0.1 | 首版：PM 作为冲突否决接入事件门禁；off/shadow 默认；只收紧不放开；否决价值门禁；22/50 零改动 |
| 2026-12-05 | v0.1-rev | 共识口径改为多场加权 `p_mkt`（关联 `SPEC-29-PM多场加权共识-v0.1.md`）；分析师 `p_cons` 降为可选第二意见 |
| 2026-12-05 | v0.1-impl | 落地 P0/P1/P2：`pm_overlay.py` 纯函数 + `event_gate_runner` 接入点 + `pm_overlay_runtime.py` 运行时 provider；off 字节不变验证通过；enforce 由 `PM_OVERLAY_ALLOW_ENFORCE`（默认 0）门控 |

---

## 9. 落地记录（2026-12-05）

评审通过（`REVIEW-SPEC-29-PM接入事件风控-v0.1.md`）后按 TDD 落地 P0/P1/P2：

- **P0 纯函数**：`event_driven/pm_overlay.py` —— `pm_conflict`（方向映射预注册 `above/hike→+1`、阈值 0.05/0.10、FAIL-OPEN：缺数/过旧/单场 N_eff<2/中性 → insufficient）+ `overlay_hint`（off/shadow 一律 none，enforce 才透传，degraded/非法 mode fail-closed）。22 项单测。
- **P1 接入点**：`event_gate_runner.py` 新增可选 `pm_overlay_provider`（与 `m1_provider`/`jev_provider` 同构）：始终写 `components.pm_overlay` 审计，仅 `state==enforce` 且非 degraded 才改 `open_block`（仅 none→both，不解除已有封锁）或 `execution_hint.tighten_only`。12 项单测覆盖 off 字节不变 / shadow 只写 / enforce block·tighten / 异常 fail-open / 不解除已有封锁。
- **P2 运行时 provider**：`event_driven/pm_overlay_runtime.py` —— `make_pm_overlay_provider(mode, allow_enforce, db_path, consensus_fetcher)`：模式门控 + **enforce 硬门禁**（`allow_enforce=False` 时 enforce 降为 shadow，component 标 `gate_blocked`）+ 可注入 fetcher + 默认 DAL fetcher（探测 pm 表 → 命题粗匹配 → 取 T−24h 价 → `weighted_consensus`；本地无表返回 None）。11 项单测。
- **接线**：`run.py` 加 `PM_OVERLAY_MODE`（off/shadow/enforce，默认 off）+ `PM_OVERLAY_ALLOW_ENFORCE`（默认 0），仅 macro 启用（有 dir_sys）时构造 provider。
- **本地验收**：① `off` 模式 `event_veto_state.json` 决策字段与改造前字节一致（仅 `sector.as_of` 时间戳差异）；② `shadow` 模式出现 `components.pm_overlay` 且不改 `open_block`（本地无 pm_* 表 → `no_pm_data` 留痕）；③ 29 域全量测试零回归。
- **未做 / 待办**：评估脚本 `pm_overlay_eval.py`（等 shadow 累积 n≥50 再补）；enforce 门禁 G-PMV-1/2/3 未过，`PM_OVERLAY_ALLOW_ENFORCE` 保持 0；真实 shadow 样本需代码经 GitHub 部署到云端（本地无 pm_* DAL 表），属 SPEC P5。
