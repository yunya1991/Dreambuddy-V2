# SPEC: 周期驱动的资产配置参考表（SAA + 有界 TAA）

> 版本：**v0.1.2**（v0.1.1 + 康波 λ 归 0 裁决，见 [AUDIT §八 D1](./docs/AUDIT-62-三线-黑子-配置-对齐评估-v0.1.md)）
> 日期：2026-12-20
> 状态：**R1/R2 已落地**（2026-12-20）：`40/scripts/asset_alloc.py` + `config/alloc_params.v2.json` + `tests/test_asset_alloc.py`（17 项）+ `schemas/allocation_plan.v1.schema.json` + `/api/cycle/allocation` + 前端「资产配额」Tab（窗口推演 / 表 A / 表 B）。产物 `allocation_plan.json` / `weights_history.json`（append-only）/ `snapshots/alloc/`。轻量复审结论待补记。
> 评审：[REVIEW-SPEC-62-周期资产配置表-v0.1.md](./docs/REVIEW-SPEC-62-周期资产配置表-v0.1.md)（Major 9 / Minor 12）
> 前置：[RESEARCH-62-周期资产配比表-可行性-v0.1.md](./docs/RESEARCH-62-周期资产配比表-可行性-v0.1.md)
> 口径前置：[SPEC-62-理论实际校正三线-v0.4.md](./SPEC-62-理论实际校正三线-v0.4.md)（v0.4.2 定稿）、[theory_contract.v1.json](./theory_contract.v1.json)（v0.7.0）
> 用户约束（原话要点）：**不涉及 11 域**；只在 3.1 前端展示参考配额；**季度**调整一次；不只康波，中短周期一并驱动

---

## 〇 · 三项待决策已落定

| # | 决策项 | 结论 | 落地点 |
|---|---|---|---|
| D1 | 主表形态 | **偏离矩阵 + 当期快照双表** | §4 表 A（14 行 × 8 类）/ §8 表 B（8 行当期） |
| D2 | 大宗商品 | **补 4pp**（区间 3–5pp 取中值） | §3.2 挪仓来源（US_SEC −2 / CASH −2） |
| D3 | TMF | **换成非杠杆长债 TLT 5%** | §3.2 载体替换 + §12 风险 R4 |

> 术语纠正：本文不使用"最优配额"。传统配置理论里不存在无条件最优——只有"给定目标函数与约束下的最优"。本表的目标函数**不可观测**（康波仅 2 轮样本），故只宣称 **「规则化的参考偏离」**（method=`saa_plus_bounded_taa`）。

## 〇.1 v0.1.1 修订摘要（对应评审 P0/P1/P2）

| 评审项 | 修订 |
|---|---|
| M1/M6 预算中性口径 | 补 `rel_delta`、增相对变动上限 0.50、明文声明"中性 = 绝对 pp" |
| M2 硬顶不可达 | 活跃硬顶由 8pp 改为 **5pp**；8pp 降级为"代码不变量断言" |
| M3 影子期功效 | 判据拆为**运行性（4 季度可判）**与**性能（≥12 季度 + bootstrap CI）** |
| M4 基钦 λ | 补处置路径：12 季度未检出差异则 λ 归零 |
| M5 美林代理口径 | 产物加 `quadrant_method="indpro_cpi_proxy"`，证据标 `proxy=true` |
| E1 幂等键 | 去掉 `data_cutoff`；新增季度输入快照 `snapshots/alloc/{quarter}.json` |
| E2 history 语义 | 改 **append-only + 读取取最后一条 `seq`**，冲突记 `history_conflict` |
| E3 clamp 迭代 | 固定 3 次迭代流水线，不收敛则**不出 target** |
| E4 浮点 hash | 权重 `round(4)` 后入 hash |
| E5 相关性窗口 | 固定 `3y_weekly` |
| E6 Tab 改动点 | 写明 4 处改动 |
| E7 matrix 字段 | 补进 schema + AC |
| E8 降级路径 | 美林缺→重归一化；两层缺→fail-closed |
| C1 证据命名 | `prior_level: P1/P2/P3` + `literature_evidence: A/B/C`，停用 D |
| C2 签署闸门 | 新增 `acknowledged_by/at`，未签署显示"未签署参考值" |
| C3 phase_prior | 补"不构成"的论证 |
| C4 契约定向 | 新增 AC-A15/A16 |
| C5 算例 | 标「示例，非当期」并禁止进产物 |
| C6 二手引用 | 补原始出处 |
| **D1 康波裁决（2026-12-20 用户确认）** | 康波 λ 0.15 → **0（不计权，仅作文本背景）**；计权三层重归一化为 美林 **0.47** / 朱格拉 **0.29** / 基钦 **0.24**；矩阵康波 4 行保留但标「背景参考·不计权」（理由：契约 `allowed` 只有 `background_label`，用康波相位算权重属字面越权，见 AUDIT P0-5） |

---

## 一 · 目标与非目标

### 1.1 目标

1. 把用户现有 14 个持仓归并为 **8 个资产大类**，给出**战略基准 SAA**（锚，季度不动）。
2. 用四层周期信号（康波 / 美林 / 朱格拉 / 基钦）驱动**有界战术偏离 TAA**，按**季度**检视、**带宽**触发。
3. 在 3.1 前端以两张只读表呈现：**表 A 偏离矩阵**（规则透明度）+ **表 B 当期快照**（当期结论）。
4. 全过程可审计、可复现、可回滚：产物哈希 + 历史权重 append-only 存档 + 幂等键。

### 1.2 非目标（硬禁止）

- ❌ 接 11 域 / 生成任何交易指令 / 触及 `polling_trader`；
- ❌ 修改 `theory_contract.v1.json` 的 `allowed` / `forbidden`（康波仍 `background_label`）；
- ❌ 写入 `macro_constraint.caps`；不产 `direction`；不出价格目标；不送 42/43/50；
- ❌ 前端做统计重算（只渲染产物字段）；
- ❌ 宣称"最优""跑赢基准"（性能判据未完成前不成立）；
- ❌ 用 7 日频率更新权重（相位在 7 日内只走约 1°，见 RESEARCH §1.3）。

---

## 二 · 调研结论与骨架选型

### 2.1 五条可用的硬结论（来源编号见 §14）

