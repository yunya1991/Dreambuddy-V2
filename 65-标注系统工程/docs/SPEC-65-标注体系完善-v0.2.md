# SPEC-65 标注体系完善 v0.2（调研结论驱动）

- 状态：I-01 ~ I-08 已落地（2026-12-24）；I-09 构造器已落地但实测数据不支持训练；三图沿用既有 `docs/DESIGN-65-annotation-{arch,data}.md` + `DESIGN-65-annotation-frontend.html`（v0.2 增量已并入，不另建文件）；I-10 已产出审计与改进清单；I-11 标注员操作手册已落地（开标前置）
- 基线：v0.1 已落地并提交（`87397448a`，31 文件，测试 65:91 / 64:266）
- 本版目标：把"分类标注集"升级为"结构化判断 + 理由"数据集，并修正 4 处方法论缺陷
- 变更来源：业界 SFT 数据工程共识 + 项目内 48 域标注校准先例 + 65 P0 实测数据

---

## 1. 调研结论

### 1.1 业界共识（SFT 数据工程）

| 结论 | 出处/依据 | 对我们的含义 |
|---|---|---|
| 1k 条带推理解释 > 52k 条裸答案 | LIMA (Meta, 2023) | 缺 rationale 是当前数据最大短板 |
| 标注指南一致性 > 标注员数量 | InstructGPT 标注实践 | 阈值与校准流程必须统一，不能各域一套 |
| 长尾类 < 100 条不可训 | 通用配比经验（类别 F1 崩塌阈值） | `fiscal` 仅 70 条，必须扩源或合并 |
| 预标注 + 人工校正 = 效率 3–5× | Scale/Surge 等标注平台实践 | 纯手工不可持续，需解耦"建议"与"标签来源" |
| 时序数据必须 purge + embargo | 金融 ML 防泄漏标准 | 24h 前瞻收益会跨切分边界泄漏 |
| 有序标签用 ordinal metric | Krippendorff (2011) 原文 | `importance` 用 nominal α 是统计量错误 |

### 1.2 项目内先例（48 涌现架构，2026-11）

已有一次完整标注校准，方法可直接复用：

- 240 条分层抽样，**冻结 sha256**（`f63a15c1`）
- Agent A（严格架构师）/ Agent B（务实工程师）双盲独立标注
- 结果：Cohen κ = 0.7301（阈值 ≥0.60）、Krippendorff α = 0.8373（阈值 ≥0.67）、一致率 83.8%、差 >1 档分歧 = 0
- 脚本：`build_calibration_samples.py` → `merge_and_calibrate.py` → `review_calibration.py`

**结论**：65 的 α 阈值 0.75 与 48 的 0.67 冲突，会造成同一批数据在两域判定相反。必须统一。

### 1.3 九项差距

| 编号 | 差距 | 严重度 |
|---|---|---|
| I-01 | 标签无 rationale，SFT 无法泛化 | P0 |
| I-02 | `importance`（1–5 有序）用 nominal α | P0 |
| I-03 | α 阈值 0.75 vs 项目先例 0.67；未同时报 κ | P0 |
| I-04 | `fiscal` 仅 70 条，训不出可用类别 | P1 |
| I-05 | 切分未接 64 的 purge + embargo | P1 |
| I-06 | 无预标注，效率低 3–5× | P1 |
| I-07 | 仅 title 精确去重，缺 near-dup | P2 |
| I-08 | 有标注一致性，无模型评测协议 | P2 |
| I-09 | 482k RL 样本未用于 DPO pair 构造 | P2 |

---

## 2. 训练目标调整（用户已确认：选 B 变体）

**从"分类"改为"结构化判断生成（含理由）"**。

| 项 | v0.1（现状） | v0.2（目标） |
|---|---|---|
| 输入 | 事件 title + context | 同左 |
| 输出 | 三个标签值 | 三个标签值 + 每个标签的 rationale |
| 训练形态 | 分类头 | 指令微调（生成结构化 JSON） |
| 下游用途 | 打标 | 打标 + **前端辅助思考推理**（输出可解释） |

