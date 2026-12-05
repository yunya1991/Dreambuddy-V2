# REVIEW — SPEC-29 PM 接入事件风控（v0.1）评审与落地计划

> **评审日期**：2026-12-05
> **评审对象**：`SPEC-29-PM接入事件风控-v0.1.md` + 关联 `SPEC-29-PM多场加权共识-v0.1.md` / N4 / N5
> **评审结论**：**SPEC 可采纳**（定位、边界、门禁均正确）；落地前需补 3 个契约缺口；建议按本计划分阶段 TDD 落地。

---

## 1. SPEC 评审结论

### 1.1 可直接采纳（设计正确）

| 维度 | 评价 | 依据 |
|---|---|---|
| **定位** | ✅ 正确 | 只做「冲突否决」，不做方向/定仓/M1 —— 与 N4（PM Brier 0.1809 劣于基准 0.1389）、N5（分歧不显著 p=0.307）、4 轮特征消融无增益一致；失败成本是机会成本而非本金 |
| **边界** | ✅ 清晰 | overlay 只能 `none→both`(block) 或置 `tighten_only`；**永不能** `both→none`、加 targets、设 hard_veto、平仓/反手 —— 纯加法风险缩减 |
| **模式** | ✅ 同构 | off/shadow/enforce 三档与现有 `m1_provider`/`jev_provider` 完全同构（`event_gate_runner.py` L270-284），fail-open 设计正确 |
| **门禁诚实** | ✅ 不夸大 | G-PMV-1/2/3 当前必然不过（冲突桶最大 n=19 < 100），明确预期「shadow 可运行、enforce 不允许」 |
| **硬约束对齐** | ✅ | 与 VM-1796056924668（M1 影子只审计、过门禁才 promote）、VM-1796130449918（PM 仍 shadow 不接 live）一致 |

### 1.2 落地前需补的契约缺口（SPEC 未展开，必须落地时明确）

| # | 缺口 | 说明 | 落地处理 |
|---|---|---|---|
| **G1** | 运行时 provider 组装未展开 | SPEC §3.2 只给了 provider 接口签名，没说运行时怎么取 `p_mkt` | 新增 `make_pm_overlay_provider()`：macro 事件 → `pm_proposition.match_score` 匹配 DAL 活跃市场 → `pm_dal_source` 取 T−24h 价格/规模 → `weighted_consensus` 算 `p_mkt` → 与 `dir_sys` 比较 |
| **G2** | 方向语义映射缺失 | `dir_sys` 是 `"long"/"short"/"neutral"`（风险资产方向，`rate_expectation_chain.py` L219/222），PM 命题是 `above/below/hike/cut`（鹰派方向）。SPEC §3.1 用 `-1/0/1` 但没给映射规则 | `pm_overlay.py` 内预注册映射：`above/hike → +1`（鹰派 → sys short），`below/cut → -1`（鸽派 → sys long）；`dir_sys` 的 long→−1、short→+1、neutral→0。同向 = 符号相同 |
| **G3** | 触发条件未明确 | pm_overlay 只在 macro 轨 pre_event 窗口才有 `dir_sys`；macro_component 为空 / phase 非 pre_event / 无匹配命题时怎么办 | provider 统一返回 `insufficient` → hint `none`（FAIL-OPEN），写 `components.pm_overlay{available:false}`，`open_block` 字节不变 |
| **G4**（说明） | enforce 双重门控 | `veto_reader.check_open_block` 还检查 `view.enforce`（29 域全局），pm_overlay 自己有 `PM_OVERLAY_MODE=enforce` | 双保险，正确：pm block 写入 open_block 后，仍需 29 域全局 enforce 才被消费端拦截。无需改动 |

### 1.3 不采纳 / 暂不做

- 评估脚本 `pm_overlay_eval.py`（SPEC P4）：当前样本 n=19 < 100，跑出来必然 `shadow_only`。**本次先不做**，等 shadow 累积到 n≥50 再补评估，避免无意义计算。
- 云端只读实跑（SPEC P5）：本地无 `pm_*` DAL 表（见多场共识 SPEC §5.4），本地只能验证「off 字节不变 + provider fail-open」；真实 shadow 留痕需等代码经 GitHub 部署到云端。这是预期内的，不是阻塞。