| # | 结论 | 对我们的含义 | 来源 |
|---|---|---|---|
| C1 | **政策配置解释了约 90% 的时序收益波动**、约 40% 的跨基金差异、约 100% 的收益水平 | SAA 是主承重结构，TAA 只能是"边际修正"——论证"锚重、偏轻" | [S2] |
| C2 | 常比例再平衡本身产生 **diversification return**（组合几何收益 > 成分几何收益加权） | 带宽再平衡不是"纠错"，而是**正收益来源**；不必追求零偏离 | [S3] |
| C3 | 阈值（threshold）再平衡优于日历（calendar）再平衡；Vanguard 采用 **200bps 触发 / 175bps 目的地**；另一白皮书结论是"年/半年监测 + 5% 阈值" | 直接给出带宽：**触发 5pp、目的地 3pp** | [S4][S5] |
| C4 | 14 个"优化"模型在 7 个数据集上**无一致优于 1/N**；25 资产要让样本 MVO 稳定胜出需约 **3000 个月** | 放弃"全样本优化求权重"，改**规则化先验 + 有界偏离**；这是我们敢把数值标 P1 的理由 | [S6] |
| C5 | 估值/择时倾斜**样本内**强、**样本外**弱：CAPE 择时策略 Sharpe 0.37 vs 买入持有 0.38，主因是**长期平均仓位仅 89%** | 战术偏离必须**预算中性**（跨类净和 ≈ 0），否则长期因"平均暴露不足"输给静态 SAA | [S7] |

### 2.2 骨架选型：为什么是「SAA + 有界 TAA + 阈值再平衡」

| 候选方法 | 解决什么 | 为什么不做主骨架 | 我们借用什么 |
|---|---|---|---|
| 均值方差 MVO（Markowitz 1952） | 给定 μ/σ 求有效前沿 | 期望收益估计误差主导，权重极端不稳定（C4） | "风险—收益权衡"的表述语言 |
| Black-Litterman（1992）[S8] | 市场均衡做先验、观点做贝叶斯修正 | 需要"观点 + 置信度矩阵"；康波相位**不可检验**，给不出合法置信度 | **"先验 + 偏离"结构**——SAA 是均衡先验，TAA 是观点 |
| 风险平价 / ERC（Qian 2005）[S9] | 风险预算均摊，降低对 μ 依赖 | 会超配债券与低波资产，与既有持仓和"周期驱动"冲突；股债相关性反转时失效 | 单类上下限的**风险预算思维**（CRYPTO ≤20%、CASH ≥8%） |
| HRP（López de Prado 2016）[S10] | 免协方差求逆、抗病态 | 输出"风险分散权重"，**不含周期信息** | 校验 US_EQ/US_SEC 是否伪分散 |
| 纯美林时钟轮动 | 四象限 → 四类资产 | 中国场景多项实证失效（[S12][S13]）；单信号、无带宽、高换手 | 作为 λ 最高的一层信号（0.47） |
| **SAA + 有界 TAA + 阈值再平衡**（本方案） | 锚稳定 + 边际修正 + 交易纪律 | — | — |

**一句话**：本方案 = **Ibbotson-Kaplan 的政策组合（C1）+ Booth-Fama 的再平衡收益（C2）+ Vanguard 的阈值纪律（C3）+ AQR 的预算中性约束（C5）+ 四周期信号做偏离来源**。

### 2.3 信号层证据强度（决定 λ）

| 层 | 当期可观测性 | 样本轮数 | 独立证据 | λ | 备注 |
|---|---|---|---|---|---|
| 美林象限（G×I） | 强（INDPRO/CPI 月度） | ~18 轮 | 原版成立；中国失效（[S1][S12][S13]） | **0.47** | 代理口径 `indpro_cpi_proxy`，标 `proxy=true` |
| 朱格拉（7–11y） | 中（CF 带通 + 台账） | 8 | 华泰三周期实证（[S14]，卖方） | **0.29** | — |
| 基钦（3–5y） | 中（库存/销售同比） | 6 | 已有增量检验**未通过** | **0.24** | 理由为结构完整性，非统计显著（见下） |
| 康波（45–60y） | 弱（人工分期） | 2–3 | 存在性 A、相位 C，契约限定 `background_label` | **0（不计权）** | 仅作文本背景；矩阵行保留展示（见 §4） |

**基钦 λ 的处置路径（评审 M4 / D1）**：保留 0.24 不是因为它已被证明有效，而是因为删掉会让"短周期配置"缺位。若影子期 12 季度后 S0 与 S1 未检出差异，**基钦 λ 归零**并转入 `background_label`，本表退化为**两层驱动（美林 0.62 / 朱格拉 0.38）**。该条款写入产物 `degradation_schedule`，不允许事后口头调整。

> λ 是**人工先验**（`prior_level=P1`），不是拟合值。
> **康波 λ=0 的裁决理由（D1）**：① 契约 `allowed` 仅 `background_label`，用康波相位乘系数生成权重超出字面；② Solomou(1987) 明确拒绝 1850 后的康波分期，K 波实测 40–70 年、"50–60" 为事后构造；③ 仅 2–3 轮样本，任何系数都不可检验。康波保留为**文本背景与矩阵展示**，不进入计算。
> 这同时回应用户"不能十几年不动"：**驱动权全部交给可观测的短周期**（美林 18 轮 / 朱格拉 8 轮 / 基钦 6 轮）。

---

## 三 · 资产分类与 SAA（含三项决策落地）

### 3.1 大类归并（8 类）

| 大类 | 成员 | 说明 |
|---|---|---|
| `CASH` | USDT | 现金/稳定币 |
| `CRYPTO` | BTC、ETH | — |
| `GOLD` | XAUT | 代币化黄金 |
| `US_EQ` | SPY、QQQ | 美股宽基 |
| `US_SEC` | NVDA、MU、GEV、SPCX、EWJ、ANT | 美股行业/主题（含日本 ETF，按美元计价归此类） |
| `CN_EQ` | A 股股票 | — |
| `BOND` | TLT | 长久期国债（**非杠杆**） |
| `COMM` | PDBC | 大宗商品（**新增**） |

### 3.2 新 SAA 权重（D2/D3 落地）

| 大类 | 旧权重 | **新 SAA** | 变动 | 变动来源 |
|---|---|---|---|---|
| CASH | 20 | **17** | −3 | −2 → COMM，−1 → BOND |
| CRYPTO | 12 | **12** | 0 | — |
| GOLD | 12 | **12** | 0 | — |
| US_EQ | 20 | **20** | 0 | — |
| US_SEC | 23 | **21** | −2 | → COMM（ANT 4 → 2） |
| CN_EQ | 9 | **9** | 0 | — |
| BOND | 4 | **5** | +1 | TMF 4 → TLT 5（+1 来自 CASH） |
| COMM | 0 | **4** | +4 | 2 来自 US_SEC，2 来自 CASH |
| **合计** | 100 | **100** | 0 | — |

