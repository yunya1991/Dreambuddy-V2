# SPEC — 64 域 系统内模型训练体系（v0.1）

> **状态**：草案 v0.8，三图已评审；P0–P2 主体已落地（实现状态见 ENGINEERING_INDEX）
> **日期**：2026-12-23
> **变更记录**：v0.1 初稿 → v0.2 §13 异构性 + §14 分支隔离 + C11–C13 → v0.3 §15 外部经验借鉴 + C14–C17 → v0.4 §16 多智能体协作 + C18–C21 → v0.5 §17 召唤入口与研发闭环（三档权限/七角色/SKILL 串接）+ C22–C24 → v0.6 §18 通用设施归属 + C25–C26 → v0.7 §8/§15.6 落地实现指针（orchestrator/monitor/criteria.lock）+ C27–C28 → v0.8 S1 快照件 / S4 校准件 / §16.3+§17.6 协作产物契约落地
> **定位**：系统内**所有小模型训练的口径层**——契约 + 流水线共用件 + 台账 + 编排。不实现业务模型。
> **上游客口**：19 数据访问层 / 21 特征工程中心（数据与特征）、45 评测系统（判定与证据链）、61 工程护栏（代码门禁）
> **下游消费**：29 事件驱动、23 四层闭环进化、40 周期神经网络、11 易经（BCRM2.0 / BDSM）、14 经典马丁、34 前端意图

---

## 0. 结论摘要

1. 训练成果低的主因**不是缺训练框架，也不是算力**，而是四类口径分裂：切分协议、校准方式、指标定义、模型版本/产物格式。后果是**任何一次"改善"都不可横向比较，也无法判定是不是偶然**。
2. 23 域已经用一次完整实验证明该机制：最新候选 NO-GO，瓶颈是评测与生产四处口径断点（`23-四层闭环自进化交易架构/SPEC-20261204-模型训练评测生产口径对齐-v0.1.md`）。
3. 因此 64 域的价值顺序是：**先统一"必须产出什么、必须怎么切分"，再谈共用实现，最后才谈编排自动化**。
4. 已有底座不重建：数据走 19/21，判定走 45，代码门禁走 61，组件骨架照 59。64 只补三样现在没有的东西——**契约、台账、跨域可比的训练流水线**。
5. 首个可验证点不是"训出新模型"，而是 **P0 反向登记**：把 7 个域已有的训练产物按统一契约登记成可比基线，零改域内代码。

---

## 1. 背景与问题

### 1.1 现状盘点（实测）

| 域 | 训练对象 | 训练入口 | 防泄漏切分 | 概率校准 | 准入门禁 | 版本/产物 |
|---|---|---|---|---|---|---|
| 29 事件驱动 | LightGBM M1 | `scripts/train_m1.py`、`scripts/retrain_m1_monthly.py` | 4 窗口扩张 walk-forward | isotonic / Platt | 样本门槛 500 + gate | `models/model_manifest.json` |
| 23 四层进化 | NeuralSDE + 在线训练 | `core/online_trainer.py` | purged / embargo | 无统一校准 | `core/promotion_gate.py` | ckpt + 报告 |
| 40 周期 | 周期编码器 | `scripts/p6_e2_train_encoder.py` | 自带 `walk_forward_train` | 弱带标定 | `p5/p6_gate_status.json` | `.pt` + status json |
| 11 易经 | BCRM 阈值/规则 + LGBM | `scripts/memory_l4/bcrm/walk_forward.py` | 滚动窗口回测 | `lgbm_calibrator`、`regime_conditional_calibrator` | `backtest_gate.calibrate_threshold` | 参数 + 案例库 |
| 14 马丁 | BiLSTM / PatchTST | `train_phase_d_models.py` | `core/walk_forward_validator.py` | 无 | 正式训练管线 | `.pt` + meta |
| 34 前端意图 | L1 意图分类 | `training/l1_intent/` | 数据集快照 | `calibrate_per_intent` | `uplift_probe` | `snapshots/` |
| 48 涌现 | 因子/实验 | `experiments/`（8 组） | 各组自实现 | — | `registry/*_gate.py` | 实验目录 |

### 1.2 重复造轮子的实证（六类）

| 能力 | 重复实现处（至少） | 后果 |
|---|---|---|
| 时间切分 / walk-forward | 14（3 处）、40（2 处）、11、13、47、9、29 | 7 套协议互不等价，"稳健"结论不可比 |
| 概率校准 | 29、11（2 套）、34、9 | 同为 0.7 的置信度含义不同 |
| 指标（Brier/AUC/命中） | 11、34、59、9 | 同模型不同域算出不同分数 |
| 模型 manifest / 版本 | 29、40、23、34、14 | 5 种格式，无法统一检索与回滚 |
| 实验记录 | 29（20+ 个 `exp_*.py`）、23（写进 SPEC 正文）、48、根 `experiments/` | **失败结论不沉淀**，同一假设被反复重试 |
| 样本构造 | 29（10+ 份 jsonl 变体）、34、23 | 无数据血缘，无法复算 |

### 1.3 问题定义（本 SPEC 要解决的）

- **Q1 不可比**：同一域两次训练、跨域同类任务，指标口径不同 → 无法判断改善真伪。
- **Q2 不可复算**：只有权重文件，没有数据快照哈希、特征清单哈希、code commit → 无法还原。
- **Q3 不可抑制重复**：负向结论没有落库入口 → 每次都从零试。
- **Q4 不可治理**：训练产物与"能不能上线"没有强制链路 → 候选与 live 混用。

**不解决**（明确不做）：模型结构创新、特征挖掘、算力调度、实盘决策。

---

## 2. 目标与非目标

### 2.1 目标

1. **G1 统一契约**：任何域的训练产物必须能被 64 的三个契约描述，缺字段即视为未完成。
2. **G2 统一协议**：切分（purged walk-forward + embargo）、校准、指标由 64 提供唯一实现，域只能配置、不能另写。
3. **G3 统一台账**：模型注册表 + 实验台账（含**负向结果**）+ 运行记录，支持按域/任务/时间检索。
4. **G4 统一准入**：候选模型必须过 45 域门禁 + 基线对比，才允许进 shadow；live 必须人工批准。
5. **G5 可编排**：定时/样本触发/漂移触发三类重训，全链路可复算、可回滚。

### 2.2 非目标

| 编号 | 不做 | 理由 |
|---|---|---|
| N1 | 在 64 内实现业务模型 | 训练代码必须贴域（依赖域内特征与行情语义），64 只做契约与共用件 |
| N2 | 替代 45 评测系统 | 45 已有 EvalSpec/Run/Gate/Evidence，64 只做调用方 |
| N3 | 自建数据仓库 | 数据与特征分别属 19 / 21 |
| N4 | 自动晋升实盘 | 与 29 域"只训练不晋升"纪律一致 |
| N5 | 统一超参搜索/自动调参 | 属各域研究范畴，避免 64 变成第二个实验平台 |

