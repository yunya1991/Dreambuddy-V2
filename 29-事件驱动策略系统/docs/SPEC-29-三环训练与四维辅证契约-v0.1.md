# SPEC — 29 三环训练与四维辅证契约（v0.1）

> **状态**：**草案（待评审）**，2026-12-23。本版只出契约，**不动代码**
> **日期**：2026-12-23
> **范围**：29-事件驱动策略系统（训练产物契约 / 四维辅证入口 / 与 64 域的口径对接）
> **关系**：承接 [SPEC-29-M1-预测目标与特征重构-v0.1](./SPEC-29-M1-预测目标与特征重构-v0.1.md) §3.3（幅度标签已落地、仅进候选）；复用 [64-模型训练体系](../../64-模型训练体系/README.md) 口径层；四维只读通道约定见 §4
> **判据**：复用 [criteria.lock.json](../../59-通用组件管理/components/qwen-train-loop/runtime/criteria.lock.json)（lock-v3），本 SPEC **不新增自评门槛**；§6 中 R2/R3 门槛一律标「提案·待人工确认后才可写入判据锁」
> **三图**：[架构链路图](./DESIGN-29-three-ring-aux-arch.md) · [数据消费图](./DESIGN-29-three-ring-aux-data.md) · [前端设计图](./DESIGN-29-three-ring-aux-frontend.html)
> **前置结论来源**：认知库 `VM-1798026247274-4bc55756`（四维调用路径）、`VM-1797994206066-d7616b5e`（64 定位）、`VM-1796058888364-da749df4`（微观特征已证否）

---

## 0. 结论先行

1. **三环不是三套框架，是一条链上的三次独立训练**：
   **R1 幅度**（已落地）→ **R2 金融语义方向**（待建）→ **R3 四维辅证**（本 SPEC 新建）。
   三者共享同一份样本与同一套切分/校准/指标口径，各自产出**独立的 model_manifest**。
2. **复用优先，且复用已有证据**：训练执行、产物落盘留在 29；口径、切分、校准、指标、45 门禁、台账、编排**全部调 64 的 CLI + JSON**（29 不 import 64、64 不训练模型），因此本轮**新增 0 套切分器、0 套校准器、0 套指标定义**。
3. **四维辅证的职责边界只有一句**：只调「幅度预测的采信与置信」，**永不产生方向**。方向由 R2 语义 + 矩阵给出。这条是硬边界，违反即评审否决。
4. **四维里的两维现在没有历史数据**（实测，非推测）：
   * 宏观：40 的 `macro_constraint.json` 本机**不存在**（只有 `config/macro_constraint_params.json`），48 regime 目录为空 → 训练期 0 覆盖；
   * 微观：现有训练样本里 `mv_funding_z` 非中性率 **0.000**、`mv_oi_change` **0.000**、`mv_long_short` 恒为 0.5 → 进训等于喂常数列。
   故 P0 **只训「技术 + 广度」两维**，宏观/微观以 `available=false` 状态接入契约并登记数据缺口，**禁止用中性值冒充实测特征**（用 mask 列，不用 0 填充）。
5. **环间串接必须用 OOF 预测**：R3 的训练特征取 R1 的**折外（out-of-fold）**概率，禁止 in-sample 串接；否则 R3 学到的是 R1 的过拟合痕迹，不是辅证信息。
6. **本 SPEC 不改任何生产行为**：三环产物默认 `shadow_allowed=false`、`live_allowed=false`，只进 `runtime/candidates`；晋升须 45 PASS（退出码为准）+ 人工批准。

---

## 1. 现状与实测（先调查，后发言）

### 1.1 R1 幅度环：已落地、已过判据、仅限「波动/仓位」用途

| 项 | 事实 | 证据 |
|---|---|---|
| 标签 | `y = 1 if |forward_return_24h| > p70(训练集)`，阈值只在 train 切分内估计 | `docs/SPEC-29-M1-预测目标与特征重构-v0.1.md` §3.3 |
| 落点 | `event_driven/m1_model.py`（`label_mode="mag"`、`manifest.label_derivation`）、`scripts/train_m1.py --label-mode mag` | 同上「采纳记录」 |
| 4 窗结果 | BSS **19.52% / 32.94% / 13.82% / 18.24%**（3/4 窗 ≥15%）；概率五分位 \|ret\| 中位数 Spearman **1.0 / 1.0 / 0.9 / 1.0** | 同上执行表 |
| 硬护栏 | `label_mode ∉ {raw, excess}` → `gate.shadow_allowed=false`、`note=label_semantics_not_direction` | 同上 |
| 现存 manifest | `models/model_manifest.json` 仍为旧一轮产物（无 `label_derivation`），需重训才会带上新字段 | 本机 `models/model_manifest.json` 实读 |

**含义**：R1 的输出是「这次事件后续 24h 会不会出现大波动」的概率，**不是**涨跌方向，也**不是**「该出手」。R3 要辅证的对象就是这个概率。

### 1.2 R2 语义方向环：有标注、有原型、指标未过

| 项 | 事实 |
|---|---|
| 标注集 | `ml_data/annotations/crypto_role_sample.jsonl` + `crypto_role_labels.jsonl`（320 条四元组，单标） |
| 解析器 role 一致率 | 0.5469 |
| 解析器方向一致率 | 0.7156 |
| S2 门控 | 命中 0.5385、t=0.43（不显著） |
| S3 门控 | 命中 0.4815、−3.17 bps（反向） |
| 标注噪声 | 抽查 2/12 错标 |

**含义**：方向信息**存在**（0.7156 > 0.5），但**不可直接当信号**。R2 必须作为「独立训练环」推进：扩样本 + 双标仲裁 + 只做轻量映射（不训 LLM），过门禁后才允许进入 29 的方向通道。

### 1.3 四维辅证的数据现实（实测覆盖，5007 行 / 365d 结构化样本）

样本：`ml_data/event_samples_365d_ev_micro_structured_v2.jsonl`；8 个桶（crypto_l1l2 1260 / industrial_metal 861 / us_index 851 / fx 843 / energy 515 / precious_metal 299 / us_stock 299 / crypto_l3l4 79）；全样本 `p70(|24h ret|)=1.3608%`。

| 维 | 特征 | 非中性率 | 均值 / 标准差 | 判定 |
|---|---|---|---|---|
| 技术 | `mv_rsi14` | 1.000 | 0.504 / 0.148 | 可用 |
| 技术 | `mv_atr_compress` | 1.000 | 0.986 / 0.166 | 可用 |
| 技术 | `mv_volume_ratio` | 0.514 | 1.036 / 0.469 | 半可用（量能序列仅 4 个标的） |
| 技术 | `mv_ma200_dist` | 0.587 | −0.020 / 0.141 | 半可用 |
| 技术 | `mv_trend_regime` | 0.507 | −0.275 / 0.657 | 半可用（±1/0 三值） |
| 广度 | `ev_x_breadth` | **0.972** | 0.536 / 0.206 | **可用**（29 自算桶级 X07 投影） |
| 广度 | `ev_x_ret60` / `ev_x_dir_score` / `ev_x_matrix_corr` | 0.932 / 0.932 / 0.999 | — | 可用（派生） |
| 宏观 | — | **样本中无该列** | — | **训练期不可用** |
| 微观 | `mv_funding_z` | **0.000** | 0 / 0 | **进训即常数列** |
| 微观 | `mv_oi_change` | **0.000** | 0 / 0 | 同上 |
| 微观 | `mv_long_short` | 1.000（但恒 0.5） | 0.5 / 0 | 同上 |

跨域产物存在性（本机实查）：

| 通道 | 路径 | 状态 |
|---|---|---|
| 40 宏观约束 | `40-周期神经网络系统/macro_constraint.json` | **不存在**（仅 `config/macro_constraint_params.json`） |
| 48 regime | `48-涌现架构/runtime/regime/` | 目录为空 |
| 40 资产轮动 | `40-周期神经网络系统/asset_rotation.json` | 不存在（`regime_context.py` 已按缺失降级） |
| 19 DAL `mm_funding_rate` | `dreambuddy_core.db` | 28,778 行（长历史，可用） |
| 19 DAL `mm_open_interest` | 同上 | 2,200 行 / 22 symbol / 2026-08-27→12-04 |
| 19 DAL `long_short_ratio` | 同上 | 覆盖 52.6% |

### 1.4 四查记录（优化前必做，只做一次）

| 查项 | 结论 |
|---|---|
| ① 定义是否准确 | 「四维辅证」≠「四维因子」。定位是**对幅度预测的条件校准/裁决**，不是方向来源；本 SPEC 全文按此定义收口 |
| ② 语义是否符合常识 | 技术维回答「现在是不是异常状态」、广度维回答「是不是全市场同向」、宏观维回答「环境是否允许大波动」、微观维回答「仓位是否拥挤」——四者都只影响「波动大小」，天然不该产方向 |
| ③ 数学算法是否正确 | 三环串接用 OOF 概率 + 遮蔽缺失（mask），不用 0 填充；R1 阈值只在 train 内估计（既有口径）；R3 采信门限 τ 只在 valid 选、test 一次性裁决（沿用元标记实验预注册规则） |
| ④ 代码落地是否符合设计 | 现有 `micro_features`/`cross_asset_aggregates`/`dal_features`/`macro_dal_context` 都是**严格 as_of** 纯函数式构建器，可直接作为四维 provider；无一处需要新造路径（`technical_confirm.py` 例外：它读 11 域 klines，只研究口径，不进 P0） |

### 1.5 硬约束复核（B-001 / B-003）

- 禁止跨域 import 别的域 `scripts/` 或 `*_internal`；禁止新增 `sys.path.insert`。
- 只允许两条只读通道：**19 DAL 表（带 `available_at`）** + **跨域产物 JSON 文件**。
- 既有先例（可沿用，不需新建）：`regime_context.py` 读 40 的 `asset_rotation.json`、`event_asset_matrix.py` 经 importlib 载 40 根目录 `asset_classes.py`、`shadow_replay` 读 11 域 klines CSV。**新代码只允许「读 JSON / 读 DAL」，不再新增代码级载入。**