输出示例（gold 单条）：

```json
{
  "task_id": "T-20261224-000001",
  "text": "美联储宣布降息 50 个基点",
  "labels": {
    "event_type": "monetary_policy",
    "direction": "positive",
    "importance": "5"
  },
  "rationale": {
    "event_type": "主体为美联储，工具为利率，属货币政策",
    "direction": "降息改善流动性预期，风险资产偏多",
    "importance": "50bp 超常规幅度，且为全球定价锚"
  }
}
```

---

## 3. 改进清单（落地时逐项对照）

### I-01 为标签增加 rationale（P0）

- 现状：label_schema 只有 `values` / `decision_rule`，无逐条理由字段
- 目标：
  - 64 契约 label 级新增 `rationale_required: bool`（默认 false）
  - `annotation_record` 新增 `rationale: {label_name: string}`，长度 ≤120 字
  - 三个标签全部设 `rationale_required: true`（试点期先要求，跑 50 条后评估负担）
  - gold jsonl 每条带 `rationale`
- 验收：
  - `pytest 65/tests/test_contracts.py` 覆盖新字段校验
  - `pytest 65/tests/test_api_tasks.py` 覆盖"缺 rationale 返回 422"
  - 前端标注卡片每标签下有理由输入框，未填不可提交
- 影响：64 `label_schema.v1.json` + `registry/label_schema_active.json`、65 `contracts/*`、`api/server.py`、`web/index.html`、`core/gate.py`（gold 输出带 rationale）
- 风险：标注耗时 +30%，需在 50 条后复评是否降为"仅 importance 必填"

### I-02 importance 改用 ordinal α（P0）

- 现状：`alpha_nominal` 对 1–5 按无序处理，"3 vs 4"与"1 vs 5"等价
- 目标：
  - `alpha_nominal(units, metric="nominal"|"ordinal")`
  - ordinal 用秩距离加权：`δ²(c,k) = (Σ_{g=c..k} n_g − (n_c+n_k)/2)²`
  - schema label 级新增 `metric`，importance 设 `ordinal`
- 验收：
  - known-answer：5 个标注者全给 3 → α=1.0；两人给 3/4 vs 3/5，ordinal α 应高于 nominal α
  - `test_agree.py` 新增 3 条 ordinal 用例
- 影响：`core/agree.py`、64 契约、`core/gate.py`（按标签选 metric）
- 风险：ordinal α 实现易错，必须有手算对照用例

### I-03 阈值对齐 0.67 + 同时报 κ（P0）

- 现状：`min_alpha: 0.75`，明确不报 κ
- 目标：
  - `min_alpha` 0.75 → **0.67**（对齐 48 域先例，理由写入契约注释）
  - 新增 `report_kappa: true`（manifest 的 `quality.kappa` 为**参考值，非门禁项**）
  - 报 κ 只支持双标注者场景，多标注者时为 null
- 验收：
  - `test_gate.py`：α=0.70 时 G-alpha 应 PASS（旧阈值会 FAIL）
  - manifest 含 `quality.kappa` 字段且契约校验通过
- 影响：64 契约、`core/agree.py`（加 `cohen_kappa`）、`core/gate.py`、`core/export.py`
- 风险：阈值下调会被误读为"降标准"，需在 SPEC 与契约同时写明依据

### I-04 fiscal 类别处置（P1）— 探查后改为 C 方案

**只读探查证据（2026-12-24，`39-金融语义蒸馏系统/semantic_events.jsonl`）**：

| 指标 | 实测 |
|---|---|
| 总行数 / 唯一 raw | 82,691 / 72,321（重复率 12.5%） |
| timestamp 范围 | **2026-11-21 ~ 2026-12-24（仅约 1 个月）** |
| fiscal 关键词严格命中 | **2,053** 条（宽松 2,372） |
| `event.type` 分布 | `macro_other` 59,508 / `product` 7,292 / `regulatory` 5,012 / `rate_decision` 2,256 …（**无 fiscal 类**） |

