# EVAL-65 模型评测协议（I-08）

- 状态：v1.0 · 2026-12-24
- 适用：29 域新闻事件结构化标注数据集（`news_event_v1`）上的模型评测
- 实现：`scripts/eval_model.py`（纯标准库，可复算）
- 上游口径：[SPEC-65 标注系统 v0.1](./SPEC-65-标注系统-v0.1.md)（gold 准入）、[SPEC-65 v0.2](./SPEC-65-标注体系完善-v0.2.md)（rationale / ordinal α / embargo）

## 1. 目的与边界

| 层 | 度量 | 回答的问题 | 不回答 |
|---|---|---|---|
| 数据质量 | Krippendorff α / Cohen κ（65 `agree.py` + `gate.py`） | 标注员之间是否一致、gold 是否可信 | 模型好不好 |
| 模型性能 | 本协议（F1 / MAE / accuracy + CI） | 模型在这批 gold 上好不好 | 数据可不可信 |

**两条线互不替代**：α 不达标时先修标注手册，不得靠调模型掩盖；F1 不达标时先看是否数据量/类别失衡，不得靠下调 α 阈值"通过"。

## 2. held-out 集口径（必须固定）

一条样本进入评测集需同时满足：

1. `context.split == "test"`，且不在 I-05 的 48h embargo 窗口内（embargo 事件不生成任务，天然不出现）；
2. 已通过 65 的 gold 准入（`label_source ∈ {human_single, human_double, arbitrated}`），`llm_coldstart` / `rule` / `market_outcome` 一律排除；
3. 归属某个**冻结快照**：`dataset.snapshot_hash`（sha256）写入评测报告，快照变化即视为新评测，不与旧结果直接比较；
4. 一旦开评，**评测集不再接受任何标注修订**；需要修订时先出新快照并重跑基线。

**dev 集（N2，2026-12-24 起）**：`sampler.split_events()` 另产出 `dev` 桶（boundary 之后区间的前 10%，且与 `test` 之间保留 48h embargo）。prompt 调优**只准**在 dev 上调，`test` 只用于最终报告；调用 del dev 结果冒充 test 结果等同泄漏。

## 3. 数据格式

gold（`gold-*.jsonl`，由 65 export 产出）：

```json
{"task_id":"T-20261224-000001","text":"美联储宣布降息 50 个基点","labels":{"event_type":"monetary_policy","direction":"positive","importance":"5"},"rationale":{"event_type":"..."},"label_source":"human_double"}
```

预测（任意模型产出，与 gold 同构的最小集）：

```json
{"task_id":"T-20261224-000001","labels":{"event_type":"monetary_policy","direction":"positive","importance":"5"},"rationale":{"event_type":"..."}}
```

- 按 `task_id` 对齐；**不做模糊匹配**。
- gold 有、预测无 → `missing`；预测有、gold 无 → `extra`。两者都计入报告，`coverage = n_evaluated / n_gold`。
- 单条解析失败写 `error` 字段，**不中断整批**。

## 4. 指标定义

| 指标 | 定义 | 主/辅 |
|---|---|---|
| `event_type` per-class F1 | 各类 `2PR/(P+R)`；P/R 的 0 除记 0 | 辅（定位弱类别） |
| `event_type` macro-F1 | 仅对 `support>0` 的类别取 F1 均值 | **主**（类别不均衡首选） |
| `event_type` micro-F1 | 单标签多类下等于 accuracy | 辅 |
| `importance` MAE | `mean(|gold − pred|)`，取值域 1–5；非数值预测计 `invalid` 并剔除 | **主** |
| `importance` exact | 完全命中率 | 辅 |
| `direction` accuracy | 三分类准确率 | **主** |
| `direction` 混淆矩阵 | 行=gold，列=pred，固定列序 `positive / neutral / negative` | 诊断 |
| `coverage` | 有预测的比例；<0.95 时 CLI 退出码 1 | 门禁前置 |

## 5. 对照协议（基线 vs 候选）

