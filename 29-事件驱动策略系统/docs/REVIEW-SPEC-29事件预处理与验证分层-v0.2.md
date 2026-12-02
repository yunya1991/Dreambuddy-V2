# REVIEW — SPEC-29 事件预处理与分层验证（v0.2）

> **评审日期**：2026-12-02
> **评审对象**：[SPEC-29事件预处理与验证分层-v0.2.md](./SPEC-29事件预处理与验证分层-v0.2.md)
> **关联实现**：`event_driven/event_scope_tier.py`、`event_driven/event_prefilter.py`、`scripts/preprocess_event_samples.py`
> **评审结论**：**不通过（v0.2）**。P0-1~P0-4 已在 v0.3 修复，待复审；修复回执见 §8。

## 1. 评审范围

- SPEC §1–§10；
- 原型实现与 SPEC 的一致性；
- 时间契约、线上 veto 语义、评估门禁的可执行性；
- 与 `TECHNICAL_DESIGN §7.7`、`event_tag`、`abc_sample_builder` 的接口关系。

## 2. P0 阻断项（必须修订后才能进入 G0）

### P0-1｜“技术确认”的时点自相矛盾，存在前视风险

**证据**：
- SPEC §2.4 写“技术确认指标全部来自 `t0` 及之前”；
- SPEC §3 又把 `t0..t0+w` 称为“技术确认窗”，并规定 `decision_ts = t0+w`；
- 原型 `event_prefilter.build_snapshot` 只读取样本行的 `features` / `micro_features`，而 `abc_sample_builder.trailing_features` 是 `t0` 及之前派生。

**问题**：若指标只用 `t0` 及之前，它只是“事前状态过滤”，不是对事件影响的确认；若改用 `t0..t0+w`，则必须重算指标，并把入场与标签后移。两者不能同时成立。

**影响**：当前实现无法完成“事件确认”，G1 时间契约无法通过；若后续改成事后指标却不改标签起点，会产生前视泄漏。

**修订要求**（二选一，推荐 A）：
- **A. 两阶段**：`pre_filter`（`t0` 前，分类/来源/事前状态）→ `confirm`（`t0..decision_ts`，事件后指标）→ 入场/标签从 `decision_ts` 起算；
- **B. 放弃事件确认**：删除 §2.4 的“确认窗”表述，只保留事前过滤，并重命名模块避免“confirm”歧义。

### P0-2｜tier5 来源可信度门未实现

**证据**：SPEC §2.3 要求 tier5 必须过来源门（actor 权威度 ≥0.75 或多源 ≥2、credibility ≥0.4）；原型 `prefilter_event` 只判断 tier 与技术确认，未调用 `event_tag` / `credibility`，也没有 `source_count` 参数。

**影响**：战争、制裁等 tier5 谣言可直接入选，违背“高权重防谣”的核心目的。

**修订要求**：
- 在 `prefilter_event` 前增加 credibility/source_count 输入；
- 定义 actor/source_count 缺失时的行为（建议 fail-closed：拒绝，记 `low_credibility`）；
- 补对应单元测试（高权威单源通过、低权威单源拒绝、双源通过）。

### P0-3｜线上 veto 语义不对称，可能移除保护

**证据**：SPEC §4.1 规定 `rejected` 不触发新 veto。

**问题**：29 是 veto 系统，“不触发新 veto”等于对可能不利的事件不设防；unknown/低 tier 事件也可能有大影响。当前 SPEC 只写了“已有持仓的止损/止盈不受影响”，没有约束“不得清除已有 veto”。

**修订要求**：
- 明确 `rejected` 只影响“新增 veto”，**不得清除已有 veto**；
- tier4/5 禁止因缺技术数据被 hard reject（只允许来源门拒绝）；
- unknown 默认不新增 veto，但必须写审计并触发告警；
- 增加“过滤前后 veto 净收益”必须非劣的硬条件。

### P0-4｜`decision_ts` 与执行链实际入场时序未对齐

**证据**：SPEC §3 要求 `entry_ts >= decision_ts = t0+w`，`w` 为 4/4/6/8/12h；但 29 当前 gate、22 网关、11 执行器的实际入场时序未定义如何延迟。

**影响**：线上要么无法执行该契约，要么执行时绕过确认；G1 只能在离线自洽，线上不等价。

**修订要求**：
- 给出 22/11 的接入点与时序图；
- 明确“事件后立即入场”的策略是否禁用确认（若禁用，只能做 `pre_filter`）；
- 若无法延迟入场，则必须把确认窗改为“事前状态窗”，不得称为确认。

## 3. P1 重要问题（G0/G2 前完成）