结论：**A 方案不可行**，原因不是数量不足（2,053 远超 300），而是 **39 域时间轴只有近 1 个月，与 29 域的 1400 天历史完全不重叠**。混入会破坏时间切分（train 在历史、test 全落在最近一月），且引入 finbert 弱标签污染。

同时，fiscal 在 29 域池中 78 条、P0 配额 70 条，**已满足 G-quota 的 `min_samples_per_value=50`**，门禁层面从未失败。

- 现状：`monetary 1718 / macro 175 / fiscal 78`，配额 1291/139/70
- 目标（C 方案）：**保持四分类不变，不改 64 契约**
  - 维持 fiscal 70 条，接受其分类 F1 偏低的事实
  - 补偿手段：class_weight 分层 + fiscal 样本 rationale 质量优先（用质量补数量）
  - 在 manifest 的 `degraded` 中记录 `long_tail:fiscal_policy(n=70)`
- 验收：
  - `test_taskgen`：fiscal 配额 ≥ 50（现状已满足）
  - `test_export`：manifest 含 `degraded` 长尾标记
- 影响：`core/gate.py`（长尾标记）、`core/export.py`（degraded 输出）
- 风险：fiscal 类别在生成式任务上仍偏弱，待 I-08 评测协议量化后再决定是否合并

### I-10 核查 29 域 event_type 分类规则偏差（P1，探查新发现）

- 事实：39 域**近 1 个月**就有 2,053 条 fiscal 相关新闻，而 29 域**近 1400 天**仅 78 条 fiscal 事件，相差 2 个数量级，比例上极不合理。
- 判断：29 域的事件分类规则可能把财政类新闻误判为 `macro_other` / `monetary_policy`，属**数据质量缺陷**而非真实分布。
- 目标：抽样 100 条 29 域 `monetary_policy` / `macro_data` 样本，人工核对是否存在财政类误判；若误判率 >15%，修订 29 域分类规则。
- 验收：产出 `docs/AUDIT-29-event-type-bias.md`，含误判率与修订建议
- 已落地（2026-12-24）：`docs/AUDIT-29-event-type-bias.md` + 可复算脚本 `scripts/audit_event_type_bias.py`（词表代码内声明）+ 9 条用例。实测：唯一 title 3,492、monetary 疑似漏标 24（0.8%）、fiscal 链上误标 4（4.7%）、monetary 正向 3,042（99.4%）、**综合 0.86% ≪ 15%** → 不改 29 域规则，缺陷 1/2 列入 29 域改进清单（另立 SPEC）
- 追加（2026-12-24）：30 条疑似样本**逐条人工判类** → 真实误判 **8 条（0.23%）**，三类缺陷的可执行改法见 [IMPROVE-29-event-type-rules.md](./IMPROVE-29-event-type-rules.md)
- 影响：只读审计，不改 29 域代码（修订需另立 SPEC）
- 风险：若确实存在系统性误判，当前 1,500 条标注任务的 `event_type_hint` 参考值不可靠

### I-11 标注员操作手册（P0，开标前置）

- 缺口：65 此前无手册，而 SPEC / EVAL / DECISION 多处引用「α 不达标先修手册」；1,500 条标注的一致性前提缺失
- 目标：把 64 契约的 `decision_rule` / `boundary_cases` 转成可执行内容——判定树、五档锚例、rationale 三段式、盲标纪律、反模式、自检清单、门禁与标注员的关系
- 验收：`test -f 65-*/docs/GUIDE-65-标注员操作手册.md`，且与 `news_event_v1@1.1.0` 逐项对齐：四分类、direction 以 `crypto_l1l2` 为主标的且不看已实现涨跌、importance「先范围后强度」、α ≥ 0.67、κ 仅参考、G-agree ≥ 0.85、rationale 缺失即 422
- 已落地（2026-12-24）：`docs/GUIDE-65-标注员操作手册.md`（13 节）；吸收 I-10 审计的三类 hint 不可靠样本（补贴营销 / D3M 债务上限 / 预算案附带 GDP·CPI）
- 影响：纯文档，无代码与契约变更
- 风险：锚例为示意（非真实样本），首批 50 条后需按实际分歧修订一版