| 项 | 规定 |
|---|---|
| 基线 | DeepSeek 零样本（`deepseek-chat`），同一 prompt 模板 |
| 候选 | 微调 4B（生成式，输出 labels + rationale） |
| prompt | 由 `eval_model.build_prompt()` 统一生成：**只含 title/text + 标签定义**，禁止注入 `objective_hint` / `p_mag_oof` / `forward_return*` |
| 解码 | `temperature=0`、`response_format=json_object`；多次采样时取中位，不取最好 |
| 环境 | 同一 gold 快照、同一 schema 版本（`schema_hash` 必须一致） |
| 失败处理 | 单条失败记 `error`；失败率 >5% 的报告标注「不可比」 |

**改善判定（本协议新增，需评审确认）**：候选相对基线需同时满足 `macro-F1 Δ ≥ +0.03` 且 `importance MAE Δ ≤ −0.10`；只提升其一视为「方向不一致」，不下晋升结论。

## 6. 显著性与样本要求

- 报告附 bootstrap 95% CI（`bootstrap_ci`，1000 次，`seed=42`，可复算）；
- 评测样本 `< 200` 时，即使点估计改善也必须在报告标 `insufficient_sample`，不得据此晋升；
- 两模型 CI 重叠时结论写「未检出差异」，禁止用点估计排序。

## 7. 重训触发条件

满足任一即触发重训并重跑本协议：

1. 标注一致性 `|Δα| > 0.1`（相对上次评测所用 gold）；
2. held-out `macro-F1` 下降 `> 5%`（相对上线模型）；
3. 新增 gold `≥ 500` 条；
4. `schema_version` 变更（如 v1.1.0 → 后续版本，标签域或 metric 变化）。

## 8. 产物与命名

```
runtime/eval/
  pred-base-deepseek-<snapshot8>.jsonl   # 基线预测
  pred-ft-4b-<snapshot8>.jsonl           # 候选预测
  report-<YYYYMMDD>-<snapshot8>.json     # 对照表 + 全量指标 + CI
```

报告必须含：`gold` 路径、两模型预测路径、`snapshot_hash`、`schema_hash`、`table`（对照行）、`n_missing` / `n_extra`、CI、以及「MAE 越低越好、Δ=候选−基线」的符号说明。

### 8.1 `manifest-*.json` 的 `quality` 字段枚举（导出侧口径）

| 字段 | 取值 | 含义 |
|---|---|---|
| `alpha` | float / null | overall α；null = 不可算（单标注或样本不足），此时门禁按 degraded 处理 |
| `alpha_metric` | `nominal` / `ordinal` / `mixed` | 全体标签统一 nominal → `nominal`；统一 ordinal → `ordinal`；**混合（importance=ordinal、其余 nominal）→ `mixed`**。`mixed` 时 `alpha` 为各可算标签的均值，**跨版本比较 α 必须同时核对本字段**，否则 ordinal 与 nominal 混比会误判 |
| `kappa` | float / null | Cohen's κ，**参考值非门禁项**；null 情形见 §12.1 |
| `report_kappa` | bool | 契约开关（`news_event_v1@1.1.0` 为 true）；false 时 `kappa` 恒为 null |

`degraded` 为单字符串，多个原因以 `;` 拼接，例如 `single_annotator;long_tail:fiscal_policy(n=70)`（长尾标记来自 I-04，只标记不拦截）。

**顶层 `warnings`（N3）**：可选数组，敏感信息扫描命中时写出，形如 `["sensitive:phone(n=2)"]`。命中**不阻断**导出，但评测前须人工抽检——若命中样本落在 held-out，需先确认是否脱敏再冻结快照。

**导出同批产物**：`gold-*.jsonl` / `sft-*.jsonl`（ChatML，N1）/ `manifest-*.json` / `DATASET-*.md`（数据卡，N5，含用途与禁止用途）。

## 9. 运行方式

```bash
# 1) 生成基线预测（缺 DEEPSEEK_API_KEY 时退出码 2，绝不伪造预测）
python3 65-标注系统工程/scripts/eval_model.py predict \
  --gold runtime/gold-20261224.jsonl --out runtime/eval/pred-base.jsonl

# 2) 对照评测（不给 --candidate 时只评基线）
python3 65-标注系统工程/scripts/eval_model.py eval \
  --gold runtime/gold-20261224.jsonl \
  --baseline runtime/eval/pred-base.jsonl \
  --candidate runtime/eval/pred-ft.jsonl \
  --out runtime/eval/report-20261224.json
```