---

## 2. 三环定义（契约主表）

| 环 | 训练目标（标签） | 学习范式 | 产物 | 允许用途 | 禁止用途 |
|---|---|---|---|---|---|
| **R1 幅度** | `mag = 1 if \|fwd_ret_24h\| > p70(train)` | `classification` | `models/model_manifest.json` + booster + 校准器 + vocab | 波动分层、仓位上限、预警阈值 | 方向、开仓、净收益判断 |
| **R2 语义方向** | `sem_dir ∈ {-1,0,+1}`（新闻四元组 → 方向）+ `sem_conf ∈ [0,1]` | `classification`（三分类/带弃权） | `models/semantic/model_manifest.json` | 给 29 方向通道提供**候选方向**（与矩阵同向才放行，冲突只收缩） | 单独决定方向、绕过矩阵、改幅度 |
| **R3 四维辅证** | **双头**：`head_mag = 1{\|fwd_ret_24h\| > p70(train)}`（条件于 `p_mag_oof`）+ `head_dir = 1{sign(sem_dir_oof)·fwd_ret_24h > 0}`（条件于 `sem_dir_oof`，`sem_dir=0` 的行不参与） | `classification`（双头）+ `threshold_tuning`（τ 选取） | `models/aux/model_manifest.json` | 对 **R1 幅度**与 **R2 方向**同时做采信/否决，输出综合决策的 `verdict` 与 `confidence_mult` | 反转 R2 方向、自己造方向、改矩阵、改 `matrix_score`、开仓/平仓 |

### 2.1 R2 ↔ R3 是依赖关系（用户口径，2026-12-23 修正）

**R2 与 R3 互为依赖：R2 的验证准确度由 R3 的辅助验证来完善补充，最终输出综合决策。** 落地拆三层，避免变成「循环训练」：

| 层 | 依赖方向 | 口径 |
|---|---|---|
| 训练层（P0） | **R2 → R3（单向）** | R3 用 R2 的 **OOF** 方向（`sem_dir_oof/sem_conf_oof`）作特征；R3 结果**不回写** R2 训练集，杜绝自举泄漏 |
| 评估层（P0） | **R3 校验 R2** | R2 准确度按 R3 verdict 分段报告：`p0` = R2 全样本方向准确率，`p1` = R3 `confirm` 子集上的方向准确率。**验收看 `p1 − p0 ≥ 3pp` 且覆盖率 ≥40%**——这就是「R3 完善 R2 准确度」的可量化定义 |
| 决策层（P0） | **R3 门控 R2（闭环）** | `direction = sem_dir if verdict==confirm else 0`；`veto` 只让方向归零（弃权），**永不反转**；与矩阵冲突只收缩不反向 |

**P1 可选交替轮（严格限次）**：仅当 `p1 − p0 ≥ 3pp` 且 4 窗中 ≥3 窗成立，才允许用 `confirm` 子集**重训一次 R2**（第 2 轮），之后必须独立窗验证且不得再迭代（**≤2 轮**）。禁止无限自举，否则等同用测试集训练。

**方向头挂起（2026-12-23 用户裁决）**：方向头挂起，待 R2 落地再评——`run_ablation` 默认 `dir_source="none"`，不加任何方向代理列、不算 `p0/p1`，`degraded` 记 `dir_head_suspended`；上表评估层口径在 R2 落地前不产生结论。

### 2.2 三个「不是」

- **R3 不是「把 R1 重训一遍」**：`head_mag` 与 R1 同标签，但输入强制含 `p_mag_oof`，且 A0 基线必须与 R1 特征同构；未含 `p_mag_oof` 的实验直接作废。
- **R3 不是方向来源**：只有 `confirm / veto / abstain` 三态，没有 up/down；方向只能来自矩阵或 R2。
- **R2 不是 R3 的标签源**：`head_dir` 的标签是「真值方向是否被 `sem_dir` 猜对」，不是「R3 觉得对不对」。

### 2.3 串接口径（反泄漏硬约束）

```text
R1 OOF: 用与 R1 相同的切分（event_purged, 70/15/15, embargo 5d）跑 purged K-fold，
        对每折 holdout 产 p_mag_oof；每行概率都由「没见过该行」的模型给出。
R2 OOF: 同协议产 sem_dir_oof / sem_conf_oof（R2 未建时整列缺失 → 走弃权通路）。
R3 特征: [p_mag_oof, sem_dir_oof, sem_conf_oof, tech_support, breadth_support,
         macro_tighten_mult(mask), micro_support(mask), bucket, event_type]
R3 标签: head_mag = 1{|fwd_ret_24h| > p70(train)}（逐窗阈值，禁止重估）
        head_dir = 1{sign(sem_dir_oof)·fwd_ret_24h > 0}（仅 sem_dir_oof≠0 的行）
决策:    direction = sem_dir if verdict==confirm else 0
        confidence = p_mag × confidence_mult × tighten_mult
```

> **实测告警（2026-12-23，sanity 对齐后）**：把 `p_mag_oof` 作为特征加进 A0 后，相对同批 test 行上的 R1REF 是 **W1 −7.65pp / W2 −0.21pp / W3 +4.72pp / W4 −1.46pp**（均值 −1.15pp）。即当前样本量（1262 事件）下，「条件于 R1 概率」在本契约里**尚未被证实有益**，3/4 窗为负。
> 处置：契约**暂不改**（保留 `p_mag_oof` 以满足「R3 不是重训 R1」的可归因要求），但 §6.3 准入门槛新增一条硬判据——`A0 − R1REF` 均值必须 ≥0，否则 R3 只能作诊断、不得申请准入。
> **⚠️ 已由 1400d 重跑取代（2026-12-23，见 §7.1）**：上述 −1.15pp 是 **365d_v2 小样本 + isotonic** 口径的结论。在正确基准（1400d + platt）上，`A0 − R1REF` = **+0.3736 / −0.0728 / +1.5256 / −0.3163pp**、均值 **+0.3775pp**（2/4 窗为正）——`p_mag_oof` **不再有害**，属「中性偏微正」。§6.3 那条「均值必须 ≥0」硬判据按 1400d 值判**满足**（+0.3775pp），但幅度不足以称「有益」。

---

## 3. 契约：产物、入口、降级

### 3.1 新增产物键 `ring_output.v1`

三环统一产物，落 `runtime/runs/r{1,2,3}_<run_id>.json`，只增不改：

```json
{
  "schema": "ring_output.v1",
  "ring": "R1|R2|R3",
  "run_id": "20261223T101500Z-r3-a1",
  "domain": "29",
  "label": {"name": "mag|sem_dir|hit", "horizon": "24h",
            "threshold_by_window": [0.015865, 0.015856, 0.015865, 0.015138],
            "threshold_source": "train_split_p70_per_window", "positive_rate": 0.28},
  "split": {"protocol": "event_purged", "n_windows": 4, "embargo_bars": 5,
            "embargo_unit": "days", "train_events": 0, "valid_events": 0, "test_events": 0},
  "calibration": {"method": "isotonic", "fit_on": "train_only"},
  "metrics": {"primary": "bss", "value": 0.0, "by_window": [], "secondary": {}},
  "features": {"names": [], "mask_rate": {"macro_support": 1.0, "micro_support": 1.0}},
  "artifact_uri": "models/aux/model_manifest.json",
  "gate": {"shadow_allowed": false, "live_allowed": false, "note": "aux_only_not_direction"},
  "requires_context": ["mag_prob_oof", "sem_dir", "dal_micro", "macro_constraint"],
  "created_at": "2026-12-23T10:15:00Z",
  "degraded": []
}
```

字段与 64 的 `training_spec.v1` / `model_manifest.v1` / `run_record.v1` 一一对得上（`label_derivation` ↔ `label`、`split` 原样、`calibration` 原样、`metrics.primary` 原样）。**不新造第二套字段名**。

### 3.2 四维统一入口（29 内纯函数）

新增 `event_driven/aux_context.py`（P0 唯一新增模块）：

```python
# 每维 provider 协议（可插拔，缺失维度不实现也能跑）
class AuxProvider(Protocol):
    name: str                      # "tech" | "breadth" | "macro" | "micro"
    def support(self, bucket: str, as_of: datetime,
                context: Mapping[str, Any]) -> Mapping[str, Any]:
        """返回 {available, support, degraded, source, as_of, detail}"""

def aux_context(bucket: str, as_of: datetime, *,
                bars_by_bucket=None, dal=None, macro=None,
                providers: Sequence[AuxProvider] = DEFAULT_PROVIDERS
                ) -> dict[str, Any]:
    """四维辅证统一入口：返回 {bucket, as_of, dims:{...}, available_n, degraded[]}"""
```

**语义约定（必须写死，避免下游误用）**：

| 字段 | 值域 | 语义 |
|---|---|---|
| `support` | [0,1] | 该维对「本次事件将出现**大幅**波动」的支持度；0.5 = 中性/不可判断 |
| `available` | bool | 该维是否真的算出来了（缺数据 → false） |
| `degraded` | str | 降级原因（`no_series` / `insufficient_n` / `stale` / `not_implemented`） |
| `as_of` | ISO8601 | 该维实际取到的最后观测时点（必须 ≤ 传入 as_of） |
| `detail` | dict | 审计明细（样本量 n、窗口、原值），供前端展开 |
| `tighten_mult` | (0,1] | **仅宏观维产出**：单向收紧乘数，`p_final = p_aux × tighten_mult`，永不抬高置信（见 §3.3 语义修正） |

**阈值口径（评审 P0 修正）**：R1 是 4 窗 walk-forward，每窗 train p70 不同（实测 1.5865% / 1.5856% / 1.5865% / 1.5138%）。因此 `ring_output.label` 记 `threshold_by_window` 数组 + `threshold_source=train_split_p70_per_window`；R3 **逐窗复用对应窗的阈值**，禁止用全局单值（否则标签与 R1 概率口径错配）。