**挪仓理由**

1. **优先减 US_SEC 而非 US_EQ**：US_EQ+US_SEC 合计 43% 实为同一因子（美国科技/AI），US_SEC 内部 NVDA/MU/GEV 相关性更高；减 US_SEC 才提升真实分散（A13 校验）。
2. **CASH 20% → 17% 仍安全**：远高于 8% 流动性底线；且 C5 指出"长期低暴露是择时策略失败主因"，减现金反而降低该风险。
3. **BOND 载体替换**：TMF 为 3 倍杠杆，4% 名义 ≈ 12% 久期风险且存在波动衰减；TLT 为非杠杆 20+ 年国债，久期意图保留、衰减消除。若认为 TLT 波动过大，可换 IEF（7–10y），**只改标的映射，不改口径**。
4. **COMM 用 PDBC 而非 DBC**：PDBC 主动管理、无 K-1 报税负担；若不可交易，可用 DBC/BCI 替代，权重与口径不变。

> SAA 变更属**一次性基准重置**（R1 上线执行一次），此后 SAA 冻结；再改必须新开 `saa_version`。

---

## 四 · 表 A：战术偏离矩阵（14 行 × 8 类）

> 单元格 = 相对 SAA 的偏离（pp）。**本仓先验（`prior_level=P1`），非拟合、非回测结果**；单层上限 ±4pp；行内和不为 0 由 §5.1 投影处理。
> **康波 4 行为「背景参考·不计权」（D1）**：保留完整信息供阅读，但 λ=0，不进入任何计算；前端将其整组置灰并加「不计权」徽标。
> **注意**：pp 值不等于相对变动。COMM 的 +3pp 相对于 4% 的 SAA 是 +75%，故 §5.1 另设相对上限 50%。

| 周期态 | CASH | CRYPTO | GOLD | US_EQ | US_SEC | CN_EQ | BOND | COMM |
|---|---|---|---|---|---|---|---|---|
| 康波·繁荣（技术扩散） | −2 | +2 | −2 | +3 | +3 | +1 | −2 | +1 |
| 康波·衰退（债务爆发） | +3 | −3 | +3 | −3 | −3 | −1 | +1 | 0 |
| 康波·萧条（通缩出清） | +2 | −2 | +3 | −2 | −3 | −2 | +4 | −1 |
| 康波·回升（创新萌芽） | −2 | +2 | 0 | +2 | +2 | +1 | −3 | +3 |
| 美林·复苏（↑G↓I） | −2 | +3 | −1 | +3 | +3 | +1 | −2 | +1 |
| 美林·过热（↑G↑I） | −1 | +2 | +2 | +1 | +1 | +1 | −2 | +3 |
| 美林·滞胀（↓G↑I） | +2 | −2 | +3 | −3 | −3 | −1 | −1 | +3 |
| 美林·衰退/再通胀（↓G↓I） | +1 | −2 | +1 | −2 | −2 | −1 | +4 | −2 |
| 朱格拉·扩张 | −1 | +2 | −1 | +2 | +2 | +1 | −1 | +1 |
| 朱格拉·收缩 | +2 | −2 | +1 | −2 | −2 | −1 | +2 | −1 |
| 基钦·被动去库 | −2 | +3 | −1 | +2 | +2 | +1 | −1 | +2 |
| 基钦·主动补库 | −1 | +2 | 0 | +2 | +2 | +1 | −1 | +2 |
| 基钦·被动补库 | +1 | −1 | +1 | 0 | −1 | 0 | +1 | 0 |
| 基钦·主动去库 | +3 | −3 | +1 | −3 | −3 | −1 | +2 | −2 |

**命名对齐（写进前端图例）**

- 美林原版四阶段英文为 **Reflation / Recovery / Overheat / Stagflation**，中文常译 **衰退（再通胀）/ 复苏 / 过热 / 滞胀**；资产映射 **债券 / 股票 / 商品 / 现金**（[S1]）。
- 康波四阶段（繁荣/衰退/萧条/回升）是**长波背景**，与美林象限**不是同一维度**，是"背景 × 当期"叠加（RESEARCH §1.1）。
- 基钦四态按"库存 × 需求"两维：被动去库 / 主动补库 / 被动补库 / 主动去库。

---

## 五 · 合成算法与边界

### 5.1 合成流水线（固定 3 次迭代，评审 E3 修订）

```
cap      = 5.0        # 活跃硬顶（pp，相对 SAA）
rel_cap  = 0.50       # 相对变动上限 |δ| / SAA
invariant= 8.0        # 代码不变量（防御性断言，不可达属正常）

Δ = Σ_k λ_k · r_k                      # k ∈ {merrill, juglar, kitchin}；康波 λ=0 不进入
prev = +∞
for i in 1..3:
    Δ = Δ − mean(Δ)                    # ① 加性零和（绝对 pp 口径）
    Δ = clamp(Δ, −cap, +cap)           # ② 绝对硬顶
    over = |Δ / SAA| > rel_cap
    Δ[over] = sign(Δ) · rel_cap · SAA[over]   # ③ 相对上限
    if max|Δ − prev| < 1e-9: break
    prev = Δ
if i == 3 且未收敛: degraded = "clamp_no_converge"，**不出 target**（只展示 raw）

taa_neutral = Δ                        # Σ ≈ 0（容差 1e-9），AC-A3 断言对象
w = SAA + Δ
w = clip(w, 0, ∞)
scale = 100 / Σw
target = w · scale                     # 归一化到 100%
deltas = target − SAA                  # 最终生效偏离（Σ 可能 ±0.05，因归一化）
assert max|deltas| ≤ invariant         # AC-A4
rel_delta = deltas / SAA
```

- **中性口径声明**：①的零和是**绝对百分点**中性，**不是**相对权重/风险预算中性。为覆盖后者的缺口，才有③的相对上限。这是本版最重要的口径修订（评审 M1）。
- `clamped` = 被②截断的类；`clamped_rel` = 被③截断的类；两者均写入产物并在表 B 标注。
- `scale_factor` 偏离 1 超过 0.5% → `degraded="renorm_heavy"`。

### 5.2 硬约束