### I-05 切分接 64 的 purge + embargo（P1）

- 现状：`sampler.filter_split` 按事件最早 ts 切，无 embargo
- 目标：
  - 复用 64 域 `purge+embargo` 切分器（`64/contracts` 已有实现）
  - 事件级切分 + 在 train/test 之间插入 embargo 窗口（默认 48h，覆盖 24h 前瞻）
- 验收：
  - `test_sampler`：test 集最早 ts − train 集最晚 ts ≥ 48h
  - 与 64 切分器对拍：同一输入产生相同 split 标签
- 影响：`core/sampler.py`、`tests/test_taskgen.py`
- 风险：64 切分器面向样本级，事件级需包装；embargo 会让 test 集变小（可从 1,456 降到约 1,300）

### I-06 预标注 suggestion 与标签来源解耦（P1）

- 现状：C10 禁止 `llm_coldstart` 进 gold（正确），但也没有"建议"通道
- 目标：
  - `annotation_task` 新增 `suggestions: {label_name: {value, confidence, by}}`，**只作界面提示**
  - 人工确认后 `label_source` 仍为 `human_double`/`human_single`，suggestion 记入 `provenance`
  - gold 准入纪律不变：`llm_coldstart` 依旧排除
- 验收：
  - `test_api_tasks`：带 suggestion 的任务返回 suggestion 字段；提交后 record 的 `label_source` 不因 suggestion 改变
  - `test_gate`：只有 suggestion、无人工确认的任务不得进 gold
- 影响：`contracts/annotation_task.v1.json`、`api/server.py`、`web/index.html`、`core/gate.py`
- 风险：标注员可能盲从 suggestion，导致 α 虚高 → 建议界面默认折叠，需点击才展开

### I-07 near-duplicate 去重（P2）

- 现状：title 精确匹配聚合
- 目标：MinHash（标准库自实现，不引第三方）+ 阈值 0.9 聚类，跨聚类只保留最早一条
- 验收：构造 3 组近似标题用例，应聚合为 3 个事件而非 5 个
- 影响：`core/sampler.py`
- 风险：中文标题 MinHash 需字符级 shingling（2-gram）

### I-08 模型评测协议（P2）

- 现状：只有标注一致性（α），无模型性能口径
- 目标：新增 `docs/EVAL-65-模型评测协议.md`，定义
  - held-out test 集（I-05 后固定）
  - 指标：per-class F1（event_type）、ordinal MAE（importance）、方向准确率 + 混淆矩阵
  - 基线：DeepSeek API 零样本 vs 微调 4B，同一 prompt 模板
  - 重训触发：`α 变化 >0.1` 或 `test F1 下降 >5%` 或 `新增 ≥500 条 gold`
- 验收：文档评审通过；脚本 `scripts/eval_model.py` 能跑出基线与微调的对照表
- 影响：新增文档 + 脚本；无代码侵入
- 风险：需要 GPU 才能跑微调侧，先用 API 侧基线 + 人工标注一致性作代理

### I-09 DPO pair 构造（P2）— 构造器已落地，**实测数据不支持训练**

> 完整证据链与解禁条件见 [DECISION-65-I09-DPO数据否决.md](./DECISION-65-I09-DPO数据否决.md)（含阈值/粒度稳健性检验、镜像盈亏证明、替代解释排除）。