**FAIL-OPEN 口径**：任何一维不可用 → `available=false, support=0.5`，**不计入** `available_n`，且下游训练时写 `mask=1`（缺失），**禁止**把 0.5 当真实取值喂模型。

### 3.3 四维 provider 映射（复用既有实现，不新建）

**先验声明（评审 P0 修正）**：下表 support 公式是**v0 先验映射**，**不是**已验证结论。P0 阶段必须先做两项检验，任一不过即改为「分位数 rank 映射」：

1. **单维单调性**：该维 support 与 `|forward_return_24h|` 的五分位 Spearman ≥0.8（4 窗中 ≥3 窗）；
2. **单维增量**：A0 基线 + 该维，BSS 提升 ≥1pp（4 窗中 ≥3 窗）。

| 维 | provider | 复用模块 | v0 先验映射（待检验） |
|---|---|---|---|
| 技术 | `tech` | `event_driven/micro_features.py` | **分位 rank 映射**（2026-12-23 由先验线性公式改为分位 rank，依据：A1 1/4 窗为正、均值 +0.47pp，先验线性加权无增量）：日频 `raw = 0.5·clip(\|ma200_dist\|/0.1,0,1) + 0.5·clip(\|atr_compress−1\|/0.3,0,1)`（`mv_volume_ratio` 可用时并入 `clip(\|volume_ratio−1\|/0.5,0,1)` 项并按权重归一，权重 0.5/0.5/0.1）；`support = #{过去 120 个交易日 raw ≤ 当日 raw} / n`，窗口严格 `ts ≤ as_of`，n < 20 → `available=false, degraded="insufficient_n"`；子项缺失按权重归一（至少 1 项，全缺 → `no_series`——纯收盘价桶无 ATR，靠 `ma200_dist` 单项参与） |
| 广度 | `breadth` | `event_driven/cross_asset_aggregates.py` | `support = \|ev_x_breadth − 0.5\|·2`（极端同向 = 高支持）；`ev_x_matrix_corr` 只作 detail |
| 宏观 | `macro` | `event_driven/macro_dal_context.py`（40 产物可用时优先） | **不用 support 表达**（见下「宏观语义修正」）：输出 `tighten_mult ∈ (0,1]`，40 `state ∈ {risk_on,neutral,defensive,risk_off}` → `1.0/0.9/0.8/0.6`；40 缺失时退回 19 DAL `fedwatch.prob_change_7d` / `DFII10`，\|变化\| 越大 → mult 越低；两者都缺 → `available=false` |
| 微观 | `micro` | `event_driven/dal_features.py` | `support = 0.5 + 0.25·clamp(funding_z/2) + 0.25·clamp(oi_change_7d/0.2)`；仅 `crypto_l1l2`；其他桶 `available=false` |

**宏观语义修正（评审 P0，四查②未查透）**：初稿把 `risk_off → support 0.2` 写成「环境不支持大幅波动」，这与常识相反——`risk_off` 恰恰常伴随**高波动**。40 的硬语义是「**只收紧不放松、不产生方向票**」，因此宏观维**不得**映射成双向 support，只能输出**单向收紧乘数** `tighten_mult ∈ (0,1]`，作用于最终置信（`p_final = p_aux × tighten_mult`），永不抬高置信。这样既不违反 40 语义，也不会把「高波动环境」误读成「低支持」。

**为什么先验而不是让模型自己学**：P0 四维要先作为**可解释的辅证**跑通（并能逐维消融），先验映射便于归因；R3 模型只在 support/`tighten_mult` 之上学「采信」，不重复解一层黑箱。

### 3.4 降级表（硬约束，评审逐行核对）

| 场景 | 行为 |
|---|---|
| 19 DAL 不可用 / 查询异常 | 该维 `available=false`，不阻塞其他维；`degraded=["dal_unavailable"]` |
| 40/48 产物缺失 | 宏观维走 19 DAL 兜底；兜底也缺 → `available=false, degraded=["no_macro_product"]` |
| 桶无对应序列（如 fx 无量能） | 该维 `available=false`，不臆造 |
| `as_of` 之后有数据 | **丢弃**（严格 `bisect_right` 截断），`detail.n_truncated` 计数 |
| 样本/标签为空 | 直接抛错，不产 ring_output（沿用 64 C7 口径） |
| 45 门禁不可达 | `verdict=ERROR`，只登记 `runtime/candidates`，不并入 registry |

### 3.5 门禁与晋升（复用 64，不新建）

```text
训练完成 → 写 ring_output.v1 + model_manifest.json
        → 64 scripts/close_loop.py --bundle runtime/runs/r3_xxx.json   # 查重/判定/台账/登记
        → 64 pipeline/gate45.py 语义：python -m api.cli gate --eval-id <id>（cwd=45-评测系统）
          判定权威 = 退出码（0 PASS / 2 BLOCK / 3 INCONCLUSIVE / 4 ERROR），禁止解析日志
        → PASS → runtime/candidates + review_queue.jsonl → 人工批准 → 才可改 gate 字段
```

29 侧硬护栏（本 SPEC 新增一条，与 R1 既有护栏同构）：

```text
ring ∈ {R1,R2,R3} 且 label.name ∈ {mag, sem_dir, hit}
  → gate.shadow_allowed = false（R2 额外：方向通道默认关闭 EVENT_SEM_DIR_PROMOTE=0）
```

### 3.6 训练/生产一致性（64 `requires_context` 的直接用途）

必须显式声明并校验：

| 环 | `requires_context` | 为什么 |
|---|---|---|
| R1 | `["event_features"]` | 现有 |
| R2 | `["news_text", "semantic_parser"]` | 防「评测喂解析器、生产没喂」 |
| R3 | `["mag_prob_oof", "sem_dir", "dal_micro", "macro_constraint"]` | 防「训练时微观全中性、生产时有值」的分布偏移（现状正是如此，§1.3） |

**双侧同开关（评审 P0 修正）**：微观维在现有样本里全是中性值，而生产链路 `DalFeatureBuilder` 能取到实时值 → 训练/生产不同分布。处置不是「生产开着、训练 mask」，而是**训练与生产同时关闭该维**：

```text
AUX_DIM_MICRO_ENABLED=0（默认）
  → provider 直接返回 available=false，训练与生产一致；
  → 仅当 Q3 决定重建 --with-dal 样本并验证覆盖 ≥60% 后，才允许两侧同时置 1。
```

宏观维同规则：`AUX_DIM_MACRO_ENABLED=0`（默认），直到 40 落历史序列或 fedwatch 历史够长。

### 3.7 生产侧输出契约（前端 M3 消费，评审 P0 补齐）

训练产物 `ring_output.v1` 记的是「一次训练」，生产侧每次事件推理另需一个**轻量输出块**（随 `runtime/event_signal_state.json` 的扩展字段或独立 `runtime/aux_state.json` 落盘，二者择一在 Plan 定）：

```json
{
  "schema": "aux_state.v1",
  "as_of": "2026-12-23T10:15:00Z",
  "bucket": "crypto_l1l2",
  "p_mag": 0.31,
  "p_dir_correct": 0.57,
  "sem_dir": 1,
  "dims": {"tech": {"available": true, "support": 0.62},
           "breadth": {"available": true, "support": 0.71},
           "macro": {"available": false, "tighten_mult": 1.0},
           "micro": {"available": false, "support": 0.5}},
  "available_n": 2,
  "aux_verdict": "confirm",
  "confidence_mult": 1.10,
  "p_final": 0.34,
  "direction": 1,
  "direction_source": "semantic",
  "note": "aux_only_not_direction"
}
```

| 字段 | 值域 | 硬约束 |
|---|---|---|
| `aux_verdict` | `confirm` / `veto` / `abstain` | **只能**门控 R2 的方向与置信；不得翻译成新的买卖方向 |
| `p_dir_correct` | [0,1] | `head_dir` 输出：R2 这次方向被判对的概率；`sem_dir=0` 时置 0.5 且标记 abstain |
| `direction` | {-1,0,+1} | `= sem_dir if confirm else 0`；`direction_source ∈ {semantic, matrix, none}`，**R3 不得写 direction 的来源为 aux** |
| `confidence_mult` | [0.5, 1.2] | 上限 1.2，禁止放大；`veto` → ≤0.8 |
| `p_final` | [0,1] | `= clip(p_mag × confidence_mult × tighten_mult, 0, 1)` |
| `note` | str | 固定 `aux_only_not_direction`，供下游与前端做二次校验 |

---

## 4. 四维数据契约与责任划分

| 维 | 数据源 | 通道 | as_of 语义 | 本机覆盖 | 责任方（写历史表） |
|---|---|---|---|---|---|
| 技术 | 29 桶级 klines（19 DAL `close_1d` / 11 CSV 研究口径） | 29 自算 | t0 前最后一根日线 | `mv_rsi14`/`mv_atr_compress` 100% | 29（已有） |
| 广度 | 全桶日线 | 29 自算 `cross_asset_aggregates` | t0 前同截断 | `ev_x_breadth` 97.2% | 29（已有） |
| 宏观 | 40 `macro_constraint.json`；兜底 19 DAL `fedwatch`/`DFII10`/`T10YIE` | 文件 / DAL | 产物自带 `as_of`；DAL ≤ t0 | 产物缺失；fedwatch 1025 行/2 个月 | **40（缺口：无历史序列）** |
| 微观 | 19 DAL `mm_*` | DAL | ≤ t0 且新鲜度窗口 3d | funding 28,778 行；OI 2 个月 | 18/19（缺口：OI/多空比历史短） |

**责任口径**：29 **不写**任何跨域表；缺口只登记、不代偿。若 R3 需要宏观/微观历史，必须由 40/18/19 侧落历史表（届时 29 只改 provider，不改契约）。