---

## 2. 代码事实核对（SPEC 描述 vs 现状）

| SPEC 声称 | 代码现状 | 核对 |
|---|---|---|
| `m1_provider`/`jev_provider` 模式在 `event_gate_runner.py` L270-284 | `__init__` L122/124 接收 provider；`run()` L270-284 写 `components.m1`/`components.jev`；L520 注释「M1 影子只写 components 审计不改方向/强度」 | ✅ 一致，pm_overlay 可同构接入 |
| `open_block` 从 macro_payload 取，写入 state | L235 `open_block = macro_payload.get("open_block")`；L295 写入 state | ✅ 一致 |
| `execution_hint.tighten_only` 字段存在 | L304-318 `execution_hint` 含 `tighten_only`（当前来自 rhythm） | ✅ 一致，enforce tighten 可复用 |
| `veto_reader` 消费 `open_block=both` 拦新开不平仓 | `check_open_block` L415-433：`mode=="both"` 拦 long/short，注释「永不触发平仓」 | ✅ 一致 |
| `dir_sys` 取 `MacroView.direction` | `macro_component["direction"]` = `"long"/"short"/"neutral"`（L224 取用，`rate_expectation_chain` L219/222 赋值） | ✅ 存在，编码见 G2 |
| `p_mkt` 多场加权共识已实现 | `pm_consensus_index.weighted_consensus(prices, sizes)` 返回 `{p_mkt, n_eff, disp, confidence, degraded}` | ✅ 已落地（P0） |
| 运行时可取 PM 价格/规模 | `pm_dal_source.load_active_market_dicts` / `load_snapshot_fields` / `load_hourly_prices`；`pm_proposition.match_score` 做命题匹配 | ✅ 积木齐全，provider 可组装 |
| PM 当前未进入 `event_veto_state.json` / `veto_reader` | `event_gate_runner.py` 全文件零 `pm_` 引用；`prediction_market_features` 仅被 experiments/tests 引用 | ✅ 一致，确实未接入 |

---

## 3. 落地计划（TDD，分 4 步）

> 默认 `PM_OVERLAY_MODE=off`，**全程零决策风险**：off 时 event_veto_state.json 字节不变；shadow 只写 `components.pm_overlay` 审计；enforce 被门禁挡住（当前不过），即便误开也只是 block 禁开（不亏本金）。

### 步骤 1（RED）：`event_driven/pm_overlay.py` 纯函数 + 单测
- `pm_conflict(p_mkt, n_eff, disp, dir_sys, action, *, gap_block, gap_tighten, max_stale_h)` → `{state, gap, dir_pm, dir_sys_sign, reason}`
- `overlay_hint(conflict, mode)` → `{mode: none|tighten|block, reason}`
- 方向映射（G2）、阈值规则（SPEC §3.1 表）、FAIL-OPEN（缺数/过旧/单场 N_eff<2 → insufficient → none）、`between/exact` 只比 gap
- 单测：同向/反向/阈值边界/缺数/过旧/between-exact/N_eff<2/disp 高触发 tighten —— 先写测试再实现

### 步骤 2（RED）：`event_gate_runner.py` 接入 `pm_overlay_provider` + 单测
- `__init__` 新增可选 `pm_overlay_provider`（默认 None）
- `run()` 在 jev 之后、state 组装处插入：
  - 始终写 `components.pm_overlay`（审计可追溯）
  - 仅当 `state=="enforce"` 且 hint∈{tighten,block} 且非 degraded：block→`open_block={"mode":"both","reason":...}`；tighten→`execution_hint.tighten_only=True`
  - off/shadow：`open_block`/`targets`/`execution_hint` 字节不变；provider 异常→`{available:false, degraded:true}`，open_block 不变