---

## 3. 职责边界（RACI）

| 事项 | R（执行） | A（负责） | C（咨询） | I（知会） |
|---|---|---|---|---|
| 契约定义与版本 | 64 | 用户 | 29/23 | 全部训练域 |
| 数据与特征供给 | 19 / 21 | 19 / 21 | 64 | 消费域 |
| 模型训练实现 | 各域 | 各域 | 64 | — |
| 切分/校准/指标实现 | 64 | 64 | 45 | 各域 |
| 评测与门禁判定 | 45 | 45 | 64 | 各域 |
| 候选登记与台账 | 64 | 64 | — | 各域 |
| 晋升 live 决策 | 各域提案 | **用户** | 45 / 64 | — |
| 代码护栏校验 | 61 | 61 | 64 | — |

**越界点（禁止）**：

- 64 **禁止** import 任何域的 `scripts/` 或 `*_internal`（61 域 B-001），域能力只能通过 `adapters/` 的契约接口调用。
- 64 **禁止**写任何域的运行目录与模型目录，只写自己的 `runtime/` 与 `registry/`。
- 各域**禁止**绕过 45 直接改 live 模型；**禁止**在 64 契约外自造 manifest 格式。

---

## 4. 目录骨架

```
64-模型训练体系/
├── README.md
├── docs/                        # SPEC / 三图 / 评审 / 工程索引 / reports
├── contracts/                   # L0 契约（JSON Schema，版本化不可变）
│   ├── training_spec.v1.json
│   ├── model_manifest.v1.json
│   ├── run_record.v1.json
│   ├── training_proposal.v1.json # §16.3 提案（预注册）
│   ├── sandbox_run.v1.json      # §16.3 沙箱执行
│   ├── verdict.v1.json          # §16.3 裁判结论（n_trials 必登）
│   ├── critique.v1.json         # §16.3 审查意见
│   ├── research_program.v1.json # §17.6 研发程序（program_id 串联）
│   └── examples/*.example.json
├── pipeline/                    # L1 共用件（域无关）
│   ├── snapshot.py              # S1 数据快照 + 血缘哈希（C7 拒空，已落地）
│   ├── split.py                 # S2 purged walk-forward + embargo（已落地）
│   ├── calibrate.py             # S4 platt / isotonic / temperature（train_only，已落地）
│   ├── metrics.py               # S4 brier / auc / direction_hit / 分箱 / 成对胜率（已落地）
│   ├── adapter_base.py          # 域适配器接口契约（已落地；对应原 domain_adapter.py）
│   ├── registry.py              # 模型登记 + champion/challenger 别名（已落地）
│   ├── loop.py                  # S5 准入判定 + 台账 + 负向索引（已落地；对应原 admission.py）
│   ├── gate45.py                # 45 门禁调用（退出码即契约，已落地）
│   ├── orchestrator.py          # L3 编排：四类触发 + 同 spec 冷却（已落地）
│   ├── monitor.py               # 三层监控 + PSI（已落地）
│   └── collab.py                # §16.3/§17.6 协作产物语义校验 + proposal/program 台账（已落地）
├── adapters/                    # 每域一个薄适配器（调用域内训练入口）
│   └── domain29.py              # 29 事件驱动 M1（已落地；其余域按 P3 逐域补）
├── registry/                    # L2 台账
│   ├── model_registry.json      # 指针型索引（manifest 路径 + 状态）
│   ├── experiment_ledger.jsonl  # 每次实验一行（含 negative）
│   ├── negative_index.json      # 负向结果检索索引
│   └── criteria.lock.json       # 编排/监控阈值唯一版本源（C27）
├── scripts/                     # CLI 入口（应用域只经 CLI+JSON 交互）
│   ├── register_backfill.py     # 7 域只读登记 + 缺口报告
│   ├── verify_29_parity.py      # 29 域切分/指标对拍
│   ├── pull_cloud_23.py         # 云端 23 域产物只读拉取
│   ├── close_loop.py            # 闭环判定并落台账
│   ├── orchestrate.py           # 编排决策（该不该重训）
│   └── monitor_check.py         # 三层监控检查
├── runtime/                     # 运行期产物（不提交）
└── tests/
```

> 未落地项只剩「其余域 adapter」（34/40/11/14/23）：属 P3 逐域推广，需要逐域定位训练入口后再写薄胶水；29 域按用户口径不在 64 推广范围。S1 快照与 S4 校准已由 `pipeline/snapshot.py` / `pipeline/calibrate.py` 落地。

---

## 5. 契约定义（L0，唯一强制）