| 约束 | 值 | 性质 | 理由 |
|---|---|---|---|
| 活跃偏离硬顶 | **±5pp** | 可配（`cap`） | 与"单层 4pp + 均值修正 1pp"匹配，**可达**（原 8pp 不可达，评审 M2） |
| 代码不变量 | ±8pp | 不可配（断言） | 防未来矩阵改大后失控；触发即 `assert` 失败 |
| 相对变动上限 | 50% | 可配（`rel_cap`） | 防小权重类被信号放大成主要风险源 |
| CRYPTO 上限 | 20% | 不可配 | 波动率约为股票 3–4 倍 |
| CASH 下限 | 8% | 不可配 | 流动性与保证金底线 |
| 单类下限 | 0% | 不可配 | 不做空 |
| 矩阵单元格 | ±4pp | 不可配 | 单层信号不得主导 |

### 5.3 当期算例（**示例，非当期**；评审 C5 / D1 后重算）

当期真实相位（读 `40/theory_cycle.json`）：康波 `depression`（**不计权**）、朱格拉 `contraction`、基钦 `active_restock`；美林象限由 `40/runtime/merrill_dual_run_*.json` 提供。下表**假设**美林=滞胀，仅用于演示算法，**不得写入产物、不得作为前端默认值**（AC-A17）。

计权 λ：美林 0.47 / 朱格拉 0.29 / 基钦 0.24（Σ=1）；康波 0。

| 类 | ΣλΔ（raw） | Δ̃（投影） | SAA | target | rel_delta |
|---|---|---|---|---|---|
| CASH | +1.28 | +1.30 | 17 | 18.30 | +7.6% |
| CRYPTO | −1.04 | −1.02 | 12 | 10.98 | −8.5% |
| GOLD | +1.70 | +1.72 | 12 | 13.72 | +14.3% |
| US_EQ | −1.51 | −1.49 | 20 | 18.51 | −7.5% |
| US_SEC | −1.51 | −1.49 | 21 | 19.51 | −7.1% |
| CN_EQ | −0.52 | −0.50 | 9 | 8.50 | −5.6% |
| BOND | −0.13 | −0.11 | 5 | 4.89 | −2.3% |
| COMM | +1.60 | +1.62 | 4 | 5.62 | +40.4% |
| Σ | −0.13 | ≈0 | 100 | 100.00 | — |

**读法**：全部单类偏离 < 5pp、相对变动 < 50% → **带宽未触发**，本期只展示、不调仓。相位变化 ≠ 必须动手。

**与 D1 前（康波 0.15）的差异**：`BOND` 由 **+0.54pp 变为 −0.11pp**——康波萧条行原本给长债 +4，康波退出后债券不再被"通缩出清"叙事推高。这证明康波权重确在实质影响配置，而非"只占 15% 无所谓"。

---

## 六 · 再平衡与带宽（no-trade region）

### 6.1 三层带宽

| 层 | 定义 | 阈值 | 动作 |
|---|---|---|---|
| L1 触发展示 | `abs(target − SAA)` | **≥ 5pp** | 前端标「本期触发战术调整」；否则「带宽内，维持」 |
| L2 战术硬顶 | `abs(target − SAA)` | **≥ 5pp**（八类同时受相对 50% 约束） | 迭代流水线截断，记 `clamped` / `clamped_rel` |
| L3 组合再平衡（可选） | `abs(w_live − target)` | **≥ 5pp** | 提示再平衡，目的地 **±3pp**（不回 0，降低换手） |

> L1 与 L2 阈值同为 5pp 是刻意的：**触发即截断**，避免"显示已触发但数值未受限"的不一致。区别在 L1 是展示状态、L2 是数值约束。

### 6.2 节拍与换手

- **检视节拍**：季度，固定 3/6/9/12 月最后一个交易日（`as_of_quarter` 形如 `2026-Q4`）；
- **不接受实时时钟**：`--as-of` 必须显式传入；
- **输入冻结**：以该季度末最后一个交易日的 40 产物为准，摘要写入 `snapshots/alloc/{as_of_quarter}.json`（评审 E1）；
- **换手上限**：滚动 12 个月双边换手 **> 20%/年** → `turnover.alarm=true`，建议冻结一个季度（`frozen_by_turnover`）；
- **禁止**在季度之间因新闻/情绪重算权重。

---

## 七 · 产物 schema

### 7.1 为什么独立文件

`theory_cycle.json` 由 P1b 引擎**每日**重跑，且 `/api/cycle/theory` 采用白名单字段透传（[route.ts](../3.1-FRONTEND/src/app/api/cycle/theory/route.ts) 的 `pickLayer`）。配额是**季度**产物，混入会导致：①每日重跑覆盖季度结论；②必须改既有 route 白名单。

**结论**：新增独立产物 `40-周期神经网络系统/allocation_plan.json` + 新路由 `/api/cycle/allocation`，对现有契约**零影响**。

### 7.2 `allocation_plan.json`