| 编号 | 问题 | 修订要求 |
|---|---|---|
| P1-1 | rejected pool 未落盘 | `preprocess_event_samples.py` 同时输出 `rejected.jsonl` + 拒绝原因审计 |
| P1-2 | G2 随机对照不可复现 | 随机过滤按 `event_id` 采样、固定 seed、多次重复；过滤后事件数 <500 的 fallback 明确 |
| P1-3 | G0 标注协议缺失 | 规定标注人、rubric、双人一致性/kappa、争议裁决流程 |
| P1-4 | `policy_version` schema 缺失 | 定义 hash 字段（commit/阈值/指标/数据口径）、存储位置、比较方式 |
| P1-5 | “验证更敏感”无操作指标 | 定义 recall@FPR、确认延迟、precision；阈值需校准并记录 |
| P1-6 | tier5 来源数据缺失的降级未定义 | 与 39 确认 actor/source_count 可用性；缺失时 fail-closed |
| P1-7 | 过滤后样本量不足 | 定义 <500 事件时的分层/降级训练策略，不得硬凑 |

## 4. P2 次要问题

- `EVENT_PREFILTER_ENFORCE` 未加入 29 配置开关表（§3.3）。
- G3 “低价值事件拦截率显著上升”缺少具体阈值与置信区间。
- 文件命名与版本已统一为 v0.2（本次已修正）。

## 5. 条款对照

| SPEC 条款 | 评审结论 |
|---|---|
| §2.1 统一过滤层 | ✅ 合理 |
| §2.2 六层权重 | ✅ 合理，但阈值需校准 |
| §2.3 来源可信度门 | ❌ P0-2 未实现 |
| §2.4 技术确认门 | ❌ P0-1 时点矛盾 |
| §2.5 缺失行为 | ⚠️ tier5 与 P0-2 联动，需补来源缺失分支 |
| §3 时间契约 | ❌ P0-1 / P0-4 |
| §4.1 线上决策位置 | ❌ P0-3 veto 语义 |
| §4.2 训练/线上一致性 | ✅ 合理，补 policy hash |
| §4.3 低置信度 | ✅ 合理 |
| §4.4 选择性偏差 | ✅ 方向正确，已补两条硬约束 |
| §5 G0/G1/G2/G3 | ⚠️ G1 被 P0-1 阻断；G2/G3 需补可复现细则 |
| §6 实施阶段 | ⚠️ P3 前置条件需引用两条硬约束 |

## 6. 复审条件

1. P0-1~P0-4 全部修订，并附时间轴图/时序图；
2. 补 P0-2、P0-3 的单元测试；
3. P1-1~P1-3 在 G0/G2 前完成；
4. 提交 v0.3 复审，通过后再启动 G0 标注。

## 7. 评审检查清单（后续版本复用）

- [ ] 确认窗、决策时点、入场、标签四者严格有序；
- [ ] 确认指标的时间戳全部 ≤ decision_ts；
- [ ] 训练与线上调用同一函数、同一 policy hash；
- [ ] 过滤后训练集与 unfiltered 评估集分离；
- [ ] 随机过滤对照组可复现；
- [ ] rejected 事件不删除、可审计、可反事实；
- [ ] veto 系统：过滤不得清除已有保护；
- [ ] 样本量与稀有层统计功效达标；
- [ ] 回滚开关与版本追溯可用。

## 8. 修复回执（v0.3，2026-12-02）

| 编号 | 修复内容 | 证据 |
|---|---|---|
| P0-1 | 拆分两阶段：`event_prefilter` 只做事前过滤；事件后确认用 `technical_confirm.confirm_event`；SPEC §2.1/§2.4/§3 已重写 | `tests/test_technical_confirm.py`、`tests/test_event_prefilter.py` |
| P0-2 | tier5 来源门落地：actor 权威度/多源/high cred；缺失/不足分别 `missing_source_credibility`/`low_credibility`/`insufficient_source` | `event_prefilter._source_gate`、`tests/test_event_prefilter.py::TestSourceGate` |
| P0-3 | 决策新增 `veto_action` 与 `preserve_existing_veto=True`；拒绝只跳过新增 veto | `PrefilterDecision`、`tests/test_event_prefilter.py::TestVetoSemantics`、SPEC §4.1 |
| P0-4 | `decision_ts = entry_ts`（`confirm_event` 返回），时间轴与 G1 五条检查已固化 | SPEC §3/§5 G1；`technical_confirm.confirm_event` |
| P1-1 | 预处理脚本输出 rejected pool（含 prefilter 审计） | `scripts/preprocess_event_samples.py --out-rejected` |
| P1-2 | event 级、固定 seed 随机对照；支持多次 seed | `random_event_sample`、`--random-baseline/--seed` |
| P1-3 | G0 标注协议：rubric、双人 kappa、裁决 | SPEC §5 G0 |
| P1-4 | `POLICY_VERSION` hash 写入每条决策 | `event_prefilter.POLICY_VERSION`、决策 `policy_version` |
| P1-5 | 敏感度指标：recall@FPR、confirmation_latency_h、precision | SPEC §7.1 |
| P1-6 | 历史样本透传 `actor/credibility/source_count`；缺失 fail-closed | `abc_sample_builder`、`test_source_fields_propagate_to_samples` |
| P1-7 | 过滤后 <500 独立事件判定样本不足，不硬凑 | SPEC §5 G2 |
| P2 | 配置开关表、G3 拦截率阈值、命名统一 v0.3 | SPEC §7.3/§5 G3 |

**复审状态**：P0 已修复；P1-1~P1-7 与 P2 已落地文档/脚本；待复审确认后进入 G0。