### 5.1 TrainingSpec — "这次训练要做什么、怎么验"

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec_id` / `version` | str | ✓ | 不可变；变更即新版本 |
| `domain` | str | ✓ | 域号，如 `29` |
| `task_type` | enum | ✓ | `classification` / `regression` / `ranking` / `rule_calibration` |
| `dataset.dataset_id` | str | ✓ | 数据集标识 |
| `dataset.snapshot_hash` | str | ✓ | 快照内容哈希（数据血缘） |
| `dataset.sample_count` | int | ✓ | 有标签样本数 |
| `dataset.time_range` | [ts, ts] | ✓ | 训练窗口（含时区） |
| `dataset.as_of_policy` | enum | ✓ | `strict`（禁止未来数据）/ `relaxed` |
| `features.feature_set_id` | str | ✓ | 特征集标识 |
| `features.feature_list_hash` | str | ✓ | 特征清单哈希 |
| `label.name` / `horizon` | str | ✓ | 例：`excess_return` / `24h`（**单位必填**） |
| `split.protocol` | enum | ✓ | 固定 `purged_walk_forward` |
| `split.n_windows` | int | ✓ | 窗口数 |
| `split.embargo_bars` | int | ✓ | 事件重叠隔离长度（K 线根数） |
| `split.stratify_by` | list | ○ | 例：`regime` / `asset_class` |
| `metrics.primary` | enum | ✓ | `brier` / `mae` / `auc` / `direction_hit` |
| `metrics.secondary` | list | ○ | 辅助指标 |
| `metrics.cost_model` | obj | ○ | 误平/漏拦/手续费的反事实成本 |
| `calibration.method` | enum | ✓ | `none` / `platt` / `isotonic` / `temperature` |
| `calibration.fit_on` | enum | ✓ | 固定 `train_only`（禁止全量拟合） |
| `admission.baseline_id` | str | ✓ | 对比基线（M0 或现行 live 模型） |
| `admission.min_improvement` | float | ✓ | 主指标最低改善，默认 `0.05`（≥5%） |
| `admission.max_cost_regression` | float | ✓ | 成本恶化上限，默认 `0.0` |
| `admission.shadow_days` | int | ✓ | shadow 观察期，默认 `30` |
| `compute.cpu_only` | bool | ✓ | 当前云端无 GPU，固定 `true` |
| `compute.max_runtime_min` | int | ○ | 单次训练时长上限 |

### 5.2 ModelManifest — "这个模型是什么、能不能用"

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `model_id` | str | ✓ | `<domain>-<task>-v<N>` |
| `spec_id` / `spec_hash` | str | ✓ | 训练依据 |
| `artifact_uri` / `artifact_sha256` | str | ✓ | 产物位置与内容哈希 |
| `artifact_format` | enum | ✓ | `lgbm_txt` / `torch_pt` / `json_params` |
| `data_snapshot_hash` / `feature_list_hash` / `code_commit` | str | ✓ | 三元复算锚点 |
| `metrics.valid` / `metrics.test` | obj | ✓ | valid 用于选型，test 只做一次性门禁 |
| `metrics.per_class` / `per_regime` | obj | ○ | 分解指标（防单一 regime 主导） |
| `calibration` | obj | ✓ | 方法 + 参数 + 拟合样本窗口 |
| `gate.verdict` / `gate.report_id` | str | ✓ | 45 域判定：`PASS` / `BLOCK` / `INCONCLUSIVE` |
| `promotion_state` | enum | ✓ | `candidate` / `shadow` / `live` / `retired` |
| `live_allowed` | bool | ✓ | 默认 `false`，由人审置位 |
| `fallback` | enum | ✓ | 加载失败时降级：`rule_baseline` / `none` |
| `known_gaps` | list | ○ | 已知局限（如样本不足、缺某 regime） |

### 5.3 RunRecord — "这次跑了什么、成没成"

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `run_id` | str | ✓ | 唯一 |
| `spec_hash` / `code_commit` | str | ✓ | 复算锚点 |
| `env` | obj | ✓ | python / lightgbm / torch 版本 + CPU 型号 |
| `started_at` / `ended_at` | ts | ✓ | 时区 `Asia/Shanghai` |
| `status` | enum | ✓ | `ok` / `failed` / `blocked` |
| `metrics` | obj | ○ | 与 spec 的 primary/secondary 一一对应 |
| `verdict` | enum | ○ | 来自 45 或 admission |
| `blocking_reason` | str | ○ | `status != ok` 时必填 |
| `artifacts` | list | ○ | 产物路径 + 哈希 |
| `evidence_ref` | str | ○ | 45 域 run/eval id |
| `prev_run_id` | str | ○ | 链式追踪 |

> **失败也必须写 RunRecord**（`status=failed` + `blocking_reason`），这是"反复造轮子"的直接解药。

---

## 6. 流水线（L1，五段）

```
S1 快照  →  S2 切分  →  S3 训练（域适配器）  →  S4 校准+指标  →  S5 准入+登记
```

| 段 | 输入 | 动作 | 输出 | 失败处理 |
|---|---|---|---|---|
| S1 | 19/21 + 域样本 | 生成快照 + 内容哈希 + 血缘 | `dataset_snapshot.json` | 样本缺失/为空 → **拒绝训练**，不造数据（沿用 29 域纪律） |
| S2 | 快照 + spec.split | purged walk-forward + embargo + 分层 | 窗口清单 | 样本不足 → `blocked`，保持基线模型 |
| S3 | 窗口 + 域 adapter | 调域内训练入口，域内代码不动 | artifact | 异常 → `failed` + 原因，不产出候选 |
| S4 | artifact + 验证集 | 共用校准（仅 train 拟合）+ 指标 | metrics | 校准失败 → 降级为 `none` 并标注 |
| S5 | metrics + 基线 | 基线对比 + 门槛判定 + 45 门禁 | candidate manifest | 不达标 → `BLOCK`（不晋升），写入台账 |

### 6.1 域适配器接口（契约级，不含实现）

| 方法 | 语义 | 约束 |
|---|---|---|
| `fit(snapshot, spec) -> artifact` | 训练，可复用域内现有入口 | 只读入参，不写域目录 |
| `predict(artifact, features) -> scores` | 推理 | 输出概率必须已校准 |
| `load(manifest) -> handle` | 懒加载 | 失败返回 `None`，走 `fallback` |
| `fallback() -> scores` | 规则基线 | 必须存在，保证 FAIL-OPEN |

> 适配器是**薄胶水**：定位域内入口、做参数映射、返回统一产物。禁止在适配器里写训练算法。

---

## 7. 台账（L2）

| 台账 | 形态 | 写入时机 | 用途 |
|---|---|---|---|
| `model_registry.json` | 指针索引 | S5 产出候选时 | 按域/任务/状态检索，回答"当前 live 是谁" |
| `experiment_ledger.jsonl` | 追加日志 | 每次 run 结束 | 回答"这个假设试过没有、结论是什么" |
| `negative_index.json` | 检索索引 | 结论为 `negative` 时 | **训练前必查**，直接阻断重复实验 |

`experiment_ledger` 单行字段：`exp_id` / `run_id` / `hypothesis` / `change_type`（`feature` / `split` / `criteria` / `impl`）/ `change_diff_ref` / `verdict` / `delta_metrics` / `conclusion`（`positive` / `negative` / `inconclusive`）/ `reusable_note`。

**硬规则**：`conclusion` 为空视为该实验未完成，不允许开下一个实验。

---

## 8. 编排（L3）

| 触发 | 判据 | 冷却 |
|---|---|---|
| 样本增量 | 新增有标签样本 ≥ N（29 域现用 100） | 同 spec 24h 内不重复 |
| 时间周期 | 距上次训练 ≥ 35 天（沿用 29） | 同上 |
| 漂移 | 预测分布 PSI 超阈值（沿用 61/35 域既有阈值口径） | 同上 |
| 人工 | CLI 显式触发 | 无 |

编排只负责"该不该跑"，不负责"跑什么"——跑什么由 `TrainingSpec` 决定。

**实现落点（v0.7）**：判定在 `pipeline/orchestrator.py`（纯函数 `should_run`），CLI 为 `scripts/orchestrate.py`（退出码 0=应跑 / 2=不跑 / 1=输入错），全部阈值取自 `registry/criteria.lock.json` 的 `orchestrator` 段。漂移触发额外要求 `drift_confirmed=true`（验证单已人工确认），否则只记录提示、不重训——与 §15.6 "触发即开验证单" 一致。

---

## 9. 准入与晋升

```
候选（candidate）
  ├─ admission：主指标改善 ≥ 5% 且成本不恶化
  ├─ 45 gate：PASS（BLOCK/INCONCLUSIVE 一律不晋升）
  └─ → shadow（≥30 天）
        └─ 用户批准 → live（live_allowed=true）