```json
{
  "schema": "allocation_plan.v1",
  "generated_at": "2026-12-20T10:00:00+00:00",
  "as_of_quarter": "2026-Q4",
  "params_version": "alloc_params.v2",
  "saa_version": "saa.v2",
  "method": "saa_plus_bounded_taa",
  "prior_level": "P1",
  "literature_evidence": "B",
  "acknowledged_by": null,
  "acknowledged_at": null,
  "disclaimer": "参考配额，非投资建议；SAA=战略基准，TAA=有界战术偏离；数值为先验规则（P1，未检验），非最优解",
  "direction": null,
  "source": {
    "theory_cycle": { "path": "40-周期神经网络系统/theory_cycle.json", "generated_at": "...", "contract_version": "0.7.0" },
    "merrill": {
      "path": "40-周期神经网络系统/runtime/merrill_dual_run_2026-12.json",
      "quadrant": "stagflation",
      "quadrant_method": "indpro_cpi_proxy",
      "proxy": true,
      "dual_run_agree": true
    },
    "snapshot": "40-周期神经网络系统/snapshots/alloc/2026-Q4.json"
  },
  "phases": [
    { "cycle": "kondratieff", "phase": "depression",      "lambda": 0.0,  "counts_weight": false, "literature_evidence": "C", "row_index": 2 },
    { "cycle": "merrill",     "phase": "stagflation",     "lambda": 0.47, "counts_weight": true,  "literature_evidence": "B", "row_index": 6 },
    { "cycle": "juglar",      "phase": "contraction",     "lambda": 0.29, "counts_weight": true,  "literature_evidence": "B", "row_index": 9 },
    { "cycle": "kitchin",     "phase": "active_restock",  "lambda": 0.24, "counts_weight": true,  "literature_evidence": "B", "row_index": 11 }
  ],
  "matrix": {
    "cell_cap": 4,
    "rows": [
      { "key": "kondratieff.prosperity", "group": "kondratieff", "name": "康波·繁荣",
        "delta": { "CASH": -2, "CRYPTO": 2, "GOLD": -2, "US_EQ": 3, "US_SEC": 3, "CN_EQ": 1, "BOND": -2, "COMM": 1 } }
    ]
  },
  "saa":    { "CASH": 17, "CRYPTO": 12, "GOLD": 12, "US_EQ": 20, "US_SEC": 21, "CN_EQ": 9, "BOND": 5, "COMM": 4 },
  "taa_raw":{ "CASH": 1.28, "CRYPTO": -1.04, "GOLD": 1.70, "US_EQ": -1.51, "US_SEC": -1.51, "CN_EQ": -0.52, "BOND": -0.13, "COMM": 1.60 },
  "taa_neutral": { "CASH": 1.29625, "CRYPTO": -1.02375, "GOLD": 1.71625, "US_EQ": -1.49375, "US_SEC": -1.49375, "CN_EQ": -0.50375, "BOND": -0.11375, "COMM": 1.61625 },
  "target": { "CASH": 18.29625, "CRYPTO": 10.97625, "GOLD": 13.71625, "US_EQ": 18.50625, "US_SEC": 19.50625, "CN_EQ": 8.49625, "BOND": 4.88625, "COMM": 5.61625 },
  "deltas": { "CASH": 1.29625, "CRYPTO": -1.02375, "GOLD": 1.71625, "US_EQ": -1.49375, "US_SEC": -1.49375, "CN_EQ": -0.50375, "BOND": -0.11375, "COMM": 1.61625 },
  "rel_delta": { "CASH": 0.0762, "CRYPTO": -0.0853, "GOLD": 0.1430, "US_EQ": -0.0747, "US_SEC": -0.0711, "CN_EQ": -0.0560, "BOND": -0.0228, "COMM": 0.4041 },
  "constraints": {
    "cap": 5, "rel_cap": 0.5, "invariant": 8, "crypto_cap": 20, "cash_floor": 8,
    "budget_neutral": "absolute_pp", "iterations": 2,
    "clamped": [], "clamped_rel": [], "scale_factor": 1.0, "degraded": []
  },
  "band": { "trigger_pp": 5, "destination_pp": 3, "hit": [], "status": "inside_band" },
  "turnover": { "est_annual_pct": 0.0, "limit_pct": 20, "alarm": false },
  "degradation_schedule": { "kitchin_lambda_zero_if": "no_diff_after_12q", "after_kitchin": "juglar" },
  "diagnostics": { "max_abs_delta": 1.71625, "max_abs_rel_delta": 0.4041, "corr_us_eq_us_sec": null, "corr_window": "3y_weekly" },
  "run_hash": "sha256:...",
  "idempotency_key": "2026-Q4|alloc_params.v2|saa.v2"
}
```

字段语义（易混的三组）：

- `taa_raw` = Σλ·r（未投影）；`taa_neutral` = 迭代投影后（Σ=0，AC-A3 断言对象）；`deltas` = 归一化后实际生效（= target − saa）；
- `prior_level` 指**目标权重数值**的先验等级（P1＝自拟未检验）；`literature_evidence` 指**方法/文献**的等级（A/B/C）；
- `clamped` = 绝对硬顶截断；`clamped_rel` = 相对上限截断；两者可同时出现。

### 7.3 `weights_history.json`（append-only，读取取最后一条）

```json
{
  "schema": "weights_history.v1",
  "entries": [
    { "seq": 12, "as_of_quarter": "2026-Q4",
      "target": { "CASH": 18.4375, "CRYPTO": 10.8375, "GOLD": 13.9375, "US_EQ": 18.4375, "US_SEC": 19.2875, "CN_EQ": 8.2875, "BOND": 5.5375, "COMM": 5.2375 },
      "deltas": { "CASH": 1.4375, "CRYPTO": -1.1625, "GOLD": 1.9375, "US_EQ": -1.5625, "US_SEC": -1.7125, "CN_EQ": -0.7125, "BOND": 0.5375, "COMM": 1.2375 },
      "hit": [], "run_hash": "sha256:...", "params_version": "alloc_params.v2",
      "saa_version": "saa.v2", "recorded_at": "..." }
  ],
  "history_conflict": false
}
```

- **永不改写、永不删除**（评审 E2）；读取时取同 `as_of_quarter` 的最大 `seq`；
- 同季度多条且 `run_hash` 不同 → `history_conflict=true`，前端标注「本季度存在多次运行，取最后一次」；
- 只保留 target/deltas/hit/run_hash，不存中间计算，控制体积。

### 7.4 幂等与可复现（评审 E1/E4）

```
idempotency_key = f"{as_of_quarter}|{params_version}|{saa_version}"   # 不含 data_cutoff
run_hash        = sha256(canonical_json({
                    as_of_quarter, saa, taa_raw, taa_neutral, deltas, target,
                    phases, constraints(去掉 iterations/scale_factor), matrix
                  }))
```

- 所有权重 **`round(x, 4)` 后**入 hash；
- 同键重跑：`run_hash` 必须相同，`weights_history` **条目数不变**（AC-A7）；
- `data_cutoff` 只记录在 `source.theory_cycle.generated_at`，不参与幂等；输入冻结靠季度快照保证。

---

## 八 · 前端展示（3.1 只读）

### 8.1 位置与改动点

`/dashboard/cycle` 工作台新增第 5 个 Tab：**「资产配额」**（id `allocation`）。改动点（评审 E6，四处，缺一不可）：

1. `CycleWorkspace.tsx` 的 `CycleTab` 联合类型：`'overview' | 'curves' | 'evidence' | 'research' | 'allocation'`；
2. 同文件 `TABS` 数组新增一项 `{ id: 'allocation', title: '资产配额', sub: 'SAA · 有界 TAA' }`；
3. `initialTab` 的 URL 解析需接受 `?tab=allocation`；
4. `app/dashboard/cycle/page.tsx` 的 tab 透传同步。

数据源：新增 `/api/cycle/allocation`（读 `allocation_plan.json`，白名单透传，缺失时 `degraded:true` 且不返回数值）。

### 8.2 表 A：偏离矩阵（渲染一次）