---

## 5. 与 64 域的关系（复用清单 + 调度）

| 64 组件 | 29 用法 | 写者 |
|---|---|---|
| `contracts/training_spec.v1.json` | 29 出三份 `config/training_specs/29-r{1,2,3}.json`（`task_type`：`classification`/`classification`/`classification`+`threshold_tuning`） | 29 写，64 只读 |
| `pipeline/split.py` | **口径复用**（`event_purged` + `embargo 5d`），实现仍用 29 `event_level_split`（同协议），由 `64/scripts/verify_29_parity.py` 定期对拍 | 不改 |
| `pipeline/calibrate.py` | `method=isotonic`、只 train 拟合；29 用自身 `IsotonicCalibrator`，口径对拍 | 不改 |
| `pipeline/metrics.py` | 主指标 `bss`、次指标 `q_spearman/auc` | 不改 |
| `scripts/close_loop.py --bundle` | 每次三环跑完登记 + 查重 + 负向入账 | 64 写自己 registry |
| `pipeline/gate45.py` | 45 门禁，退出码为准 | 64 调 45 |
| `scripts/orchestrate.py --state` | **调度判定**：该不该重训（0 跑 / 2 不跑 / 1 输入错） | 64 判，29 执行 |
| `scripts/monitor_check.py --metrics` | 三层监控：R1/R3 指标漂移 → 工单 | 64 判 |
| `scripts/register_backfill.py` | 29 产物自动登记（pattern 已含 `29-*/models*/**/model_manifest.json`） | 64 只读扫 |

**调度口径（回答「64 能不能做调度」）**：能，但只做**判定**不做**执行**——64 `orchestrate.py` 输出「跑/不跑」，29 侧 `scripts/run_three_ring.py`（P0 新增）负责按 R1→R3（R2 可并行）顺序执行并落 `ring_output.v1`。64 不 import 29、不写 29 目录，符合其 §18 边界。

---

## 6. 验收口径与准入门槛

### 6.1 R1（已过，仅登记，不重跑门禁解释）

| 指标 | 现状 | 门槛 | 结论 |
|---|---|---|---|
| BSS | 19.52 / 32.94 / 13.82 / 18.24 % | ≥15% 且 ≥3/4 窗 | 3/4 → 过 |
| 五分位 Spearman | 1.0 / 1.0 / 0.9 / 1.0 | ≥0.8 且 4/4 | 过 |

> **✅ 复现结论（2026-12-23，订正此前误判）**：上述公布值**已逐位复现**，R1 代码口径**没有变**。
> 复现口径：**当前 HEAD 代码 + `ml_data/experiments/event_samples_1400d_ev_micro.jsonl`（22087 行 / 3506 事件，2023-01-29→2026-11-26）+ `calibrator=platt`**，4 窗 55/70/85/100%、事件级 cutoff、embargo 5d、标签 `|forward_return_24h| > p70(train)` → BSS **`19.5237 / 32.9449 / 13.8180 / 18.2401%`**，与公布值吻合到 4 位小数（p03 原始记录 `19.5238 / 32.9446 / 13.8181 / 18.2399%`，差异仅浮点末位）。
> 此前「不可复现」的误判原因：拿 **365d_v2 小样本（5007 行 / 1262 事件）+ `isotonic`** 去比 **1400d + `platt`**，属「**不同样本 + 不同校准器**」的错配比较，与代码口径无关。原「p03 补丁依赖 `forward_abs_return_24h` 列」的归因同样**已证伪**：三份样本该列均为 0 行，p03 从未用到它。
> **R1 基准口径（此后唯一基准）**：样本 = `ml_data/experiments/event_samples_1400d_ev_micro.jsonl`（22087 行 / 3506 事件），校准器 = **`platt`**。365d_v2 上的结果（`6.5467 / 9.9302 / −10.2531 / 11.4357%`，见下「小样本参考」）**只能作小样本敏感性参考，禁止当基准**，也不得与 1400d 数值混比。登记文件 `config/r1_baseline.json`（`samples`/`calibrator` 即上述基准，旧值保留在其 `superseded` 字段）。
> 调查证据（只读）：[DIFF-29-R1基线快照-vs-HEAD-v0.1.md](./DIFF-29-R1基线快照-vs-HEAD-v0.1.md)

**小样本参考：365d_v2 + isotonic 登记（2026-12-23，`status=small_sample_reference_only`，不是基准）** — 登记文件 `config/r1_baseline.json` 的 `superseded` 字段 / `config/r1_baseline_aligned.json`（`status=aligned_on_small_sample_only`），原始输出 `runtime/runs/r1_baseline_20261223T125907Z.json`（schema `r1_baseline_run.v1`）。

小样本口径：`m1_model.train_m1(label_mode="mag", return_predictions=True)`（`model_dir=None`，只读），4 窗前缀 55/70/85/100%、isotonic、embargo 5d，样本 `ml_data/event_samples_365d_ev_micro_structured_v2.jsonl`（5007 行 / 1262 事件）；`BSS = 1 − brier_cal / brier_base`（test 段），`q_spearman` = 概率五分位对 `|fwd_ret_24h|` 中位数的 Spearman，阈值 = train 段 p70（`label_derivation.threshold`）。原始命令/输出留档见 `config/r1_baseline.json` 的 `superseded` 组与 `runtime/runs/r1_baseline_harness_20261223T125907Z.py`。

| 窗 | 阈值（train p70） | **bss** | **q_spearman** | positive_rate | auc | n_test | BSS≥15% | Spearman≥0.8 |
|---|---|---|---|---|---|---|---|---|
| W1 | 1.5510% | **6.5467%** | 0.6 | 23.08% | 0.7443 | 403 | 否 | 否 |
| W2 | 1.4854% | **9.9302%** | 0.2 | 30.52% | 0.6335 | 688 | 否 | 否 |
| W3 | 1.4971% | **−10.2531%** | 0.9 | 15.69% | 0.7082 | 561 | 否 | 是 |
| W4 | 1.5116% | **11.4357%** | 0.8 | 23.84% | 0.7403 | 411 | 否 | 是 |
| 合计 | — | 均值 4.4149% / 最低 −10.2531% | 均值 0.625 | — | — | 2063 | **0/4** | **2/4** |

在该小样本 + isotonic 口径下：**BSS「≥15% 且 ≥3/4 窗」不满足（0/4）**；**Spearman「≥0.8 且 4/4 窗」不满足（2/4）**。这是**口径差异导致的结论**（小样本 + isotonic），**不构成对 R1 的定性**——R1 基准按 1400d + platt 复现为 3/4、4/4 双过（见 ✅ 复现结论）。
同小样本 platt 交叉核对（`calibrator_kind="platt"`）：BSS `13.118/2.2635/−4.2493/9.7797%`、Spearman `0.8/0.0/0.8/0.9`，结论同向（0/4、2/4）——说明小样本上两个校准器都不达门槛，把 365d_v2 当基准会低估 R1。
**本表不是基准**：A0 的 sanity 基准改读 1400d + platt 的复现组；本表与公布值 `19.52/32.94/13.82/18.24%`、`1.0/1.0/0.9/1.0` 一律只作历史/敏感性记录，禁止参与门禁比较。

**同批 test 行对齐结果（2026-12-23，`R1REF`）**

适配原因：`run_ablation` 的 A0 每窗整行剔除 `dropped_no_pmag`（W1–W4 = 156/221/254/250 行），原 sanity 拿 A0 的 BSS 直接比本小样本表 ⇒ 基准不可比（W1 差 −7.65pp）。处置：新增参照组 **`R1REF`**——特征**只用** `m1_model.FEATURE_NAMES`（不含 `p_mag_oof`、不含任何 support、不含方向列），训练/校准/τ 与 A0–A4 完全同协议，**train/valid/test 行集合与 A0 同一份 mask**（同一批行、同一顺序），即「同一批 test 行上的 R1」。sanity 改**双轨**：主判据 `R1REF.bss` vs 本小样本表 ±5pp（**注意：该轮 sanity 只证明「365d_v2 + isotonic 那组数值可复现」；R1 基准以 1400d + platt 为准，见 §6.1 ✅ 复现结论**）；辅判据 `A0.bss − R1REF.bss`（加 `p_mag_oof` 带来的变化）**只报告、不设门槛**。

命令：`python3 -m event_driven.three_ring --ablation R1REF,A0,A1,A2,A3,A4 --windows 4 --dir-source none --samples ml_data/event_samples_365d_ev_micro_structured_v2.jsonl --supports ml_data/aux_supports_365d_ev_micro_structured_v2_rank.jsonl`；产物 `runtime/runs/r3_ablation_20261223T132906Z-r3-ablation-6g-4w-none.json`（13.11s）。对齐后的基线另落 `config/r1_baseline_aligned.json`（`aligned_to: "A0 test rows; dropped_no_pmag excluded"` + `source_run_id`，现标 `status=aligned_on_small_sample_only`）；`config/r1_baseline.json` 现登记 **1400d + platt 基准**（365d_v2 旧值整体移入其 `superseded` 字段，未删除）。

| 窗 | r1ref_bss | baseline_bss | delta_pp | pass | A0−R1REF | n_test（R1REF / 基线） | dropped_no_pmag |
|---|---|---|---|---|---|---|---|
| W1 | 6.5467% | 6.5467% | 0.0000 | 是 | −7.6523 | 403 / 403 | 156 |
| W2 | 9.9302% | 9.9302% | 0.0000 | 是 | −0.2125 | 688 / 688 | 221 |
| W3 | −10.2531% | −10.2531% | 0.0000 | 是 | +4.7236 | 561 / 561 | 254 |
| W4 | 11.4357% | 11.4357% | 0.0000 | 是 | −1.4584 | 411 / 411 | 250 |

结论：