- 现状：23 域 482,343 行 `shadow_rl_samples.jsonl` 未使用
- 目标：从 RL 样本的 reward 差构造 chosen/rejected 对，输出 `dpo-*.jsonl`
- 影响：新增 `core/dpo.py` + `scripts/build_dpo_pairs.py`（产物写 `runtime/dpo/`，已 gitignore）
- 验收：抽样 100 对人工核对，reward 差方向正确率 ≥90%

**实测证据（2026-12-24 全量跑，`runtime/dpo/stats-20261224.json`）**：

| 指标 | 实测 | 判断 |
|---|---|---|
| 原始行数 | 482,343（坏 JSON 1 条） | 可用 |
| 可解析样本 | 439,752（丢弃 42,590 = state 含非数值/action 空） | 数据质量缺陷 |
| 分组（symbol + round(state,3)） | 264,131 组 | 状态极度离散 |
| 含 ≥2 种 action 的组 | 528 | 仅 0.2% 可成对 |
| `reward` 分布 | **98.1% 为 0**，正 1.6%、负 0.3%，范围 [-1, 1] | 稀疏离散奖励 |
| action 分布 | `WAIT` 78.4%，`long` 11.2%，`hold` 7.5%，`short` 0.86% | 极度偏斜 |
| 产出 pair（min_gap=0.05） | **279** | 数量够抽样，但见下 |
| reward 差中位数 | **1.3757**（几乎全是 +1 vs −1） | 两极化，非连续信号 |
| 方向相反 pair | `short>long` **140** / `long>short` **139** | **近似 50:50 对称 → 方向是噪声** |

**结论（负向决策）**：同一状态分布下「做多更优」与「做空更优」几乎等量，说明 reward 差方向不可由 state 决定；279 对直接用于 DPO 会注入矛盾偏好，**不进入训练**。构造器保留（可复算、可换数据源重跑），pair 与 100 对抽样文件仅作核对材料：

- `runtime/dpo/dpo-20261224.jsonl`（279 对）
- `runtime/dpo/review-sample-100-dpo.jsonl`（seed=42 抽样 100 对）

**解禁条件（三条同时满足才可重启 I-09）**：① 数据源补 `decided_at` 时间戳与同状态多动作的**同期**对照（排除时间混杂）；② 方向相反 pair 比例落在 40–60% 之外（即 state 有真实区分力）；③ 人工核对 100 对方向正确率 ≥90%。

- 风险（原）：RL 样本是数值型 state/action/reward，需构造自然语言描述，属再加工，不保证质量 → **已证实**

---

## 4. 契约变更（64 侧，v1.0.0 → v1.1.0）

| 变更 | 类型 | 兼容性 |
|---|---|---|
| label 级新增 `rationale_required` | 新增可选字段 | 向后兼容 |
| label 级新增 `metric: nominal\|ordinal` | 新增可选字段，默认 nominal | 向后兼容 |
| `quality_gate.min_alpha` 0.75 → 0.67 | **值变更** | 不兼容（判定结果会变），需 bump minor 并写 supersedes |
| `quality_gate` 新增 `report_kappa` | 新增可选字段 | 向后兼容 |

版本号：`1.0.0` → `1.1.0`，`supersedes: 1.0.0`。

---

## 5. 数据产物变更

| 产物 | v0.1 | v0.2 |
|---|---|---|
| `gold-*.jsonl` | task_id/text/context/labels/label_source | 增加 `rationale` |
| `sft-*.jsonl` | 无 | **已实现（N1）**：ChatML 格式 `{messages:[{role:user},{role:assistant}]}`，assistant 输出含理由的结构化 JSON，与 gold 同批产出 |
| `manifest-*.json` | `quality.alpha` | 增加 `quality.kappa`、`quality.alpha_metric` |

---

## 6. 前端变更

- 标注卡片：每个标签选项下方增加理由输入（`<textarea rows=2>`，≤120 字），未填时提交按钮禁用
- 仲裁台：并排显示 A/B 的 rationale，便于判断分歧根因
- 一致性页：importance 显示 `ordinal α`，其余显示 `nominal α`；新增 κ 参考值一行
- **不新增 Tab**（4 个 Tab 数不变）