- 单测（mock provider）：off 字节不变 / shadow 只写 component / enforce block 才改 open_block / enforce tighten / 异常 fail-open / 不解除已有封锁

### 步骤 3（GREEN）：运行时 provider 工厂 `make_pm_overlay_provider()`
- 输入：`moment`、`macro_component`（含 event entity/action/period + direction）
- 流程：`pm_tables_available` 探测 → 无表直接 insufficient（本地 fail-open）→ 构造事件 Proposition → `load_active_market_dicts` + `match_score` 找匹配市场 → `load_hourly_prices`/`load_snapshot_fields` 取 T−24h PIT 价格+规模 → `weighted_consensus` → `pm_conflict` → 返回 `{state, component, veto_hint}`
- 用 fake DAL 单测（对齐 `test_pm_dal_source.py` 模式）：有数据匹配 / 无匹配命题 / 单场 / PIT 过旧 / 无表 fail-open
- **enforce 硬门禁**：provider 读取 `ml_data/experiments/pm_overlay_gate.json`（或环境变量），门禁未过 → 强制返回 `shadow_only`（state 最多 shadow，绝不 enforce）。当前门禁未过，所以即使 `PM_OVERLAY_MODE=enforce` 也被挡回 shadow。

### 步骤 4（接线 + 验证）：`run.py` 注入 + 本地 dry-run
- `run.py` 加 `PM_OVERLAY_MODE`（off/shadow/enforce）门控，默认 off；构造 `make_pm_overlay_provider()` 注入 `EventGateRunner`
- 本地 dry-run：`PM_OVERLAY_MODE=off` 跑一次，diff `runtime/event_veto_state.json` 与 baseline **字节一致**（验收标准 1）；`PM_OVERLAY_MODE=shadow` 跑一次，确认 `components.pm_overlay` 出现且 `open_block` 不变（本地无表 → `available:false`）
- 跑 29 域全量测试，确认零回归
- 更新 SPEC 状态列 + CHANGELOG

### 不做（本次范围外）
- ❌ 评估脚本 `pm_overlay_eval.py`（等 shadow 样本累积）
- ❌ 改 22/50 消费端、改 `veto_reader` 逻辑
- ❌ 新增 schema 必填字段（`components.pm_overlay` 是可选加法字段）
- ❌ 云端部署（代码经 GitHub 同步后由云端拉取，本地只验证）

---

## 4. 验收标准（对齐 SPEC §6）

1. `PM_OVERLAY_MODE=off` → `event_veto_state.json` 与改造前**字节一致**（除时间戳/audit_id）
2. `shadow` → 只新增 `components.pm_overlay`，`open_block`/`targets`/`execution_hint` 不变
3. `enforce`（门禁通过后）→ 只可能 block 或 tighten，绝不产生方向 target、绝不解除已有封锁
4. 缺 PM/缺共识/过旧/异常/无 DAL 表 → insufficient + none，不拦截（FAIL-OPEN）
5. 29 域原有测试零回归

---

## 5. 需你确认的决策点

1. **落地范围**：是否同意按「步骤 1-4」落地（让 shadow 链路在生产可运行、PM 数据真正进入审计流），enforce 由门禁硬挡当前不生效？还是只做步骤 1-2 的骨架（provider 留空）？
   - 推荐：步骤 1-4（shadow 跑通才算真正"接入"，且零风险）

2. **enforce 门禁文件位置**：provider 强制 shadow_only 的门禁状态，是读 `ml_data/experiments/pm_overlay_gate.json`（落盘、可审计），还是直接读环境变量 `PM_OVERLAY_ALLOW_ENFORCE=0`（更简单）？
   - 推荐：环境变量 `PM_OVERLAY_ALLOW_ENFORCE`（默认 0），简单且 fail-closed；未来评估通过后置 1

3. **方向映射（G2）**：`above/hike → +1 鹰派 → 对应 sys short`；`below/cut → -1 → sys long`。是否认可？（这是预注册规则，后续不可随意改）

确认后我即按 TDD 开始落地。