```

- 64 **不置位** `live_allowed`，只提供判定输入。
- 任何时刻每域只能有 1 个 live；回滚 = 切换 registry 指向上一版本（manifest 不可变）。
- shadow 期间指标恶化超阈值 → 自动转 `retired` 并告警。

---

## 10. P0 反向登记方案（首批，零改域内代码）

**目标**：把 7 个域已有产物登记成可比基线，暴露缺口，不做任何训练。

1. **只读扫描**：29 / 23 / 40 / 11 / 14 / 34 / 48 的模型与实验产物（`model_manifest.json`、`*_model_status.json`、`promotion_gate_report.json`、`.pt` meta、`snapshots/`、`experiments/`）。23 域候选与长历史产物在云端 → **允许只读拉取到本地副本，禁止写云端**，缺口报告须标来源与拉取时间。
2. **补写 manifest**：仅写进 64 的 `registry/`，**不修改域内任何文件**；缺字段用 `unknown` 显式标注，不猜测。
3. **缺口量化报告**：按域统计"有切分/有校准/有 manifest/有门禁"四维覆盖率。
4. **29 试点对拍**：用 64 的切分器与 29 的 4 窗口协议跑同一份样本，比较指标差异；差异不解释清楚之前，不推广到其他域。

**验收**：7 域 100% 有 registry 条目；缺口清单定量（不是"部分缺失"这类描述）；29 对拍差异有结论（一致 / 有差异且有根因）。

---

## 11. 推进阶段

| 阶段 | 内容 | 完成判据 |
|---|---|---|
| **P0** | 三契约定稿 + 7 域反向登记 + 29 对拍 | registry 覆盖 7 域；对拍有结论 |
| **P1** | `pipeline/` 共用件（切分/校准/指标）+ 29 等价替换 | 同数据同指标差异 ≤1e-6；共用件单测齐全 |
| **P1.5** | 评估门禁前移：接 45（HTTP）+ 成对比较判据 + held-out 封存 | 门禁可独立跑通；候选 vs `champion` 成对结果可复算 |
| **P2** | L3 编排 + 台账闭环 + 三层监控；把 29 专用的自动迭代闭环抽象为域无关 | 一次定时重训全链路可复算；负向结果可阻断重复实验 |
| **P3** | 逐域推广：29 → 34 → 40 → 11/14 → 23（23 先只做度量对齐） | 每域迁移前后"同数据同指标"对拍通过 |

> **当前实现状态（2026-12-23，v0.8）**：P0 ✅、P1 ✅（切分/指标/**校准件**/快照口径件 + 29 对拍）、P1.5 ✅（45 门禁通道 + 闭环判定）、P2 主体 ✅（L3 编排 + 三层监控 + 台账闭环 + §16.3/§17.6 协作产物契约；定时器部署未做）、P3 ⬜ 未启动。29 域已在域内训练，**不在 64 的 P3 推广范围**（用户 2026-12-23 明确）。逐文件状态见 [ENGINEERING_INDEX.md](./ENGINEERING_INDEX.md) 阶段状态表。

---

## 12. 风险与待决

| 风险 | 影响 | 缓解 |
|---|---|---|
| 抽象过度变成空壳 | 高 | P0 先做反向登记，拿不到可比性收益就停止扩张 |
| 各域不愿迁移 | 中 | 只对**新训练**强制契约，存量按 P3 逐域；不设 deadline |
| 口径再次分裂 | 高 | 契约字段不可由域自定义；切分/校准/指标唯一实现在 64 |
| 云端数据不在本地 | 中 | P0 仅登记本地可见产物，云端证据缺口单列，不臆造 |
| 泄漏与标签噪声 | 高 | 统一切分器 + `as_of_policy=strict` + 时间戳敏感性分析（29 已给 ±30min 做法） |
| 算力 | 低 | 全部 CPU、<2M 参数级模型，分钟~小时可完成 |

**待决（Plan 前必须收敛）**：无（2026-12-23 已全部收敛，见下）。

**已决（2026-12-23 用户确认）**：

1. **45 调用形态**：走 HTTP API（`EvalSpec` 提交 + 报告拉取）；超时或不可用 → RunRecord `status=blocked`，候选停在 `candidate`，不晋升。
2. **负向结果检索**：结构化字段匹配（`domain` + `change_type` + 主指标方向 + 样本区间 + 标签 horizon），不引入向量库；命中即提示"此假设已试过"并给出当时的切分/样本条件。
3. **前端 P0 范围**：只实装 M2 模型注册 + M3 实验台账；M1/M4/M5/M6 保留 Tab 与空态占位。
4. **23 域云端证据**：允许**只读**拉取云端候选/长历史产物到本地副本，**禁止写云端**；缺口报告单列来源与时间。
5. **示例数值标注**：前端设计稿中一切非实测数字统一标"编造占位"，不得伪装为产物。

---

## 13. 异构性适配矩阵（v0.2 修订依据）

> **结论先说**：当前契约只覆盖了"批量监督 + 单标量指标"这一族（29 / 14 / 34 / 40）。对 **11（非梯度标定 + 案例库）**、**23（在线增量 + 路径回放）**、**48（因子搜索）** 三族**表达不足**。v0.2 的处理方式是**扩枚举、加评估器引用、加适配器能力声明**，而不是把差异硬塞进现有字段，也不是让 64 去理解模型语义。

### 13.1 逐域异构性盘点

| 域 | 学习范式 | 标签语义 | 数据形态 | 核心评估 | 产物形态 | 现有契约可表达 |
|---|---|---|---|---|---|---|
| 29 事件驱动 | 批量监督（GBDT） | 事件后方向 + 强度 | 事件样本（稀疏、带 as_of） | Brier + 误平成本 | `lgbm_txt` + 校准器 json | ✅ |
| 34 前端意图 | 批量监督（分类/排序） | 意图类别 | 文本语料 | 准确率 + per-intent uplift | 分类器 + 数据快照 | ⚠️ 需 per-intent 分解与 uplift 评估器 |
| 40 周期 | 批量监督（torch 编码器） | 周期相位（弱标签带） | bar / 周期序列 | 相位一致 + 弱带标定 | `torch_pt` | ⚠️ `calibration=weak_band` 不在枚举 |
| 14 马丁 | 批量监督（BiLSTM/PatchTST） | bust / maxdd 风险事件 | 高频序列 | AUC / 命中 + 回撤约束 | `torch_pt` + meta | ✅ |
| 11 易经 BCRM/BDSM | **非梯度**：阈值标定 + 案例库入库 | 动作标签（该不该开/平）+ 反事实 | 交易日志 + 案例 | 混淆成本 + 回测 PnL | `json params` + 案例库 jsonl | ❌ 缺 `case_ingest` 与产物类型 |
| 23 四层进化 | **在线增量 + 路径积分** | 成本后效用（rollout） | 面板 / 长历史 + regime | **生产链回放**（Sharpe / 回撤） | ckpt + 在线状态 | ❌ 五段流水线是离线 batch；评估非单指标 |
| 48 涌现 | 因子/实验搜索 | 无统一标签 | 多源面板 | 增量价值 | 实验目录 | ➖ 仅登记，不训练 |

### 13.2 必须修订的 7 处（G1–G7）

| 编号 | 缺口 | 现状 | v0.2 修订 |
|---|---|---|---|
| G1 | 学习范式枚举不足 | `task_type` 只有 `classification` / `regression` / `ranking` / `rule_calibration` | 增 `path_rollout`、`case_ingest`、`threshold_tuning`、`factor_search` |
| G2 | 评估只能给单标量主指标 | `metrics.primary` 是枚举 | 改为 `evaluation.evaluator_id` 引用（分类器 / 生产链回放器 / 混淆成本器 / uplift 器）+ `metrics` 作为其结果，支持"指标向量 + 硬门槛" |
| G3 | 切分只认一种 | `split.protocol` 固定 `purged_walk_forward` | 增 `event_purged`（29）、`bar_purged`（14/40）、`corpus_time`（34）、`origin_rolling`（23 的 60 origins） |
| G4 | 校准枚举覆盖不全 | `none` / `platt` / `isotonic` / `temperature` | 增 `window_threshold`（11 阈值标定）、`weak_band`（40）、`platt_per_regime`（9） |
| G5 | 产物类型不足 | `lgbm_txt` / `torch_pt` / `json_params` | 增 `case_library_jsonl`（11）、`online_state`（23）、`npz_weights` |
| G6 | 适配器接口过窄 | `predict(artifact, features)` | 增能力声明 `requires_context: [history, regime, transition, availability]`，`predict(ctx)` 按声明取参；否则 23 会因缺 regime 而"评测有效、生产失效" |
| G7 | 在线/持续训练被误纳入 | 五段流水线暗示所有域都离线重训 | **划外**：在线增量更新归域内（23 `online_trainer`、35 SPL），64 只管"离线重训 + 准入"，不接管在线路径 |

### 13.3 契约设计原则（防同质化）

1. **最小共同面**：契约只描述"这次训练要做什么、产物是什么、能不能用"，不描述模型结构。
2. **枚举可扩展**：新增模型族只允许**加枚举值**，禁止各域自定义字段名——否则口径重新分裂。
3. **差异在 spec 与 adapter**：异质性由 `TrainingSpec` 的参数与 `adapters/*` 的能力声明承载，64 内核不理解"什么是周期相位""什么是反事实"。
4. **不追求统一训练函数**：强行统一 `fit()` 签名会让 23 的在线训练、11 的非梯度标定失真；宁可每域一个薄适配器。
5. **评估可插拔**：不同族的"好"标准不同（Brier / 回测 Sharpe / 混淆成本 / uplift），必须允许评估器插拔，不能只留一个标量。

### 13.4 明确划外（不进 64）

| 内容 | 归属 |
|---|---|
| 在线增量 / 持续学习（Replay Buffer、EWC） | 23 `online_trainer`、35 SPL |
| 超参搜索 / 自动调参 | 各域研究，64 不做调度 |
| 特征挖掘与特征工程 | 21 特征工程中心 |
| 模型结构创新（新网络） | 各域 |
| 实盘下单与风控阈值 | 22 执行 / 13 风控 |

## 14. 分支与落地隔离策略

> 本次改动面较大（新增域 + 跨域就读 + 后续定时任务），**不得在 main 上直接推进**。

| 项 | 做法 |
|---|---|
| 开发分支 | `feat/64-training-system`，从 `main` HEAD 切出（已创建） |
| 暂存纪律 | 只 `git add 64-模型训练体系/` 精确文件；工作区已有的无关改动（18/23/59/29）**不提交、不清理** |
| P0 红线 | 不改 19/21/45/61 任何文件；不写其他域目录；**不注册任何定时任务**；不推云端 |
| 合并门禁 | PR + 本评审记录 + 29 域对拍通过 → 才允许 merge `main` |
| 回滚方式 | 整域目录删除即可（对外零依赖），无 schema 迁移风险 |
| 云端 | merge `main` 且 P0 验收通过后才考虑；定时任务放 P2，先在本地 launchd 跑通 |
| 分支命名 | 后续按 `<type>/64-<topic>`：`feat/64-contracts`、`feat/64-registry-backfill`、`feat/64-pipeline-common` |

**为什么可以安全并行**：P0 只新增目录与只读脚本，不改任何现有文件，因此分支与 main 无冲突面；即便方案否决，删除 `64-模型训练体系/` 即回到原状。

---

## 15. 外部经验借鉴（v0.3 增量，规范性）

> 调研依据：[RESEARCH-64-外部经验借鉴-v0.1.md](RESEARCH-64-外部经验借鉴-v0.1.md)（SR 11-7 / 2026 修订指引 / MLOps 注册表 / Anthropic 训练与 model card / OpenAI eval-driven development）。本节条目**具有约束力**，与 §5–§11 冲突时以本节为准。

### 15.1 模型纳入边界（借自"纯确定性规则不算模型"）

| 类型 | 是否纳入 64 台账 | 例 |
|---|---|---|
| 含统计/经济估计的方法（含概率校准、阈值标定、案例相似度打分、GBDT/神经网络） | **纳入** | 29 M1、11 阈值标定与案例库打分、40 编码器、23 SDE、14 BiLSTM |
| 纯确定性规则（if-else 阈值、固定公式、无拟合参数） | **不纳入** | 11 域纯规则分支、13 风控硬阈值 |

### 15.2 manifest 增补字段（借自 SR 11-7 模型清单 + model card）

| 字段 | 说明 |
|---|---|
| `tier` | `1` / `2` / `3`。按资金暴露与影响面定：Tier 1 独立验证 + shadow + 双人审批；Tier 2 自动门禁 + 单人审批；Tier 3 仅自动门禁 |
| `intended_use` / `out_of_scope` | 预期用途与明确不适用场景（防跨品种/跨周期误用） |
| `limitations` | 已知局限（与 `known_gaps` 合并，`limitations` 面向使用者表述） |
| `owner` / `materiality` | 归属域与重要性（low/medium/high） |
| `last_validated_at` / `next_review_due` | 上次验证与下次复核到期（Tier 1 ≤ 90 天，Tier 2 ≤ 180 天，Tier 3 按重训触发） |
| `holdout_set_id` | 一次性门禁集标识，用后封存（见 C15） |

> 以上字段齐备后，manifest 必须能直接渲染成一张 model card（用途 / 不适用 / 指标 / 局限 / 验证时间），不得另写第二份文档。

### 15.3 registry 改用别名（借自 MLflow 2.9+ 弃用 stage）

- 运行期解析统一走**别名**：`champion`（当前 live）、`challenger`（当前候选）。
- `promotion_state` 保留，但**只作审计留痕**，不作为运行期判断依据。
- 回滚 = 把 `champion` 别名指回上一版本；不改产物、不重训。

### 15.4 判据双轨（借自 Anthropic 成对比较）

原判据只有绝对改善（主指标 ≥5%）。增补**成对胜率**：候选与 `champion` 在**同一批样本**上逐样本比较，胜率需 > 50% 且置信下界 > 50%；两者结论冲突时**以成对胜率为准**（绝对指标受 regime 漂移影响更大）。

### 15.5 held-out 一次性（借自 held-out prompt 集）

- `test` / `holdout` 集只允许在 S5 门禁使用一次，用后写入 `holdout_set_id` 并标记 `sealed=true`。
- 同一 `holdout_set_id` 被第二次使用 → 视为**评测污染**，该候选直接 `BLOCK`。

### 15.6 监控三层 + 触发即开验证单（借自 MLOps 三层监控 + SR 11-7）

| 层 | 指标 | 触发后动作 |
|---|---|---|
| system | 加载耗时、推理延迟、异常率 | 降级到 `fallback` 并告警 |
| data | 特征缺失率、schema 变更、输入分布 PSI | 开验证单（不直接重训） |
| model | 主指标滚动值、校准曲线偏移、分群（regime）退化 | 开验证单 → 人工确认后再重训 |

阈值必须**版本化**（与 `criteria.lock` 同源），禁止运行时动态调。

**实现落点（v0.7）**：`pipeline/monitor.py`（`evaluate` + `population_stability_index`），CLI 为 `scripts/monitor_check.py`（退出码 0=全绿 / 2=有工单 / 1=输入错）；阈值取自 `registry/criteria.lock.json` 的 `monitor` 段。system 工单动作为 `fallback`，data/model 工单为 `open_ticket`（model 层强制 `requires_human_confirmation=true`）。

### 15.7 晋升产物（借自 release manifest + 回滚演练）

每次 `live` 晋升必须同时产出：① release manifest（模型 + spec + 数据快照 + gate 报告 + 审批人 + 时间）；② 一次**回滚演练记录**（演练切换 `champion` 别名并验证推理侧生效）。

### 15.8 明确不借鉴

| 做法 | 理由 |
|---|---|
| LLM-as-judge 作为唯一裁判 | 已有 45 确定性门禁 + 锁定判据；模型裁判只能辅助诊断 |
| 在线持续训练直接上线 | 与 C12 冲突 |
| 公开榜刷分 | 私有域模型，易过拟合评测 |
| 引入 MLflow/W&B 等平台 | 轻量模型 + 已有 JSON 台账足够，引入平台反而增加运维面 |

---

## 16. 多智能体训练协作（v0.4 增量，规范性）

> 背景：59 域 `qwen-train-loop` 已把"研究员提案 → worktree 沙箱验算 → 锁定判据裁决 → 台账回灌"跑通，但**只服务 29 域**。用户要求把它上收到 64，并承担多 agent 协作，使多域探索训练更有组织。

### 16.1 定位判断（关键）

**64 承担"协作协议 + 调度策略 + 台账"，不承担"agent 运行时"。**

| 层 | 归属 | 内容 |
|---|---|---|
| agent 运行时 | 59（千问网页通道、qwen-train-loop 进程）、46/53（DSH 插件与外部运行时治理）、宿主 | 会话、工具调用、进程生命周期、并发控制 |
| **训练协作协议** | **64（本节）** | 角色契约、提案/裁决产物契约、反串谋规则、预算与停止条件、跨域调度、台账 |
| 判定 | 45 | 门禁与证据链；64 不得自评 |
| 知识召回 | 35 认知系统 | 历史负向结论、经验检索 |

**为什么不能让 64 自己实现 agent 运行时**：① 会与 59/46/53 形成第二套运行时，重复造轮子；② 64 一旦既提案又裁决，就违反 C14 的独立性；③ 运行时不是训练口径问题，没有放进 64 的必要性。

### 16.2 角色契约（五个角色，强制分离）

| 角色 | 可以由谁担任 | 职责 | 硬禁止 |
|---|---|---|---|
| **Proposer** 研究员 | 千问网页端 / 任一 LLM / 人 | 读诊断摘要，提假设，给结构化补丁或实验配置 | 禁止读 `test`/`holdout` 明细；禁止自评 |
| **Executor** 执行器 | 64 编排调起的沙箱进程 | 在隔离 worktree 内应用变更、跑训练与指标 | 禁止写主工作区；禁止联网（除白名单） |
| **Judge** 裁判 | 45 门禁 + 锁定判据（`criteria.lock`） | 只用锁定判据出 verdict | 禁止读 proposer 的意见；禁止被 64 改写判据 |
| **Critic** 审查者 | 另一路 LLM 或人（可选） | 专挑假设的漏洞与混淆因素，产出 `critique` | 不得直接改判据；不得替代 Judge |
| **Registrar** 台账 | 64 | 落 `proposal_ledger` / `experiment_ledger` / `negative_index` | 禁止只记成功、禁止丢弃被拒提案 |

> Proposer 与 Judge **必须不同源**（C19）。同一宿主上两个角色可以换模型/换提示词实现，但**判据与 test 数据**在物理上对 Proposer 不可见。

### 16.3 产物契约（与 §5 三契约并列，P2 落地）

| 产物 | 关键字段 | 写入者 |
|---|---|---|
| `training_proposal.v1` | `proposal_id` / `domain` / `hypothesis` / `change_type` / `expected_direction` / `falsify_condition` / `budget`（迭代次数、CPU 分钟） / `pre_registered`(bool) | Proposer |
| `sandbox_run.v1` | `run_id` / `patch_hash` / `worktree_ref` / `exit_code` / `duration_min` / `artifacts` | Executor |
| `verdict.v1` | `criteria_version` / `n_trials` / `metrics` / `paired_win_rate` / `conclusion`（positive/negative/inconclusive） / `reason` | Judge |
| `critique.v1` | `target_proposal` / `concerns[]` / `severity` | Critic |
| `proposal_ledger.jsonl` | 上述四者的串联记录，**含被拒原因** | Registrar |

**预注册（pre-registration）**：提案必须在跑之前写下 `falsify_condition`（什么结果算否证）与 `expected_direction`，跑完不得改。这是治"事后讲故事"的唯一办法，也是外部 eval-driven development 的共同做法。

**实现落点（v0.8）**：四份 Schema 见 `contracts/{training_proposal,sandbox_run,verdict,critique}.v1.json`；语义校验与只增台账见 `pipeline/collab.py`（`validate_proposal` / `prereg_guard` / `validate_verdict` / `validate_critique` / `append_proposal_ledger`）。预注册字段变更由 `prereg_guard` 直接拒绝（ValueError），不做告警放行。

### 16.4 反串谋与统计纪律

1. **判据锁定**：`criteria.lock` 由人维护，变体不得修改；若变体改判据 → 直接拒，转人工。
2. **N_trials 必登**：一轮里试了 K 个变体，verdict 必须记 `n_trials=K`，并做多重比较校正（至少 Bonferroni，或改用 BH）。**多 agent 并行探索必然抬高选择偏差**，不登 N_trials 的"改善"一律判无效。
3. **holdout 隔离**：Proposer 只见 `valid` 指标；`test`/`holdout` 只由 Judge 在 S5 用一次（C15）。
4. **预算上限**：每域每日 `max_iters`、`max_cpu_min` 硬上限；超限即停，禁止"再试一次"。
5. **冷启动期不自动跑**：新域或新 spec 的前 N 轮必须人工确认提案，避免低质提案污染台账。

### 16.5 跨域探索调度（解决"反复造轮子"的第二层）

| 机制 | 做法 |
|---|---|
| 假设-域矩阵 | 每个 hypothesis 记 `hypothesis_key`；在 A 域失败后，B 域同 key 实验启动前强制提示"已在 A 域失败 + 条件差异" |
| 迁移实验 | 明确区分 `transfer_test`（同假设跨域验证）与 `local_test`（域内新假设），两者结论分别统计，禁止混算 |
| 优先级 | 排序分 = 预期信息增益 × 域 Tier 权重 ÷ 预估成本；Tier 1 域优先且预算上限更高 |
| 互斥锁 | 同一 `domain + spec` 同时只允许 1 个 Executor；不同域可并行，但要限总 CPU |

### 16.6 与既有组件的关系

| 组件 | 关系 |
|---|---|
| 59 `qwen-train-loop` | 作为 **Executor + Proposer 通道**复用，不重写；64 只把它产出的 `LEDGER.jsonl` 映射进 `proposal_ledger` |
| 45 评测 | Judge 的实现方；64 传 `verdict` 所需输入，不自己打分 |
| 35 认知系统 | Proposer 的历史召回源；负向结论双写（64 `negative_index` + 35 记忆） |
| 46/53 DSH | agent 运行时与插件白名单的治理方；64 不参与 |
| 32 辩论 Bot | 可作 Critic 的一种实现，接入需单独评审 |

---

## 17. 召唤入口与算法研发闭环（v0.5 增量，规范性）

### 17.1 对象澄清

模型训练是**常驻动作**（周度重训、漂移触发），不是人喊一下就开的事。人真正要召唤的是**一次算法研发程序（ResearchProgram）**：

```
调研 → 假设/架构方案 → 数据与特征 → 预训练/训练 → 评估与回测 → 代码落地 → 验收
```

训练只是其中第 4 段；前面还有架构设计、数据采集、特征处理，后面还有验证、回测、落地、验收。**64 的人机入口召唤的是整条研发程序，不是"开训"。**

### 17.2 一句话语法

```
64 <域> <档位> <目标> [预算]
```

| 槽位 | 取值 | 缺省行为 |
|---|---|---|
| 域 | `29` / `34` / `多域` / `全部` | 缺失 → **追问**，不猜 |
| 档位 | `诊断`(L0) / `实验`(L1) / `落地`(L2) | 缺失 → 默认 **L0**（最保守） |
| 目标 | 一句自然语言，必须能落成**可判定指标**（如"方向命中提升且误平成本不升"） | 不可判定 → **拒绝启动并追问** |
| 预算 | 迭代数 / CPU 分钟 / 时长 | 缺失 → 按域 Tier 取默认上限 |

示例：
- `64 29 诊断 方向命中为什么上不去` → 只读调研 + 归因，不改码
- `64 29 实验 试宏观 surprise 入模 预算20轮` → 沙箱候选 + 成对裁决
- `64 29 落地 valid 最优变体进候选并开 PR` → 分支改码 + 测试 + 验收 + PR
- `64 多域 调研 事件驱动与周期编码器的特征复用可能` → 跨域调研，产 transfer 假设清单

### 17.3 三档权限（风险递增，权限硬隔离）

| 档位 | 允许动作 | 产物 | 人工确认点 |
|---|---|---|---|
| **L0 诊断** | 只读代码/数据/指标；跑只读诊断脚本 | `research_brief` + 诊断报告 | 无（可自动跑） |
| **L1 实验** | 在 worktree 沙箱训练候选、跑评估回测 | `candidate` + `verdict` | 冷启动前 N 轮每轮提案需人工确认 |
| **L2 落地** | 在**分支**改码、跑测试、验收、开 PR | PR + 验收包 | **合并必须人工** |

**禁止**：L0/L1 改主工作区；任何档位自动合并 `main`；任何档位跳过 61 护栏。

### 17.4 研发闭环七角色（§16 五角色按研发链路展开）

| 阶段 | 角色 | 产出 | 复用能力 |
|---|---|---|---|
| R1 调研 | **Scout** | `research_brief`：现状 / 外部做法 / 可选方向 / 主要风险 | WebSearch、33-REA、35 记忆、开工 SKILL 调研阶段 |
| R2 方案 | **Architect** | `training_proposal`：架构 / 数据 / 特征 / 预训练 / 验证计划 + `falsify_condition` | SPEC 三图门禁（命中即出三图） |
| R3 数据 | **Data Steward** | `dataset_snapshot` + 特征集版本 | 18/19/21 只读 |
| R4 训练 | **Trainer** | artifact | 域 adapter（§6.1） |
| R5 评估 | **Evaluator** | `verdict`：主指标 + 成对胜率 + `n_trials` + 回测 | 45 门禁、23 回测器 |
| R6 落地 | **Engineer** | 分支改动 + 测试 + 验收包 | TDD / 验收 / 收尾 SKILL、61 护栏 |
| R7 评审与台账 | **Critic + Registrar** | `critique` + `proposal_ledger` | 反串谋（C19） |

> 一句话召唤产出的是 **ResearchProgram（阶段计划 + 角色分派 + exit criteria）**，**不是直接执行**。每个阶段有明确 exit criteria；L2 阶段额外人工确认。

### 17.5 与既有 SKILL 的关系（不重写，只串接）

| 阶段 | 复用 SKILL | 64 补什么 |
|---|---|---|
| 调研 | `dream-research-workflow` / `dream-arch-research-orchestrator` | 强制落 `research_brief` 进台账 |
| 方案 | `dream-spec-three-diagrams` | 强制 `falsify_condition` 预注册 |
| 开发 | `dream-tdd-dev-workflow` / `tee-red-green-progress` | 强制绑定 `program_id` |
| 验收 | `dream-acceptance-verify` | 强制产出证据包路径 |
| 收尾 | `dream-completion-evolution-workflow` | 强制回写 `negative_index` |

**64 只补两件它们没有的**：① 跨 SKILL 的 `program_id` 串联；② 台账强制（散落对话不入账）。

### 17.6 产物契约

`research_program.v1`：`program_id` / `domain_scope` / `level`(L0/L1/L2) / `objective`（可判定指标）/ `budget` / `role_cast` / `stage_plan` / `exit_criteria` / `status` / `linked_runs[]` / `created_by`（人或 agent）。

落 `registry/program_ledger.jsonl`；**一次召唤 = 一个 `program_id`**，其下所有 proposal / run / verdict / PR 全部挂靠。

**实现落点（v0.8）**：Schema 见 `contracts/research_program.v1.json`；`pipeline/collab.py#validate_program` 强制目标可判定（`objective` 必须含 metric / target / direction，缺一即拒启动），`append_program_ledger` 只增不删。

### 17.7 停止与失败

| 情形 | 行为 |
|---|---|
| 目标不可判定 | 拒绝启动并追问，禁止模糊目标开跑 |
| 连续 K 轮无正收益 | 自动降档或停止，结论写 `negative` |
| 预算耗尽 | 停在当前阶段，产 program 阶段报告 |
| 任一阶段异常 | FAIL-OPEN，不阻塞其他域并行 |
| 多域并行 | 按 §16.5 调度与互斥锁，同一 `domain+spec` 只允许 1 个 Executor |

---

## 18. 通用设施归属与反向依赖（v0.6 增量，规范性）

### 18.1 域性质划分（用户 2026-12-23 确认）

| 域类 | 域 | 性质 | 允许承载 |
|---|---|---|---|
| 通用域 | **64** | 训练口径 / 契约 / 台账 / 编排 | 切分器、指标、契约 Schema、registry、调度、协作协议 |
| 通用域 | **59** | 组件与运行时 | 训练通道、agent 运行时、组件托管、CLI 入口 |
| 应用域 | 29 / 23 / 40 / 11 / 14 / 34 / 48 / 39 | 具体业务与模型 | 域内数据、域内模型、域内 adapter、域内回测 |

**判据**：某能力若被 ≥2 个域需要，或与具体业务语义无关，即为通用设施 → 归 64/59。应用域里重复出现的同类实现属于**待收敛债务**，不是正常分工。

### 18.2 依赖方向（单向，禁止反向）

```
应用域（29/23/40/11/14/34/48） ──依赖──► 通用域（64/59） ──依赖──► 18/19/21/35/45
```

- 应用域**可以**依赖通用域；
- 通用域**禁止** import 应用域，**禁止**读应用域产物作为运行前提；
- 唯一例外：**测试与对拍脚本**可以只读引用应用域产物作为证据输入，且路径必须参数化（C26）。

### 18.3 当前现实约束与两阶段处置

`64-模型训练体系` 目录名含中文，不是合法 Python 包名；仓库级共享包骨架（`packages/dreambuddy/shared`，见 `1-ARCHITECTURE/DESIGN-20261126-PACKAGE-SKELETON.md`）尚未落地。因此：

| 阶段 | 交互方式 | 说明 |
|---|---|---|
| P0（当前） | **CLI + JSON 产物契约** | 应用域通过命令行与 JSON 台账与 64 交互，不做 Python import；64 内 `pipeline/` 自包含，零外部依赖 |
| P1+ | 共享包 | 若 `packages/dreambuddy/shared` 骨架落地，把 `split/metrics/contracts` 迁入 `shared/training/`，64 目录保留规范 + 薄封装；届时应用域改为 `import` 共享包 |

**因此 29 域现有的 `_brier` / `_balanced_accuracy` / `event_level_split` 是重复实现的债务**，终态是 29 反向依赖通用实现（P1 任务 T4b），而不是 64 永久用 AST 抽取去对齐它。

---

## 19. 硬约束清单

| 编号 | 约束 |
|---|---|
| C1 | 64 **禁止**实现任何业务模型，训练代码必须留在各域 |
| C2 | 64 **禁止**绕过 45 域评测门禁；晋升**必须** PASS + 人工批准 |
| C3 | 负向实验结论**必须**入库；`conclusion` 为空不允许开下一实验 |
| C4 | 切分**必须** `purged_walk_forward`，`embargo` 不得为 0 |
| C5 | 校准**必须**只在 train 段拟合，禁止全量拟合 |
| C6 | 选型只看 `metrics.valid`；`test` 仅一次性门禁 |
| C7 | 样本不足**必须**拒绝训练并保持基线，**禁止**造数据 |
| C8 | 新代码**禁止** `sys.path.insert`（61-B003）、**禁止**跨域 import 其他域 `scripts/` / `*_internal`（61-B001） |
| C9 | manifest 不可变；回滚只切指针，不改产物 |
| C10 | 推理期不依赖 LLM；LLM 只允许做冷启动弱标注与离线解释 |
| C11 | 契约只允许**新增枚举值**；禁止各域自定义字段名（否则口径重新分裂） |
| C12 | 64 **禁止**接管在线/增量训练，只做离线重训与准入；在线路径归域内 |
| C13 | P0 阶段**禁止**在 `main` 直接开发，**禁止**改 19/21/45/61 任何文件，**禁止**注册定时任务 |
| C14 | 64 的 adapter **禁止**参与调参与选型（只做胶水），否则丧失第二防线独立性 |
| C15 | `test` / `holdout` 集**一次性**使用，用后封存；重复使用即判评测污染 |
| C16 | 纯确定性规则**不计入**模型台账；含统计/经济估计的方法才纳入 |
| C17 | Tier 1 模型**必须**独立验证 + shadow + 双人审批；Tier 3 不得以"重要"为由跳过门禁，Tier 1 不得以"着急"为由降级 |
| C18 | 64 **只定义**协作协议与调度，**禁止**实现 agent 运行时（会话/工具调用/进程管理归 59/46/53/宿主） |
| C19 | Proposer 与 Judge **必须不同源**；Proposer **禁止**读 `test`/`holdout` 明细；Judge 只认锁定判据 |
| C20 | 每轮迭代**必须**有预算上限与停止条件；**禁止**无限自循环；产物只能是 `candidate` |
| C21 | 多 agent 并行探索**必须**登 `n_trials` 并做多重比较校正；未登 N_trials 的改善一律判无效 |
| C22 | 召唤**必须**先落 `ResearchProgram`（含可判定目标与 exit criteria）；目标不可判定**禁止**启动 |
| C23 | L0/L1 **禁止**改主工作区；任何档位**禁止**自动合并 `main`；L2 也**必须**人工批准合并 |
| C24 | 一次召唤**必须**产一个 `program_id`，其下 run/proposal/verdict/PR 全部挂靠；散落对话不入账视为未发生 |
| C25 | 通用能力（切分/指标/契约/台账/调度/adapter 契约）**必须**在 64 实现；应用域**禁止**各自复制同类实现 |
| C26 | 64 **禁止** import 应用域、**禁止**以应用域产物为运行前提；对应用域的引用**只允许**存在于测试与对拍脚本，且路径**必须**参数化 |
| C27 | 编排与监控阈值**必须**来自 `registry/criteria.lock.json` 并带 `version`；**禁止**运行时动态调、**禁止**硬编码散落在脚本里 |
| C28 | 漂移/模型退化的监控工单**禁止**直接触发重训；**必须**先开验证单并经人工确认（`drift_confirmed=true`）才允许编排放行 |