---

## 7. 设计门禁（三图不可跳过）

本次命中强制清单：**改契约 + 新增 API 路由（suggestion 注入）+ 前端字段扩展 + 跨域调用（39 域筛选）**。

必须先出三图，路径：

- `docs/DESIGN-65-annotation-arch.md`（架构链路图，末尾「v0.2 增量」节）
- `docs/DESIGN-65-annotation-data.md`（数据消费图，末尾「v0.2 增量」节）
- `docs/DESIGN-65-annotation-frontend.html`（前端设计图，M2 理由输入 + suggestion 折叠态、M3 并排理由、M4 ordinal α/κ）

> 单一事实源：v0.2 不新建设计图文件，增量并入既有三图。

顺序：本 SPEC → 三图 → 评审 → PLAN → 落地。

---

## 8. 落地验收清单（对照用）

| 编号 | 项 | 验收命令 | 状态 |
|---|---|---|---|
| I-01 | rationale 字段全链路 | `pytest 65/tests -k rationale` | ✅ 已落地（契约 v1.1.0 + records.rationale_json + API 422 + 前端 textarea） |
| I-02 | ordinal α | `pytest 65/tests/test_agree.py -k ordinal` | ✅ 已落地（coincidence 矩阵 + 手算对照 0.7152） |
| I-03 | 阈值 0.67 + κ | `pytest 65/tests/test_gate.py -k "alpha or kappa"` | ✅ 已落地（min_alpha=0.67、manifest 带 kappa/alpha_metric、κ 非门禁） |
| I-04 | fiscal 维持四分类 + 长尾标记 | `pytest 65/tests/test_gate.py -k long_tail` | ✅ 已落地（gate.long_tail_values + manifest degraded 聚合） |
| I-05 | embargo 切分 | `pytest 65/tests/test_sampler.py 65/tests/test_taskgen.py -k embargo` | ✅ 已落地（48h 窗口，sampler/taskgen 双处同口径） |
| I-06 | suggestion 解耦 | `pytest 65/tests -k suggestion` | ✅ 已落地（tasks.suggestions_json + record.provenance，label_source 不变） |
| I-07 | near-dup | `pytest 65/tests/test_sampler.py -k "minhash or near_duplicate"` | ✅ 已落地（字符 2-gram + MinHash 64 置换 + 阈值 0.9 聚类，簇内保留最早；实测 3,492→3,486 事件/16.8s） |
| I-08 | 评测协议 | `test -f 65/docs/EVAL-65-模型评测协议.md && pytest 65/tests/test_eval_model.py` | ✅ 已落地（协议 v1.0 + `scripts/eval_model.py`，16 用例） |
| I-09 | DPO pair | `pytest 65/tests/test_dpo.py` | ⚠️ 构造器已落地（11 用例）；**数据不支持训练**（方向对称 140:139），待解禁三条件 |
| I-10 | 29 域 event_type 偏差审计 | `python3 65-*/scripts/audit_event_type_bias.py && pytest 65-*/tests/test_audit_bias.py` | ✅ 文档 + 可复算脚本 + 逐条人工核对（30 条疑似 → 真实 8 条 / 0.23%）+ 改进清单，hint 可信 |
| I-11 | 标注员操作手册 | `test -f 65-*/docs/GUIDE-65-标注员操作手册.md` | ✅ 已落地（对齐 v1.1.0，含三类 hint 不可靠样本处理） |
| 全量 | 无回归 | `pytest 65/tests 64/tests -q` | ✅ 439 passed（2026-12-24） |

---

## 9. 明确不做

- 不做 RLHF 全流程（I-09 只到 pair 构造）
- 不引入第三方 α / MinHash 依赖（标准库自实现，保持可复算）
- 不修改 P0 已确立的 gold 准入纪律（`llm_coldstart` 永久排除）
- 不调整标注单位（事件级）与 1,500 条 P0 总量