1. **sanity 4/4 通过**：R1REF 逐窗与本表**完全一致**（`delta_pp` 全 0.0000，bss/brier/auc/n_test 逐项相同）⇒ 本表基线可复现，「W1 差 −7.65pp」是**比较基准问题**，不是基线数值问题，也不是模型问题。
2. 本次运行中 `dropped_no_pmag` 的行都落在 embargo 隔离带（本来就不进 train/valid/test 任何一段）——依据是逐窗 bss/brier/auc/**n_test 全同**；R1REF 因此等价于「同一批行上的 R1」（特征 41 列 vs A0 的 42 列，唯一差别是 `p_mag_oof`）。
3. **`p_mag_oof` 是差距来源**：`A0 − R1REF` = −7.6523 / −0.2125 / +4.7236 / −1.4584pp，即加 `p_mag_oof` 列（41→42 列 + train 段 vocab）后四窗中三窗劣于纯 R1 特征。该差值仅作诊断记录，不作门槛。

> **订正注（2026-12-23）**：上述 R1REF 对齐只在**小样本（365d_v2 + isotonic）口径**内成立，作用降级为「小样本口径自洽性验证」；R1 基准 = **1400d + platt**（见 §6.1 ✅ 复现结论）。
> **已由 1400d 重跑取代（2026-12-23，见 §7.1）**：上表 `A0−R1REF`（−7.6523 / −0.2125 / +4.7236 / −1.4584pp）与「`p_mag_oof` 是差距来源」的结论**作废**。在 1400d + platt 上：R1REF 逐窗 `delta_pp` 全 0.0000、sanity **4/4 通过**；`A0−R1REF` = **+0.3736 / −0.0728 / +1.5256 / −0.3163pp**（均值 +0.3775pp，2/4 窗为正）→ `p_mag_oof` **不是**负向因素。故 A0–A4 的 sanity 与增量结论**一律以 §7.1 为准**。


### 6.2 R2（提案·待人工确认）

| 指标 | 现状 | 提案门槛 | 说明 |
|---|---|---|---|
| 方向一致率 | 0.7156 | ≥0.65 且样本 ≥1000 | 现状样本 320，**必须先扩样本** |
| 门控净胜率 | 0.5385（S2）/ 0.4815（S3） | ≥52% 且 ≥3/4 窗 | 现状未过 |
| 标注噪声 | 2/12 | ≤10% 且双标仲裁 | 必须先做双标 |

### 6.3 R3（提案·待人工确认，与消融绑定）

| 指标 | 提案门槛 | 为什么需要 |
|---|---|---|
| BSS 相对单环基线 | 提升 ≥2 个百分点，且 ≥3/4 窗 | 辅证必须证明「比只信 R1 更好」 |
| 拦后覆盖率 | ≥40% | 防止把一切都拦掉刷指标 |
| 拦后净收益 | 高于拦前（线性口径，仅研究用途） | 辅证不能只优化分类指标 |
| 五分位单调 | Spearman ≥0.8，4/4 窗 | 与 R1 同口径 |
| 消融完整性 | 必须含「无辅证」基线 A0 | 缺 A0 直接判无效 |
| `mask_rate.macro_support` / `micro_support` | 必须如实上报 | 防「假装四维」（现状二者 1.0） |
| **R2 方向校验提升（新增）** | `p1 − p0 ≥ 3pp` 且 ≥3/4 窗，`p1` 覆盖率 ≥40% | 「R3 完善 R2 准确度」的唯一可量化口径；同时报告 `p0` 不变差（防靠降覆盖刷精度） |
| **双头一致性** | `head_mag` 与 `head_dir` 在同一事件上不得给出矛盾的高置信（`p≥0.7` 同时 confirm 且 veto） | 决策可解释性下限 |

### 6.4 通用裁决规则（沿用）

- 单窗不裁决；**≥3/4 窗**同向才算过；
- τ 只在 valid 选，test 一次性判定；
- **有效独立样本**：24h 标签日度重叠，有效独立样本 ≈ 覆盖天数（现 932 天）。任何「提升」必须同时报告有效样本量；有效样本 <500 天时只允许出「探索」结论，不得作为准入依据；
- 任一环不过 → 只写 `runtime/candidates` + 负向入账，**不得**改 gate 字段；
- 晋升 = 45 PASS + 人工批准 + `review_queue.jsonl` 留痕，三者缺一不可。

### 6.5 R1 门控口径（定版·两态）

**R1 的角色 = 波动门控，不是方向信号**：`p_mag` 只回答「未来 24h 是否属于高波动（`|ret| > p70(train)`）」，用来给下游定**两态**（`vol_high` / `rest`）与仓位。**硬边界**：`direction` 只能来自 R2/R3，R1 **永不产方向**（`train_m1` 对 `mag` 标签已强关 `shadow_allowed`，`gate.note=label_semantics_not_direction`）。**门控态数由用户裁决为两态**（2026-12-23），`calm`/`tau_lo` 不再产出。

**基准（唯一）**：样本 `ml_data/experiments/event_samples_1400d_ev_micro.jsonl`（22087 行 / 3506 事件，2023-01-29→2026-11-26）+ 4 窗扩张前缀 55/70/85/100%（`qwen_eval_4window` 口径）+ embargo 5d + 标签 `|forward_return_24h| > p70(train)`。365d_v2 结果一律只作小样本参考，不得当基准（见 §6.1）。

**执行入口**（只读，不写模型）：`python3 -m scripts.r1_gate --out config/r1_gate.json`（`schema=r1_gate.v2`，12.63s，`code_hash=ca0ef419…`，`git_head=8cb1a69`）。产物 `config/r1_gate.json` 内含逐窗 τ、逐窗 test 指标、`global` 与规则原文。**两态定版后的输出装置**：`gate_mode="two_state"`、`tau_lo=null`、`note="2026-12-23 用户裁决：接受两态"`；逐窗指标键为 `coverage_high/precision_high/recall_high` + `coverage_rest/precision_rest`（`rest` = `p < tau_hi`）。重跑后 BSS 与 `tau_hi` **逐位不变**（`19.5237/32.9449/13.8180/18.2401%`、`0.423116/0.488613/0.419163/0.602161`），`degraded` 由 4 条 `tau_lo_ge_tau_hi_clamped` 变为**空**——证明删 `tau_lo` 没有动主判据，只删掉了恒为空的 calm 态。

**校准器选择规则（先写规则后跑数，跑完未改）**：①取 4 窗平均 BSS 更高者；②任一窗 BSS < −5% 则一票否决；③两者都过且均值差 <1pp → 取 `platt`（参数少、方差低）。

| 校准器 | bss（W1/W2/W3/W4） | bss 均值 | bss 最低 | brier（W1/W2/W3/W4） | auc（W1/W2/W3/W4） | q_spearman | mean_p（W1–W4） | 否决 |
|---|---|---|---|---|---|---|---|---|
| **platt**（定版） | **19.5237 / 32.9449 / 13.8180 / 18.2401 %** | **21.1317%** | 13.8180% | 0.182268 / 0.120504 / 0.176764 / 0.158595 | 0.777474 / 0.870189 / 0.754196 / 0.781118 | 1.0 / 1.0 / 0.9 / 1.0 | 0.356210 / 0.246509 / 0.308461 / 0.282184 | 否 |
| isotonic | 16.6399 / 32.1540 / 4.8969 / 17.0594 % | 17.6875% | 4.8969% | 0.188800 / 0.121925 / 0.195062 / 0.160885 | 0.775020 / 0.869220 / 0.747979 / 0.776281 | 1.0 / 0.9 / 0.9 / 1.0 | 0.364974 / 0.232998 / 0.314941 / 0.289257 | 否 |

> 结论：**platt 定版**。两者均无窗触发 −5% 否决（最低 13.8180% / 4.8969%），但均值差 **3.4442pp ≥ 1pp** → 直接取更高者，未动用「差 <1pp 取 platt」的并列条款。platt 的 BSS 与 §6.1 复现值逐位一致（同为 19.5237/32.9449/13.8180/18.2401%）。两校准器 `n_test` / `positive_rate` 相同（1901/2380/2794/3551；34.666/23.487/28.812/26.331%），差异只来自校准器本身。

**两态定义与 τ 选取规则**（`config/r1_gate.json.rule` 原文；**2026-12-23 用户裁决：接受两态**）：

- 状态：`vol_high`（p ≥ `tau_hi`）/ `rest`（p < `tau_hi`）；**`neutral` / `calm` 两态已删**，`tau_lo` 字段保留但恒为 `null`。
- `tau_hi` = **最小的** τ 使 valid 上 `precision(|ret|>p70) ≥ 0.60`；达不到 → 取 valid 最大 F1 的 τ 并 `degraded += "tau_hi_precision_unmet"`。
- **`tau_lo` 已删除**：v1 预注册判据（「低波动判对率 ≥0.70」）在本标签口径下必然退化——标签按 `p70(train)` 定义 ⇒ 低波动占比天然 ≈0.70，4 窗选出的 `tau_lo`（0.7723/0.6134/0.7271/0.6402）全部 ≥ `tau_hi`，`calm` 区间恒为空。用户裁决**不接受「假三态」**：直接定版为两态，不再保留 `tau_lo` 的产出与 `tau_lo_*` 降级标记（单测 `tests/test_r1_gate.py::test_gate_is_two_state_and_produces_no_tau_lo` 锁定）。
- 候选 τ = valid 概率去重升序值（确定性），并列取更小 τ；**τ 只在 valid 选，禁止用 test 选**（单测用「换 test 集合 τ 不变」锁定）。
- **生产用 `global`（4 窗 τ 的中位数），评估用逐窗 τ**。

| 窗 | tau_hi（逐窗） | valid prec_high | valid prec_rest | test cov_high | test prec_high | test recall_high | test cov_rest | test prec_rest | n_test |
|---|---|---|---|---|---|---|---|---|---|
| W1 | 0.423116 | 0.603476 | 0.875344 | 0.468175 | 0.548315 | 0.740516 | 0.531825 | 0.830861 | 1901 |
| W2 | 0.488613 | 0.602719 | 0.802508 | 0.175210 | 0.741007 | 0.552773 | 0.824790 | 0.872644 | 2380 |
| W3 | 0.419163 | 0.603693 | 0.869799 | 0.385469 | 0.485608 | 0.649689 | 0.614531 | 0.835760 | 2794 |
| W4 | 0.602161 | 0.604113 | 0.720788 | 0.060265 | 0.644860 | 0.147594 | 0.939735 | 0.761163 | 3551 |
| 均值 | — | — | — | **0.272280** | **0.604947** | **0.522643** | **0.727720** | **0.825107** | 10626 |
| **global** | **0.455865** | — | — | 0.454498 / 0.205882 / 0.341088 / 0.232611 | 0.553241 / 0.659184 / 0.503673 / 0.549637 | 0.725341 / 0.577818 / 0.596273 / 0.485561 | 0.545502 / 0.794118 / 0.658912 / 0.767389 | 0.825458 / 0.875132 / 0.823466 / 0.823486 | — |

**降级与未达标（如实记录，未调规则美化）**：

1. **两态是裁决结果，不是降级**：v1 的 `tau_lo` 规则 4 窗全部触发 `tau_lo_ge_tau_hi_clamped`（`calm` 区间为空），根因是该判据在本标签口径下近退化（低波动占比天然 ≈0.70）。2026-12-23 用户裁决接受两态，故 v2 直接删掉 `tau_lo`/`calm`，`degraded` 相应清空；主判据 `tau_hi` 与 BSS 均未变。
2. **test 侧 `precision_high` 只 2/4 窗 ≥0.60**（W1 0.5483、W3 0.4856 低于 valid 的 0.60），valid→test 有衰减；`global` τ 下同样 2/4 窗 ≥0.60（W3 0.5037、W4 0.5496）。`recall_high` 均值 0.5226、`coverage_high` 均值 0.2723 → 高波动召回偏低，W4 尤甚（0.1476）。
3. 高波动覆盖率低（W4 0.0603）说明 `tau_hi=0.602161` 在该窗很靠尾部；生产用 `global` 0.455865 可把 W4 覆盖拉到 0.2326（precision 0.5496）。

---

## 7. 消融实验设计（Phase1 的唯一目的：证明辅证有用）

| 组 | 特征 | 预期（预注册） |
|---|---|---|
| **A0** | **R1 全特征 + `p_mag_oof`（不含任何 support）** | 基线。**必须与 R1 特征同构**，否则「提升」可能只是「多给了特征」而不是「辅证有用」 |
| A1 | A0 + `tech_support` | 若技术维有效，BSS 提升 |
| A2 | A0 + `breadth_support` | 若广度维有效，BSS 提升 |
| A3 | A0 + `tech_support + breadth_support` | 主申报组（当前唯一有数据的两维） |
| A4 | A3 + `macro(tighten_mult)` + `micro_support` | **当前不可判**：双侧开关默认关闭 → mask 率 100%，预期与 A3 等价；等价即证明「不是四维，是两维」 |

**评审 P0 修正说明**：初稿 A0 只有 `[p_mag_oof]` 一个特征，而 R1 有数十维特征 → A3 相对 A0 的提升无法区分「辅证增量」与「特征增量」。改为「R1 全特征 + `p_mag_oof`」后，A1/A2/A3 的增量才唯一归因于四维 support。

**必须同时上报**：`coverage@τ`、`precision/recall`（在真实低幅样本上的拦截）、`mask_rate`、逐维 `support` 分布、`tighten_mult` 分布；**以及方向校验三件套** `p0`（R2 全样本方向准确率）、`p1`（confirm 子集准确率）、`p1−p0`。**禁止**只报 AUC。

**双头训练口径**：A0–A4 每组都同时训练 `head_mag` 与 `head_dir`；`head_dir` 的基线 `p0` 直接取 R2 在该窗的全样本方向准确率（不训练、只统计），因此「R3 是否改善 R2」不需要额外基线组。

**否决条件（任一即判 R3 无效）**：A3 相对 A0 提升 <2pp；或 A3 覆盖率 <40%；或 4 窗只有 ≤2 窗同向；或 A4 与 A3 差异 <0.5pp 却宣称「四维有效」；或 A0 与 R1 特征不同构（该次实验直接作废）。

### 7.1 1400d 重跑结果（2026-12-23）

**为什么重跑**：上一轮（365d_v2 / 5007 行 / 1262 事件 + isotonic）与 R1 基准（1400d / 22087 行 / 3506 事件 + platt）**不同样本 + 不同校准器**，其 A0–A4 增量不能当裁决依据（见 §6.1 订正注）。本轮把消融搬到**正确基准**上重跑，四问逐条用实测数字回答。

**口径**：样本 `ml_data/experiments/event_samples_1400d_ev_micro.jsonl`（22087 行 / 3506 事件）；`--calibrator platt`（头训练校准器，新增可透传参数，默认 platt；`isotonic` 保留作对照）；`--dir-source none`（方向头挂起）；4 窗 55/70/85/100%；seed 42；embargo 5d；supports = `ml_data/aux_supports_1400d_ev_micro.jsonl`。产物 `runtime/runs/r3_ablation_20261223T141256Z-r3-ablation-6g-4w-none-platt.json`（21.73s）。`dropped_no_pmag` = 175/330/293/197；`mask_rate_by_dim` = tech 8.0592% / breadth 0 / macro 100% / micro 100%。

**四问答案**

| # | 问题 | 实测（W1 / W2 / W3 / W4，pp） | 均值 | 结论 |
|---|---|---|---|---|
| 1 | `R1REF` 四窗 BSS 是否逐位对上 `19.5237/32.9449/13.8180/18.2401`，sanity 是否 4/4 | R1REF = **19.5237 / 32.9449 / 13.8180 / 18.2401%**，`delta_pp` 全 **0.0000**，`n_test` 1901/2380/2794/3551 与基线逐项相同 | — | **对上了，sanity 4/4 通过**（不同构问题已消除） |
| 2 | `A0 − R1REF`（`p_mag_oof` 边际效应）是否仍为负 | **+0.3736 / −0.0728 / +1.5256 / −0.3163** | **+0.3775** | **不再为负**（2/4 窗为正）；365d 的 −1.15pp **作废** |
| 3 | `A1 − A0`（技术维 rank 单维增量）是否仍有效 | **−1.0458 / +0.4604 / +0.8163 / +0.4462** | **+0.1693** | **不成立**：3/4 窗为正但幅度只有 +0.17pp，**未达 §3.3「≥1pp」单维门槛**；365d 的 +2.88pp **作废** |
| 4 | `A2 − A0`（广度维）与 `A3 − A0`（两维）是否仍互相抵消 | A2−A0：**+0.3244 / −0.3055 / +0.1046 / −0.3500**（均值 **−0.0566**，2/4 正）<br>A3−A0：**−2.2154 / +0.0874 / +1.2690 / +0.5555**（均值 **−0.0759**，3/4 正） | — | **广度维无增量**（均值转负）；**两维仍抵消**：A3 3/4 窗为正但均值被 W1 −2.2154pp 拖成负，A3 均值 21.4333% **低于** A1 21.6785% 与 A2 21.4526%；A3 覆盖 26.0111% **< 40% 门槛** |

**逐窗 BSS（×100，同一轮内可比）**

| 窗 | R1REF | A0 | A1(+tech) | A2(+breadth) | A3(两维) | A4(+macro/micro) |
|---|---|---|---|---|---|---|
| W1 | 19.5237 | 19.8973 | 18.8515 | 20.2217 | 17.6819 | 17.6819 |
| W2 | 32.9449 | 32.8721 | 33.3325 | 32.5666 | 32.9595 | 32.9595 |
| W3 | 13.8180 | 15.3436 | 16.1599 | 15.4482 | 16.6126 | 16.6126 |
| W4 | 18.2401 | 17.9238 | 18.3700 | 17.5738 | 18.4793 | 18.4793 |
| **均值** | **21.1317** | **21.5092** | **21.6785** | **21.4526** | **21.4333** | **21.4333** |

`A4 − A3 = 0.0000pp`（`two_dim_only=true`，`mask_breadth` 被训练段剪枝）→ **「实为两维」结论不变**。`q_spearman`：R1REF/A0 = 0.975、A1–A4 = 1.0。

**与 365d 轮次对照**

| 量 | 365d_v2 + isotonic（1262 事件） | **1400d + platt（3506 事件）** | 处置 |
|---|---|---|---|
| `A0 − R1REF` 均值 | −1.15pp（3/4 窗负） | **+0.3775pp**（2/4 正） | 旧值**作废** |
| `A1 − A0` 均值 / 为正窗 | +2.8758pp / 3/4 | **+0.1693pp / 3/4** | 旧结论「技术维有效」**作废** |
| `A2 − A0` 均值 / 为正窗 | +2.3249pp / 2/4 | **−0.0566pp / 2/4** | 旧结论「广度维有效」**作废** |
| `A3 − A0` 均值 / 为正窗 | +1.6716pp / 2/4 | **−0.0759pp / 3/4** | 旧结论「两维叠加有增量」**作废** |
| `A4 − A3` | 0.00pp | **0.00pp** | **保留**（结构等价） |
| tech / breadth `available_rate` | 0.843 / 1.000 | **0.9259 / 1.000** | 覆盖面不是本轮增量的来源 |

**作废 / 保留（明确划界）**

- **作废（以 1400d 为准）**：①「技术维 rank 有增量（+2.88pp、1/4→3/4 窗）」；②「广度维有增量（+2.32pp）」；③「A3 是优于 A0 的主申报组（+1.67pp）」；④「`p_mag_oof` 有害（−1.15pp）」。四条均只在 365d_v2 + isotonic 口径成立。
- **保留**：①`A4 ≡ A3`（实为两维，0.0000pp，两轮一致）；②缺失口径（`p_mag_oof` 缺失整行剔除、`support_*` 缺失 NaN + mask、训练段常量列剪枝）；③`R1REF` 对齐 sanity 机制（本轮 4/4 通过、逐位复现）。
- **365d 轮次的偏差归因**：小样本（1262 事件）+ 弱校准器（isotonic）会放大单维「增量」；同代码路径下 1400d 的 A1/A2 增量回到 ±0.2pp 量级 → 365d 的 +2~3pp 应判为**小样本噪声**，不是辅证有效性证据。365d 数值**只作敏感性记录**（`config/r1_baseline.json.superseded`、PLAN §6.1），禁止参与门禁比较。

**本轮裁决影响**：按 §7 否决条件，`a3_vs_a0_bss_gain_pp = −0.0759pp`（<2pp）、`a3_coverage = 0.2601`（<40%）→ **A3 未过**，R3 不得申请准入，只作诊断（`verdict_flags` 全 `pass=false`，`dir_head_suspended`）。技术/广度两维的映射公式（rank / `|ev_x_breadth−0.5|·2`）**不再被数据支持**，下一轮若要继续，应换交互/门控结构而非继续调映射（见 PLAN §6.1 结论 5）。

### 7.2 R3 形态 v2：条件校准与分档阈值

**为什么改形态**：§7.1 已证明「加特征」形态（A1–A4 给 R3 分类头喂 `support_*`）零增量——根因是 support 与 R1 特征**同源**（`support_tech` 就是 R1 的 `micro_features` 分位 rank，`support_breadth` 也来自同一 `cross_asset_aggregates`），再喂一遍只是重复信息，且 A3 覆盖 26.0111% < 40%。故 v2 **不再加特征、不再重训 R3 头**，改为把 R1 的概率**条件化**：先用 support 分档，再在档内**重新校准**并**给每档单独定阈值**。R1 模型、标签、切分、校准器全部不动。

**设计（1–6，跑数前预注册原文，跑完不回改）**

1. `composite_support = mean(available dims 的 support)`，仅用 `available=true` 的维度；全不可用 → `state="unknown"`（归入 global 校准，不单独分档）。
2. `state` 由 **train+valid 段**的 `composite_support` 三分位切点（q33/q67）决定，`state ∈ {low, mid, high}`；切点只在 train+valid 上算，**test 绝不参与**。
3. 每个 state 上：用 **valid 段**（该 state 内的样本）拟合 platt 把 `p_mag`（R1 原概率，不动模型）映射为 `p_state`；valid 行数 <150 的 state 回退到 global platt 并标 `degraded`。
4. 分档阈值 `tau_s`：沿用 R1 规则「该 state valid 上最小的 τ 使 `precision(|ret|>p70) ≥ 0.60`；达不到取 valid 最大 F1 的 τ，标 `degraded`」。
5. 对照基线 = R1 单阈值门控（global τ 0.4559 与逐窗 τ 各一版），**同一批 test 行、同一 platt 概率**。
6. **预注册成功判据（必须先写进文档，再跑）**：满足其一才算 v2 有效——
   (a) `precision_high` 4 窗中 ≥3 窗 ≥0.60 且均值较基线提升 ≥2pp；
   (b) BSS 均值提升 ≥1pp 且 4 窗无单窗下降 >2pp；
   且两者都要求 `coverage_high` 相对基线下降 ≤5pp。**未达标即判否决**，如实写结论，不许放宽。

**补充预注册（把 1–6 的歧义处在跑数前写死，防止看数后回改）**

| # | 口径 |
|---|---|
| P1 基线取严 | 逐项取两版基线中**更强**的一版：`bss` / `precision_high` 取 max；`coverage_high` 也取 max 作覆盖率参照（参照越高，允许的下降空间越小 → 最严），不挑软柿子 |
| P2 覆盖率约束逐窗核 | 4 窗**每窗**都要满足 `coverage_high(v2) − coverage_high(base) ≥ −5pp`；任一窗跌破 → 判据 (a)/(b) 均不成立 |
| P3 单位 | 「pp」= 百分点；比较式一律 `(v2 − base) × 100`。`bss` 本身是比例（0.1952 = 19.52%），故「BSS 提升 1pp」= 比例差 0.01 |
| P4 state 判定 | `composite < q33 → low`；`q33 ≤ composite < q67 → mid`；`composite ≥ q67 → high`；`composite is None`（四维全不可用）→ `unknown`，用 global 校准与 global τ，**不单独分档**。切点用线性插值分位（确定性，不引 numpy） |
| P5 `p_state` 与 BSS 口径 | `p_mag` = R1 现有 platt 输出（`train_m1(calibrator_kind="platt")` 的 valid/test 概率，模型与标签不动）；`p_state` = 档内 platt 对 `p_mag` 的二次映射；**v2 的 BSS 用 `p_state` 算，基线的 BSS 用 `p_mag` 算**，两者同一批 test 行 |
| P6 硬失败 | `windows < 4`、任一窗训练失败、任一窗关键指标为 None → 直接 `fail`（不补窗、不插值） |
| P7 判定式 | `verdict = (a ∨ b) ∧ coverage`；`hit` 记录命中哪条；两条都没命中即 `fail` |

**实现与入口**

- 纯函数层 `event_driven/r3_state_gate.py`：`composite_support` / `build_states` / `fit_state_calibrators` / `apply_state_calibration` / `select_state_thresholds` / `state_gate_metrics` / `evaluate_vs_baseline`；**无 IO 副作用**，`DESIGN` 常量与本节 1–7 条同源。
- 脚本层 `scripts/r3_state_gate.py`：`python3 -m scripts.r3_state_gate`（只读，不写模型）。逐窗复用 `three_ring._window_slices` 的四窗切分 + `m1_model.train_m1`（`label_mode=mag`、`calibrator_kind=platt`）+ `r1_gate.select_taus` / `gate_metrics` 的度量口径。
- 产物：`config/r3_state_gate.json`（`schema="r3_state_gate.v1"`，含 `design` / `states` / `by_window` / `verdict` / `degraded` / `created_at`）+ `runtime/runs/r3_state_gate_<ts>.json`（同内容 + 明细与隔离证据）。
- 测试 `tests/test_r3_state_gate.py`：切点只用 train+valid、缺失走 global 且标 degraded、τ 只在 valid 选、`unknown` 不单独分档、判据函数 pass/fail 两路、全 0.5 时退化为 global 单阈值（等价性）。

**硬边界**：不改 `m1_model.py`；不改 `three_ring.py` 既有语义（`run_ablation` / `_bss` / `_window_slices` 均原样复用）；不新增 `sys.path.insert`；不跨域 import；test 段严禁参与任何拟合与选参。

**实测结果（2026-12-23，1400d / 4 窗 / platt；`python3 -m scripts.r3_state_gate`，12.32s，`schema=r3_state_gate.v1`）**

产物：`config/r3_state_gate.json` + `runtime/runs/r3_state_gate_20261223T160030Z.json`（旧产物未覆盖）。**台账 anchor（说明比较是同行的）**：基线 `BSS = 19.5237 / 32.9449 / 13.8180 / 18.2401%`、逐窗 `tau_hi = 0.423116 / 0.488613 / 0.419163 / 0.602161`，与 §6.5 **逐位一致**；`n_test = 1901 / 2380 / 2794 / 3551`、`n_valid = 1724 / 2257 / 2939 / 3333`。

**预注册判据逐条核（未放宽）**

| 判据 | 门槛 | 实测 | 结论 |
|---|---|---|---|
| (a) `precision_high` 窗数 | 4 窗中 **≥3 窗 ≥0.60** | **1/4**（仅 W2 68.0258%；W1 53.3971% / W3 49.0640% / W4 57.5058%） | **不成立** |
| (a) `precision_high` 均值 | 较基线 **≥ +2pp** | **−4.0713pp** | **不成立** |
| (b) BSS 均值 | 较基线 **≥ +1pp** | **−1.4775pp** | **不成立** |
| (b) 单窗 BSS | 无单窗下降 **>2pp** | 最差 **−2.1089pp**（W1） | **不成立** |
| coverage 约束 | 逐窗下降 **≤5pp** | 最差 **−11.0674pp**（W4：12.1937% vs 23.2611%） | **不成立** |

⇒ `verdict = **fail**`（`hit=[]`，`reasons=["coverage_drop_exceeds_tolerance","neither_a_nor_b"]`）。基线参照按 P1 逐项取两版中更强的一版（`bss` 两版同值；`precision_high` W1/W3 取 global、W2/W4 取逐窗；`coverage_high` W1/W3/W4 取逐窗、W2 取 global）。

**逐窗对照（同一批 test 行、同一 platt 概率；`bss` = ×100，其余 %）**

| 窗 | v2 BSS | 基线 BSS（逐窗 τ） | 基线 BSS（global τ） | v2 prec_high | 基线 prec（逐窗 τ / global τ） | v2 cov_high | 基线 cov（逐窗 τ / global τ） | v2 recall_high | 基线 recall（逐窗 τ / global τ） |
|---|---|---|---|---|---|---|---|---|---|
| W1 | **17.4148** | 19.5237 | 19.5237 | 53.3971 | 54.8315 / 55.3241 | 54.9711 | 46.8175 / 45.4498 | 84.6737 | 74.0516 / 72.5341 |
| W2 | **31.8016** | 32.9449 | 32.9449 | 68.0258 | 74.1007 / 65.9184 | 19.5798 | 17.5210 / 20.5882 | 56.7084 | 55.2773 / 57.7818 |
| W3 | **12.3669** | 13.8180 | 13.8180 | 49.0640 | 48.5608 / 50.3673 | 36.3278 | 38.5469 / 34.1088 | 61.8634 | 64.9689 / 59.6273 |
| W4 | **17.0335** | 18.2401 | 18.2401 | 57.5058 | 64.4860 / 54.9637 | 12.1937 | 6.0265 / 23.2611 | 26.6310 | 14.7594 / 48.5561 |
| 均值 | **19.6542** | 21.1317 | 21.1317 | **56.9982** | 60.4947 / 56.6434 | **30.7681** | 27.2280 / 30.8520 | **57.4691** | 52.2643 / 59.6248 |

- **BSS 4/4 窗低于基线**（−1.1433 ~ −2.1089pp）→ 条件化校准**没有**带来更好的概率质量，只增加了方差。
- **precision_high 4/4 窗低于「更强的那版基线」**；相对 global τ 基线也只有 W2（+2.1074pp）为正。
- **coverage 不是稳定抬升而是乱跳**：W1 +8.1536pp / W2 −1.0084pp / W3 −2.2191pp / W4 −11.0674pp。

**三个 state 的切点 / 样本量 / τ（逐窗；platt 参数为该档 valid 上拟合的 `p_mag → p_state`）**

| 窗 | q33 | q67 | low：valid 行 / platt(coef, intercept) / τ | mid：valid 行 / platt(coef, intercept) / τ | high：valid 行 / platt(coef, intercept) / τ | global platt(coef, intercept) / τ |
|---|---|---|---|---|---|---|
| W1 | 0.312500 | 0.541667 | 333 / (2.20429283, −1.78093045) / 0.196216 | 575 / (4.65147017, −2.38423171) / 0.445149 | 816 / (6.56658198, −3.50902583) / 0.166357 | (5.63123334, −2.89640452) / 0.311738 |
| W2 | 0.316667 | 0.537500 | 778 / (4.72885826, −2.43839405) / 0.504337 | 761 / (4.38726181, −2.31744541) / 0.401534 | 718 / (5.02490058, −2.58534917) / 0.457121 | (5.33854979, −2.69138435) / 0.465720 |
| W3 | 0.329167 | 0.533334 | 807 / (4.83207340, −2.55403822) / 0.374218 | 1189 / (6.08818666, −2.88655624) / 0.417119 | 943 / (5.48955760, −3.08336257) / 0.392775 | (5.92924853, −3.00998946) / 0.372203 |
| W4 | 0.320478 | 0.529166 | 1270 / (5.84775543, −2.57900347) / 0.521477 | 958 / (4.58501682, −2.21836884) / 0.449443 | 1105 / (4.54435267, −2.64691624) / 0.564238 | (4.93397452, −2.50096071) / 0.514399 |

切点跨窗稳定（`q33` 0.3125–0.3292、`q67` 0.5292–0.5417），说明 `composite_support` 的分布本身没漂移；**漂的是 τ**（low 0.1962→0.5215、mid 0.4015→0.5043、high 0.1664→0.5642），档内 τ 的窗间波动比 R1 单阈值（0.4192–0.6022）更大。

**回退与降级（如实记录）**

1. **无 platt 回退**：三档 valid 行数 333–1270 全部 ≥150，`fallback_states=[]`。
2. **`unknown` 档 0 行**（valid 与 test 均为 0）：四维里 tech/breadth 至少一维可用，故 1 中「全不可用 → global」的分支在本样本上未被触发（该分支由单测 `test_unknown_is_not_a_separate_bucket` 锁定）。
3. **唯一降级**：`w1:thresholds:low:tau_precision_unmet` —— W1 的 low 档在 valid 上无论如何达不到 `precision ≥ 0.60`，按 R1 规则退回最大 F1 的 τ=0.196216；副作用是 W1 覆盖被抬到 54.9711%（+8.1536pp）而 precision 53.3971% 更差。**规则未改**。

**结论（不粉饰）**

**v2 亦否决，R3 待外部维度数据补齐后再启动。**

- 归因（只解释已发生的事实，不再调参）：①档内 platt 的 `coef` 全在 4.54–6.57（远大于 1），本质是把 R1 概率**再压陡**，不是新增信息；在 333–1270 行的 valid 上拟合第二层 platt 只增加方差 → **BSS 4/4 窗下降**。②档内 τ 窗间不稳定 → coverage 波动 −11.07 ~ +8.15pp，precision 无一致提升。③根因与 §7.1 同一条：`composite_support` 由 tech/breadth 两维组成，而这两维**与 R1 特征同源**，在给定 `p_mag` 后几乎没有剩余信息 ⇒ 「分档 + 档内重校准」与「加特征」一样拿不到增量。
- **与 §7.1 的关系**：§7.1「加特征形态已证否」+ §7.2「条件校准形态已证否」合并为同一结论——**在现有两维同源 support 下，R3 任何形态都不成立**；问题不在形态选择，而在**缺独立外部维度数据**（`macro`/`micro` 当前 `mask=100%`，见 §1.3 与 §7.1 的 `mask_rate_by_dim`）。
- **重启条件（前置）**：`AUX_DIM_MACRO_ENABLED` / `AUX_DIM_MICRO_ENABLED` 有历史序列且非中性（当前 `mv_funding_z` 非中性率 0.000、`mv_short` 恒 0.5，进训即常数列）后，再按 §7.2 的同一预注册判据复跑；在此之前 R3 只保留诊断脚本，不申请准入、不进生产链路。
- **test 隔离证据（4/4 窗，`isolation` 字段）**：`cutpoints_recomputed_without_test=true`、`thresholds_recomputed_from_valid_only=true`、`fit_mask_true_on_test=0`、`cutpoint_source="train+valid_only"`、`tau_source="valid_only"`；单测另锁「改 test 分布 → 切点不变 / τ 不变」（`tests/test_r3_state_gate.py`，11 例全绿）。
- **本节新增判据不改 §6.3**：§6.3 的 R3 准入门槛仍按「A0–A4 消融」口径，v2 失败只说明形态二否决，准入仍为「未申请」。

---

## 8. 不做 / 风险

**不做（硬边界）**

- 不产方向、不改 `EVENT_ASSET_MATRIX`、不改阈值 `on/off/close`、不改 `HEAT_REF`；
- 不开仓、不碰 22 `OrderGateRegistry` / 50-NN 注册表 / 42 适配器；
- 不训练 LLM（R2 只训轻量映射；语义解析器仍是规则/既有模型）；
- 不新增第二套切分器/校准器/指标定义（口径以 64 为 SSoT）；
- 不写跨域表（缺口只登记）。

**风险**

| 风险 | 影响 | 缓解 |
|---|---|---|
| 样本量小（3506 事件 / 932 天，有效独立样本 ≈ 天数） | R3 过拟合，指标不稳 | 禁止调参选型；3/4 窗；只做一次裁决 |
| 微观维训练全中性、生产有值 | 训练/生产分布偏移 | `requires_context` 校验 + mask 列 + P0 直接不训该维 |
| 宏观维无历史序列 | 「四维」实为「两维」 | SPEC 如实标 2 维，A4 组等价即公开说明 |
| 三环串接泄漏 | R3 指标虚高 | 强制 OOF；review 检查 `p_mag_oof` 来源 |
| 64 编排不可用 | 无法自动判定重训 | 降级：29 直接跑脚本，台账手工补登记（FAIL-OPEN） |

---

## 9. 三图与门禁命中说明

命中强制清单（不可跳过）：**新产物键** `ring_output.v1`、**新模块/新脚本** `aux_context.py` / `run_three_ring.py`、**跨域调用**（40 产物 / 19 DAL / 64 CLI）、**新契约**（三环产物契约）。故三图必出：

- [架构链路图](./DESIGN-29-three-ring-aux-arch.md)
- [数据消费图](./DESIGN-29-three-ring-aux-data.md)
- [前端设计图](./DESIGN-29-three-ring-aux-frontend.html)

评审以「SPEC + 三图」为输入；Plan 必须回引上述路径。

---

## 10. 待确认与裁决记录

**2026-12-23 用户裁决（已生效，本 SPEC 按此冻结）**

| # | 待确认项 | 裁决 | 影响 |
|---|---|---|---|
| Q1 | 三环训练归属 | **29 自训**（64 只做口径/台账/门禁/编排判定） | §5 生效；不新增 64 adapter |
| Q3 | 微观维是否重建 `--with-dal` 样本 | **暂不重建** | `AUX_DIM_MICRO_ENABLED=0` 保持双侧关闭；A4 与 A3 预期等价，报告须写明「实为两维」 |
| — | R2 未过门禁时 R3 是否可先落地 | **允许** | R2 不阻塞 R3；报告须如实标「R2 待建」 |

**仍按建议默认执行（如无异议不再单独确认）**

| # | 项 | 默认 |
|---|---|---|
| Q2 | 宏观维 P0 | 先用 19 DAL `fedwatch` 兜底 + `degraded`，不等 40 落历史序列 |
| Q5 | §6.2/§6.3 门槛写判据锁 | 评审通过后由人工写入，本轮不自评 |

**延后到 R2 阶段再定**

| # | 项 | 触发条件 |
|---|---|---|
| Q4 | R2 扩样本仲裁方式 | 启动 R2 时定；建议双人交叉 ≥1000 条、噪声 ≤10% |

---

## 11. 里程碑（只排顺序，不定时间）

| 阶段 | 内容 | 出口判据 |
|---|---|---|
| P0-契约 | 本 SPEC + 三图 + 评审 | 评审通过（P0 项无未决） |
| P0-骨架 | `aux_context.py` + 四 provider（技术/广度）+ `run_three_ring.py` + `ring_output.v1` 落盘 | 单测 + 一条真实事件跑通，`mask_rate` 如实上报 |
| P0-消融 | A0–A3 四组 × 4 窗 | 报告含 BSS/覆盖率/拦截精度/mask_rate |
| P1-缺口 | 宏观历史（40）/微观历史（18/19）落表 | 覆盖率 ≥60% 才允许进 R3 特征 |
| P1-R2 | 扩样本 + 双标 + 轻量方向映射 | 过 §6.2 提案门槛 |
| P2-合环 | R1+R2+R3 串接跑通 shadow，进 `review_queue.jsonl` | 45 PASS + 人工批准 |