| 列 | 字段 | 说明 |
|---|---|---|
| 周期态 | `matrix.rows[].name` | 14 行，按康波 4 / 美林 4 / 朱格拉 2 / 基钦 4 分组 |
| 8 类 | `matrix.rows[].delta[c]` | pp；正=暖色，负=冷色，0 中性 |
| 当期命中 | `phases[].row_index` | 命中的 4 行加左侧竖条 + 「当期」徽标 |

数值**全部由产物提供**，前端不内置矩阵副本。

### 8.3 表 B：当期快照（8 行）

| 列 | 字段 | 说明 |
|---|---|---|
| 大类 | `target` 键 | 8 行按 target 降序 |
| SAA | `saa[c]` | 锚 |
| 偏离 | `deltas[c]` | 带正负号 |
| 相对 | `rel_delta[c]` | 百分比；>50% 标红 |
| 目标 | `target[c]` | 合成结果 |
| 状态 | `band.status` / `clamped` / `clamped_rel` | 「带宽内」/「触发调整」/「受硬顶约束」/「受相对上限约束」 |
| 先验 | `prior_level` | P1/P2/P3 |

**签署状态（评审 C2，2026-12-21 修订）**：`acknowledged_by == null` 时显示「**未签署参考值 · 仅供研究，禁止照抄执行**」标签；数值精度统一为两位小数，与引擎 `cycle_forecast` M4 同口径，**不再截断为整数**——整数截断会使 8 类合计显示 101%，与引擎 100% 冲突。签署后显示「已确认参考」+ 签署人。签署文件 `config/alloc_ack.json`（人工编辑，PR 可审计）。

### 8.4 固定文案（不得改写）

- 顶部：「**参考配额，非投资建议。** SAA=战略基准（季度冻结），TAA=有界战术偏离（±5pp 硬顶，相对变动 ≤50%）。」
- 表 A 下方：「偏离值为**先验规则（P1，未检验）**，不是回测最优解；数值随 `params_version` 版本化。」
- 表 B 下方：「本期合成 = SAA + Σλ·Δ（绝对 pp 零和）。相位来源：康波/朱格拉/基钦＝62 契约口径，美林＝40 双跑（代理口径 `indpro_cpi_proxy`）。」
- 降级时：「未就绪：`{reason}`」或「美林层缺失，已按其余 λ 重归一化」，**不显示替代数值**。

---

## 九 · 门禁与验收标准（机器可判定）

| AC | 判据 | 判定方式 |
|---|---|---|
| A1 | `allocation_plan.json` 存在且通过 `schemas/allocation_plan.v1.schema.json` | `jsonschema.validate` |
| A2 | `Σ saa == 100 ± 0.01` 且 `Σ target == 100 ± 0.05` | 单测断言 |
| A3 | `Σ taa_neutral == 0 ± 1e-9`（绝对 pp 零和） | 单测断言 |
| A4 | `max abs(target − saa) ≤ cap(=5) + 0.05`（容差含归一化误差），且 `≤ invariant(=8)` | 单测断言 |
| A5 | `target.CRYPTO ≤ 20`、`target.CASH ≥ 8`、所有 `target ≥ 0` | 单测断言 |
| A6 | `Σ λ == 1 ± 1e-9` **只对计权三层**（美林/朱格拉/基钦）；康波 `lambda` 必须恒为 `0` 且 `counts_weight=false`；λ 与 `alloc_params.v2.json` 完全一致 | 单测断言 |
| A7 | 同 `idempotency_key` 重跑：`run_hash` 相同且 history 条目数不变 | 单测（跑两次比对） |
| A8 | 产物与 API 响应中 `direction` 仅为 `null` | `grep` / 断言 |
| A9 | 产物中不存在 `macro_constraint` / `caps` 键 | `grep` 断言 |
| A10 | `matrix.rows.length == 14`，每行 8 类齐全，单元格 `∈ [−4, +4]` | 单测断言 |
| A11 | `/api/cycle/allocation` 返回 200；产物缺失时 `degraded:true` 且无数值 | 集成测试 |
| A12 | `git diff theory_contract.v1.json` 为空 | CI 检查 |
| A13 | `diagnostics.corr_us_eq_us_sec` 存在（3 年周收益；数据不足则 `null` 且不算失败） | 单测 |
| A14 | 前端两表可见、数值与 API 一致（零重算）；未签署显示标签与禁止照抄提示，精度与引擎 M4 一致（两位小数） | 浏览器验收 |
| A15 | `git diff 62-周期理论研究/schemas/theory_contract.v1.schema.json` 为空 | CI 检查（评审 C4） |
| A16 | `theory_cycle.json` 的**键集**无删除（只允许新增） | 键集 diff 脚本（避免文本 diff 因每日重跑必变） |
| A17 | §5.3 算例数值不得出现在 `allocation_plan.json`（用固定 fixture 跑测试，不用算例值） | 单测（fixture 隔离） |
| A18 | `max abs(rel_delta) ≤ 0.5 + 1e-3`，或对应类在 `clamped_rel` 中 | 单测断言 |
| A19 | 迭代 3 次内收敛（`constraints.iterations ≤ 3`）且 `degraded` 不含 `clamp_no_converge` | 单测断言 |

---

## 十 · 影子期验证

### 10.1 对照组

| 组 | 定义 |
|---|---|
| **S0** | 本方案（SAA + 有界 TAA） |
| S1 | 静态 SAA（永不调）——主基准 |
| S2 | 等权（每类 12.5%） |
| S3 | 纯美林（λ_美林=1，其余 0） |

### 10.2 运行性判据（**4 个季度即可判定**，评审 M3）

```
PASS ⟺  换手 ≤ 20%/年
     且  触发次数 ∈ [0, 4]
     且  degraded 出现 ≤ 1 次，且不含 clamp_no_converge
     且  clamped_rel 出现 ≤ 1 次
     且  每季度 run_hash 可复现（同键重跑一致）
FAIL → 修工程问题后重新起算 4 季度，不进入性能评估
```

### 10.3 性能判据（**≥12 季度**，不得用 4 季度下结论）

指标：年化收益、最大回撤、年化波动、Sharpe、平均风险资产暴露。

```
对每个指标计算 (S0 − S1)，并给 block bootstrap（块长=4 季，5000 次）90% 置信区间：
  · CI 含 0        → 结论只能是「未检出差异」
  · CI 上界 < 0    → 退回 S1（静态 SAA）
  · CI 下界 > 0    → 可保留 S0，但仍不得宣称"更优"（样本仍短）
```

> 4 季度只能验证"系统跑得对"，不能验证"配置更好"。任何报告必须写明这句（RESEARCH §6 的诚实下限）。

---