### 9.1 退出码语义（运维判读用）

| 退出码 | 出处 | 含义 | 产物行为 |
|---|---|---|---|
| 0 | `core/export.py` `export()` / `eval_model.py eval` | 成功 | export：gold + manifest 均写出；eval：报告写出 |
| 1 | `eval_model.py eval` | `coverage < 0.95` | 报告**仍写出**（含 `coverage` 字段），退出码仅提示覆盖率不足，**不得**据此判定模型优劣 |
| 2 | `eval_model.py predict` / `scripts/audit_event_type_bias.py` | 缺 `DEEPSEEK_API_KEY` / 数据源不存在 | **不产出伪造预测、不产出伪造统计**，直接退出 |
| 3 | `core/export.py` `export()` | 门禁未通过（`gate_result["pass"] = false`） | **manifest 写出、gold 不写**（`gold_path = None`）——属预期行为，**不要误判为"导出成功但文件为空"** |

> 排查记忆点：看到 manifest 却没有 gold 文件，先看 `gate.evaluate()` 的四条 check（G-alpha / G-agree / G-quota / G-leak），最常见是 **G-quota 样本不足**，而非程序故障。

## 10. 不做的事

- 不做在线 A/B / 灰度流量（评测只在离线 gold 上）；
- 不做 RLHF / DPO 训练（DPO pair 构造见 I-09，仅到数据构造）；
- 不用评测集调 prompt 后再报同一集结果（prompt 调优须用独立的 dev 集，否则等同泄漏）；
- 不改 65 的 gold 准入纪律来「凑」评测样本。

## 11. 风险与降级

| 风险 | 降级口径 |
|---|---|
| 无 GPU，微调侧跑不了 | 只报 API 侧基线 + 人工一致性（α/κ）作代理，报告标 `no_candidate`，**不得**宣称微调优劣 |
| 评测样本不足 200 | 只出 CI，不出晋升结论 |
| DeepSeek API 不可用 | 基线预测沿用上次冻结文件并注明日期；无冻结文件则本次评测不产出结论 |
| 类别极端不均衡（fiscal 70 条） | 以 macro-F1 为主指标，per-class F1 只作诊断；fiscal 单独标注样本量 |

## 12. 与门禁的关系

`gate.py` 的 G-alpha / G-agree / G-quota / G-leak 决定「数据能否进训练」；本协议决定「模型能否晋升」。二者串行：**gate 不通过 → 不产出 gold → 不进入评测**。

### 12.1 κ 为 null 的三种情形（**不是异常**）

`agree.cohen_kappa` 只在严格双标注者场景可算，下列任一成立即返回 `None`。**门禁只看 α，不要因 κ 为空判定数据有问题**：

1. **不是全部任务双标**：存在单标注任务（`pair_units != multi_annotator_units`）；
2. **标注者对不唯一**：同时存在 A/B 与 A/C 两组配对（`len(annotator_pairs) > 1`）；
3. **某标签两方完全一致**：该标签 `p_e = 1`，κ 为 0/0 无定义 → 实现保守地把 `overall` 也置 `None`。

情形 3 已在实际运行中命中：`event_type` / `direction` 双方全一致、`importance` 有分歧 → `kappa.overall = null`，而同批数据的 `alpha = 0.667` 仍正常给出。**结论：以 α 为唯一门禁判据，κ 仅用于双标且各标签均有分歧时的趋势参考。**

## 13. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-12-24 | 初版（I-08）：held-out 口径、指标、对照协议、重训触发 |
| 2026-12-24 | 按 [REVIEW-65 落地核对](./REVIEW-65-平台落地核对-20261224.md) 补齐三处口径：§8.1 `quality` 字段枚举（含 `mixed`）、§9.1 退出码语义、§12.1 κ 为 null 的三种情形 |