## 十一 · 分期

| 阶段 | 内容 | 改动域 | 交付 | 门禁 |
|---|---|---|---|---|
| **R0** | 本 SPEC + 矩阵/λ/带宽定稿 | 62 | 文档 | 轻量复审核销 P0 九条 |
| **R1** | `scripts/asset_alloc.py` + `config/alloc_params.v2.json`（λ 0.47/0.29/0.24，康波 0）+ `test_asset_alloc.py` | 40 | 产物 + 单测 | A1–A10、A15–A19 |
| **R2** | `/api/cycle/allocation` + CycleWorkspace 第 5 Tab（两表 + 签署态 + 固定文案） | 3.1 | 页面 | A11、A14 |
| **R3** | 影子期启动，按季度记录 S0–S3 | 40 runtime | `shadow_alloc/` | 每季度落一条 history |
| **R4** | 4 季度运行性复盘（§10.2） | 62 | 复盘报告 | PASS 才继续 |
| **R5** | 12 季度性能复盘（§10.3） | 62 | 复盘报告 | 按 CI 决策保留/退回 |
| **R6** | （仅用户另行决策）接执行 —— 需先改契约 `forbidden` | 11 | — | **本轮不做** |

依赖顺序：R0 → R1 → R2 → R3 → R4 → R5。

---

## 十二 · 风险

| # | 风险 | 处置 |
|---|---|---|
| R1 | 被读成投资建议 | 固定文案 + 未签署态（标签+禁止照抄）+ `prior_level=P1` |
| R2 | 康波 λ=0 被质疑"那还要它干嘛" | 回答：康波的价值是**叙事与矩阵展示**，不是数值驱动；这与 Solomou(1987) 否定分期、仅 2 轮样本的实证状态一致。若日后出现可检验的长波观测，再走契约变更（`reviewed_by` 签署） |
| R3 | 矩阵数值无出处 | 全域 `P1`；`params_version` 版本化；12 季度后按 S1 对照决策 |
| R4 | TLT 波动大（2022 年 −31%） | 可换 IEF（只改标的映射）；5pp 硬顶限制放大 |
| R5 | 商品 4% 对冲效力弱 | 接受定位为"表达康波回升主张 + 提升分散"，非对冲工具；无贡献则降回 0 |
| R6 | 季度换手成本 | 5pp 触发 + 3pp 目的地 + 20%/年告警 + 冻结机制 |
| R7 | 美林在中国失效（[S12][S13]） | 美林占 0.47 且 CN_EQ 单列；S3 即"纯美林"对照，用数据说话 |
| R8 | 伪分散（US_EQ+US_SEC 41%） | 已降至 41%；A13 记录相关性；后续可考虑 EWJ 单列 |
| R9 | 数据滞后（INDPRO 月度修订） | 季度快照冻结输入；只读截至上季末数据 |
| R10 | **小权重类被信号放大** | `rel_cap=50%` + `clamped_rel` + 表 B 标红（评审 M1/M6） |
| R11 | **数学上"中性 ≠ 风险中性"** | 明文声明绝对 pp 口径；不宣称风险预算中性（评审 M1） |
| R12 | **手动照抄 = 事实执行** | 签署闸门 + 未签署标识与禁止照抄提示 + 与引擎同精度（评审 C2） |

---

## 十三 · 合规红线

| 项 | 状态 |
|---|---|
| 数据流 | 62 定口径 → 40 计算 → 3.1 只读 ✅ |
| 11 域 | **不接**，不生成任何交易指令 ✅ |
| 康波 `compute_policy` | 不改：仍 `allowed=[background_label]`，`forbidden` 四项不变 ✅ |
| 是否构成 `modulator` | **否**：无执行端点、无下游消费方 ✅ |
| **是否构成 `phase_prior` / 越权（C3 / D1）** | **否，且不参与计算**：康波 λ=0，只出现在矩阵展示与文字背景，所谓"相位作为先验输入"在数值上不可能发生。相比 v0.1.1 的"展示层映射"辩护，本版是**结构性排除** ✅ |
| `macro_constraint.caps` | 不写 ✅ |
| `direction` | 恒 `null`（产物显式声明）✅ |
| 价格目标 | 不产 ✅ |
| 42/43/50 域 | 不送 ✅ |
| 事件真实性 | 全部数值来自产物，前端零重算 ✅ |

---

## 十四 · 参考文献

| # | 文献 | 借用点 | 证据 | 备注 |
|---|---|---|---|---|
| S1 | [The Investment Clock（Merrill Lynch, 2004-11-10，镜像 PDF）](https://ks3-cn-beijing.ksyun.com/attachment/114caaf9991619a15e81a0a4b590837f) | 四阶段定义与「债券/股票/商品/现金」映射 | B | 镜像；原始为 Merrill Lynch 研究报告 |
| S2 | [Does Asset Allocation Policy Explain 40, 90, or 100 Percent of Performance?（Ibbotson & Kaplan, FAJ 2000）](https://www.cfainstitute.org/en/research/financial-analysts-journal/2000/does-asset-allocation-policy-explain-40-90-or-100-percent-of-performance) | SAA 是主承重结构（C1） | A | — |
| S3 | [Diversification Returns and Asset Contributions（Booth & Fama, FAJ 1992）](https://rpc.cfainstitute.org/en/research/financial-analysts-journal/1992/faj-v48-n3-26) | 再平衡产生分散化收益（C2） | A | — |
| S4 | [Best practices for portfolio rebalancing（Vanguard）](https://www.vanguard.ca/documents/best-practices-for-portfolio-rebalancing.pdf) | "年/半年监测 + 5% 阈值"；无最优频率 | A | — |
| S5 | [The rebalancing edge（Vanguard, 2024-12）](https://corporate.vanguard.com/content/dam/corp/research/pdf/the_rebalancing_edge_optimizing_target_date_fund_rebalancing_through_threshold_based_strategies.pdf) | 200bps 触发 / 175bps 目的地 | A | — |
| S6 | [Optimal Versus Naive Diversification（DeMiguel, Garlappi & Uppal, RFS 2009）](https://www.pipelinephysics.com/DiscussionGroup/Papers/Applications/DeMiguel%20et%20al%202009.pdf) | 优化难稳定胜 1/N；25 资产 ≈3000 月 | A | — |
| S7 | [Market Timing: Sin a Little（AQR）](https://lcpaymentsolutions.com/-/media/AQR/Documents/Insights/White-Papers/Market%20Timing%20Sin%20a%20Little.pdf) | CAPE 择时样本外 Sharpe 不改善（C5） | B | 镜像；原始为 AQR 白皮书（Asness, Ilmanen, Israel, Moskowitz） |
| S8 | [Global Portfolio Optimization（Black & Litterman, FAJ 1992）](https://www.cfainstitute.org/en/research/financial-analysts-journal/1992/faj-v48-n5-28) | "均衡先验 + 观点修正"结构 | A | — |
| S9 | [Risk Parity Portfolios（Qian 2005）](https://onlinelibrary.wiley.com/doi/10.1002/9781118477144.ch11) | 风险预算思维 | C | **二手引用**（Wiley 章节转引）；原文为 Panagora 白皮书 |
| S10 | [Building Diversified Portfolios that Outperform Out of Sample（López de Prado, JPM 2016）](https://www.pm-research.com/content/iijpormgmt/42/4/59) | HRP 免求逆；校验伪分散 | B | — |
| S11 | [Multiple Risky Assets, Transaction Costs and Return Predictability](https://pages.stern.nyu.edu/~alynch/pdfs/MultiMain03.pdf) + [含 Davis–Norman 回顾的论文](https://arxiv.org/pdf/1409.3394.pdf) | no-trade region | B | 二手；原始为 Davis & Norman (1990), *Mathematics of Operations Research* |
| S12 | [美林时钟在我国市场应用情况如何（东方财富）](https://fund.eastmoney.com/a/202305292734593095.html) | 中国场景失效原因 | C | 实务 |
| S13 | [The Feasibility Study of ML Investment Clock in China（ASSAH 2021）](https://webofproceedings.org/proceedings_series/ESSP/ASSAH%202021/DAS25146.pdf) | 中国实证：顺序不严格成立 | C | 会议论文 |
| S14 | [周期理论与机器学习资产收益预测（华泰金工）](https://crm.htsc.com.cn/doc/2018/10750101/9bd1afd0-c138-4da5-9d3c-1fa8b47bcbf4.pdf) | 42/100/200 月共同周期 | C | 卖方研究 |
| S15 | [How Regimes Affect Asset Allocation（Ang & Bekaert, FAJ 2004 / NBER w10080）](http://www.nber.org/papers/w10080.pdf) | regime 模型在可切换到无风险资产时有价值 | B | — |
| S16 | [Global Tactical Asset Allocation（Harvey 等，Duke 讲义）](https://people.duke.edu/~charvey/Teaching/CDROM_BA453_2003/Other_Harvey_Papers/P71_Global_asset_allocation.pdf) | SAA（约 5 年）/ TAA 分层定义 | B | — |
| S17 | [Total Portfolio Approach: A Critical Literature Review（CFA Institute, 2026）](https://rpc.cfainstitute.org/sites/default/files/docs/research-reports/tpa-lit-review_rf_2026_online-1.pdf) | 从 MVO 到状态依赖配置的脉络 | B | — |

> 未采用：Markowitz 1952 原文（经典结论经 S6/S17 转述）、Shiller CAPE 原始论文（"可预测长期收益"已被 S7 的样本外证据限定）。

---

## 十五 · 已知弱点（作者自陈）

1. **矩阵数值无统计依据**：112 个单元格全是人工先验（P1），只受"方向符合周期常识 + 单层 ±4pp + 相对 50%"约束。这是最大弱点。
2. **λ 不可检验**：0.47 / 0.29 / 0.24 的分配是判断不是估计；基钦 0.24 与"增量检验未通过"仍存在张力，只靠 `degradation_schedule` 兜底。康波归 0 弱化了但未消除"权重无统计依据"这个根本问题。
3. **相位转换时点滞后**：台账需连续 K=3 稳定才写入，配置会滞后于拐点。是否在相位 `pending` 时用半权重过渡，仍待定（本版未引入，避免增加复杂度）。
4. **L3 只能人工**：不接 11 域 ⇒ `holdings.json` 的维护责任与频率需人工保证。
5. **中性口径仍是绝对 pp**：若要真正的风险预算中性，需要引入各资产波动率估计，这会把"不可检验"问题从收益层扩散到风险层，本版有意不做。

---

## 十六 · 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-20 | 初稿：三项已决策（双表 / 补商品 4pp / TMF→TLT）；传统方法调研与骨架取舍（17 条来源）；SAA 重置 8 类；预算中性投影；带宽 5pp/3pp/8pp；独立产物 + AC-A1–A14；影子期 S0–S3；R0–R5 |
| **v0.1.1** | **2026-12-20** | **按三轮评审全量修订**：①加 `rel_delta` 与相对上限 50%（M1/M6）；②活跃硬顶 8pp→**5pp**，8pp 降为不变量（M2）；③影子期判据拆运行性/性能，性能需 ≥12 季度 + bootstrap CI（M3）；④补基钦 λ 归零条款（M4）；⑤美林标 `indpro_cpi_proxy`/`proxy`（M5）；⑥幂等键去 `data_cutoff` + 季度快照（E1）；⑦history 改 append-only 取最后一条 + `history_conflict`（E2）；⑧clamp 固定 3 次迭代、不收敛不出 target（E3）；⑨权重 round(4) 入 hash（E4）；⑩相关性窗口 `3y_weekly`（E5）；⑪写明 Tab 四处改动（E6）；⑫`matrix` 补进 schema（E7）；⑬输入缺失降级（E8）；⑭证据等级改 `prior_level P1/P2/P3` + `literature_evidence A/B/C`，停用 D（C1）；⑮签署闸门 `acknowledged_by/at`（C2）；⑯补 `phase_prior` 不构成论证（C3）；⑰新增 AC-A15–A19（C4）；⑱算例标「示例，非当期」+ AC-A17（C5）；⑲二手/镜像引用补原始出处（C6） |
| **v0.1.2** | **2026-12-20** | **D1 裁决落地**：康波 λ 0.15→**0**（不计权，仅文本背景与矩阵展示）；计权三层重归一化 美林 0.47 / 朱格拉 0.29 / 基钦 0.24；§4 康波 4 行标「背景参考·不计权」；§5.1 公式限定 `k ∈ {merrill, juglar, kitchin}`；§5.3 算例重算（**BOND 由 +0.54 → −0.11**，证明康波确在影响配置）；schema `phases` 增 `counts_weight`；AC-A6 改为只对计权三层且康波 λ 恒 0；降级优先级 基钦→朱格拉；合规论证由"展示层映射"升级为"结构性排除"；`params_version` → `alloc_params.v2`；风险 R2 改写 |
