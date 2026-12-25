# SPEC-65 · 监督目标改为跨资产复合 v0.1

**状态**：待评审（SPEC + 三图）　**日期**：2026-12-25　**域**：65 标注系统工程（消费 64 契约、18/19 数据）

---

## 1. 背景与问题（为什么必须改）

100 条校准实测（[AUDIT-65-千问loop校准-20261225.md](./AUDIT-65-千问loop校准-20261225.md)）：

| 裁决口径 | 命中率 | 无条件基线 | 提升 |
|---|---|---|---|
| crypto 单资产 `forward_return_24h` | 0.442 | 0.450 | −0.008 |
| 风险复合 `risk_on`（6 资产等权） | 0.558 | 0.524 | **+0.034** |
| `TLT` 单资产 | 0.568 | 0.518 | **+0.051** |
| crypto 与风险复合方向分歧率 | 29/76 = **38.2%** | — | — |

三条事实：

1. **单资产标签把正确推理判成错误**：38.2% 的样本里 crypto 与跨资产复合方向相反，宏观传导被币价自身 beta 淹没；
2. **宏观传导在久期资产上成立**：TLT 单独达 +0.051，超过"有信号"阈值；
3. **LLM 不能替代标签**：4B 在 crypto 上 lift −0.008，换更大模型不解决（根因是叙事-收益关系，不是模型能力）。

因此监督目标应从「crypto 单资产 24h 方向」改为「**跨资产复合 24h 收益**」，并且该目标**由市场结果派生**，不由 LLM 或人工主观判定。

## 2. 目标与非目标

**目标**

1. 训练集主监督目标改为跨资产复合收益（连续值回归 + 派生三分类）；
2. `direction` 从「人工必标的主观预期」降级为「由 target 符号派生的客观标签」；
3. 人工标注工作量重新分配：不再逐条判方向，转为 `event_type` / `impact` / `rationale` 的抽检；
4. 58 → 全流程可机器复算，任一 target 可由「原始日线 + 口径参数」重放得到。

**非目标（本次不动）**

- 不改 29 域交易决策与下单链路；
- 不改 64 标签 schema-of-schema（`label_schema.v1.json` 结构不变，只升实例文件版本）；
- 不改 DPO / 自进化案例库；
- 不做实时推理改造（仍离线批处理）。

## 3. 口径定义（本 SPEC 的唯一事实源，代码以此为准）

### 3.1 资产篮子与符号映射

| 资产 | 语义 | 计入 `risk_on` | 计入 `macro` | 方向符号 `SIGN_MAP` |
|---|---|---|---|---|
| SPY | 美股大盘 | ✅ | ✅ | +1 |
| QQQ | 美股成长（利率敏感） | ✅ | — | +1 |
| IWM | 美股小盘（风险偏好） | ✅ | — | +1 |
| HYG | 高收益债（信用） | ✅ | — | +1 |
| TLT | 长久期美债（久期） | — | ✅ | +1 |
| GLD | 黄金（实际利率/避险） | — | ✅ | +1 |
| UUP | 美元指数 | — | ✅ | **−1**（利率平价，与风险资产反向） |
| USO | 原油 | — | — | **0**（供需主导，无稳定符号，不计分） |
| BTC-USD | 比特币 | ✅ | — | +1 |
| ETH-USD | 以太坊 | ✅ | — | +1 |

共 10 个标的；`risk_on` 6 成员等权，`macro` 4 成员先按符号归一再等权。

### 3.2 窗口规则（按事件真实发布时间，禁止固定 T0/T1）

- 事件 `ts` 转美东时间：`< 16:00` → **T0**（当日收盘 / 前一交易日收盘）；`≥ 16:00` → **T1**（次日收盘 / 当日收盘）。
- 事件日非交易日时，锚点取「≤ 事件日的最后一个交易日」。
- 实测主窗口分布 T0 85 / T1 15；`ts` **只用于窗口对齐，绝不进 prompt**。

### 3.3 缺失处理（不插值、不填 0）

- 复合成员缺失时用**可得成员**等权；`risk_on` 有效成员 < 4 或 `macro` < 3 → 该事件 `target_*` 记 `null`；
- `target_*` 为 null 的样本 **不进入训练集**，计入覆盖率缺口并在 manifest 记录；
- 缺失率 > 2% 触发门禁失败（不许静默降级）。

### 3.4 标签派生

```text
target_risk_on_24h = 等权均值(SPY, QQQ, IWM, HYG, BTC-USD, ETH-USD)   # ratio
target_macro_24h   = 等权均值(SPY, TLT, GLD, -UUP)                     # ratio
direction          = positive 若 target_risk_on_24h >  τ
                     negative 若 target_risk_on_24h < -τ
                     neutral  否则
```

`τ` 标定规则（防主观拍数）：在 train 桶上取 `|target_risk_on_24h|` 的 40 分位为候选 τ，并约束 `neutral` 占比 ∈ [20%, 40%]；不可达时取 `τ = 0.001`（0.1%）。τ 写入契约 `units` 与 manifest，**训练与评测必须同 τ**。

### 3.5 作用对象分派（决定"要不要跨资产"）

**不是所有事件都该跨资产**，按作用对象分派（用户 2026-12-25 确认）：

| 类型 | 判据 | 断言要求 | 例子 |
|---|---|---|---|
| 宏观型 | 主体为央行/统计口径/财政 | **必须**至少 2 条断言落在宏观资产（TLT/UUP/SPY/QQQ/GLD） | 加息降息、非农、CPI、FOMC、财政赤字 |
| 单类别型 | 只作用于某一资产类别 | **只**写该类别资产（BTC-USD/ETH-USD），禁止硬套宏观资产 | 量子计算威胁比特币、交易所被黑、某链协议漏洞 |
| 判不准 | 上述都不明确 | 按单类别型处理（宁少不乱） | — |

为什么必须分派：把「量子攻击比特币」硬套成"利空 TLT"会产生**看似可验证、实则无意义**的断言，
拉低兑现率并污染语料；反之把非农只写 crypto 又退化成单资产裁决。两类都违反验证目的。

### 3.6 自行分类（放开 unknown）

`event_type` 原固定四类（monetary_policy / macro_data / fiscal_policy / unknown）会把大量
非宏观事件挤进 unknown，使 unknown 变成垃圾桶、也让抽检无从下手。改为（用户 2026-12-25 确认）：

| 情形 | 处理 |
|---|---|
| 三类固定类别贴切 | 照旧打固定值 |
| 都不贴切 | **允许模型自行分类**：英文小写蛇形、2–24 字符（如 `tech_risk`、`security_incident`、`exchange_event`），输出置 `event_type_novel=true` |
| 与市场定价无关的真噪音 | 才用 `unknown`（纯营销文案/纯社交话题/纯人事变动） |
| 命名非法（中文、空格、大写、超长） | 判标注失败，不静默改写 |

准入路径：`event_type_novel=true` 的条目**必须人工抽检**（`novel-review.jsonl` 清单），
抽检通过才可进 gold / 训练语料；未抽检只作候选。为什么这样定：模型自建类别一旦混入训练集
而无人工确认，等于把"模型自己的分类体系"当事实教给下游，错误会被固化且难追溯。


## 4. 契约变更（64 · `news_event_v1` v1.1.0 → v1.2.0）

仅改实例文件 `64-模型训练体系/registry/label_schema_active.json`，**不改 schema-of-schema**（`additionalProperties:false` 限制：`quality_gate` 无法扩键，新增门禁在 65 代码层实现并登记在 `notes`）。

1. **新增标签** `target_risk_on_24h`、`target_macro_24h`
   - `kind: numeric`、`unit: ratio`、`range: {min:-0.5, max:0.5}`、`values: ["-0.5","0.5"]`（区间端点声明，禁止隐式区间）
   - `mandatory: true`、`allow_unknown: false`、`rationale_required: false`
   - `label_source_allowed: ["market_outcome"]`
   - `decision_rule`：本 SPEC §3.1–3.4 口径原文摘要（含符号映射与窗口规则）
2. **改造** `direction`
   - `decision_rule` 改为「由 `target_risk_on_24h` 与 τ 派生，禁止人工主观判定；人工只做抽检复核」
   - `label_source_allowed: ["market_outcome", "rule"]`（移除 `human_double` / `arbitrated` / `llm_coldstart`）
   - `mandatory` 保持 true（派生必得），`allow_unknown` 保持 true（target 为 null 时）
   - **配套 UI/门禁改造（必须同步，否则平台自相矛盾）**：① 标注页移除 `direction` 输入，改为只读展示派生值（人工不再能写）；② `G-alpha` 的计算范围收窄到 `event_type` / `importance`，`direction` 继续在 manifest 报 α 但**不作门禁**（它已无人工双标）；③ `calib.db` 中已有的 100 条待标任务里 `direction` 字段保留但标记 `deprecated_in_ui=true`，存量记录不迁移、不删除。
3. `units` 增加 `target_risk_on_24h/target_macro_24h: ratio`、`neutral_tau: ratio`
4. `supersedes: news_event_v1@1.1.0`，`notes` 写入口径、实测证据、known_gaps
5. **血缘**：v1.2.0 与 v1.1.0 **禁止混训**（契约既有条款），gold 产物需带 `schema_version`

## 5. 数据链路与产物

| 环节 | owner | 说明 |
|---|---|---|
| 日线采集 | 18 域 | yfinance 日线（auto_adjust）；P0 本地缓存 CSV，P1 落 19-DAL 表 `cross_asset_daily` |
| 复合计算 | 65 | `core/cross_asset.py`，纯函数、可重放 |
| 派生标签 | 65 | `scripts/calibrate.py` + `core/gate.py` 新增门禁 |
| 训练集 | 65 → 64 | `gold.jsonl` 增加 `target_*`；`sft.jsonl` assistant 段增加 `targets` |
| 消费 | 29/23 | 只读，不得反写 65 |

产物键（新增/变更）：

- `gold.jsonl`：新增 `target_risk_on_24h`、`target_macro_24h`、`neutral_tau`、`schema_version`
- `sft.jsonl`：assistant 增加 `"targets": {"risk_on_24h": …, "macro_24h": …}`（保持 ChatML 外壳不变）
- `dataset_card.md`：新增「监督目标 = 跨资产复合」章节，标明符号映射与窗口规则
- `manifest.json`：新增 `target_coverage`、`missing_reason_histogram`、`tau`、`baseline_lift`

## 6. 门禁（65 代码层，新增三条）

| 门禁 | 判据 | 失败处置 |
|---|---|---|
| `G-target-coverage` | 派生覆盖率 ≥ 0.98 | 不发布 gold，exit 3 |
| `G-target-lift` | **分两段**：P1–P2 只输出 `report`（不阻断，参照底线 +0.034 = 跨资产 LLM 实测）；P3 拿到学生模型实测 lift 后回填硬阈值（初始建议 +0.05）并升级为阻断 | 阈值未回填前 `status=report`，不得当成已达标 |
| `G-target-leak` | ① prompt/SFT 输入段不得出现 `target_*` 字段名或数值；② blind 任务响应不得含 target | 直接 exit 3，禁止人工豁免 |

> **为什么 lift 不立刻设硬阈值**：+0.05 来自"LLM 判定 vs 基线"的跨资产实测（+0.034~+0.051），
> 而学生模型用 target 训练后的真实 lift 尚未测过。把未测指标写成门禁会制造"已达标"的假象。

既有 G-alpha / G-agree / G-quota / G-leak 不变；`G-target-*` 与它们**并列**，全部通过才产出 gold。

## 7. 前端（65 标注台）

- **落点（2026-12-25 用户确认，替代原「第 4 Tab」写法）**：并发会话已新增「人工裁决」Tab，
  当前共 5 个（标注 / 人工裁决 / 一致性 / 仲裁 / 进度看板）。复盘**并入「进度看板」页**，
  作为其下半部分（M1–M4），**Tab 总数保持 5、不再新增**；
- **只读**：展示每条事件的目标值、篮子各资产收益、LLM 判定与真实方向的一致性；
- 数据源：只读 `runtime/calibration/cross-detail.jsonl`（`GET /api/review/targets`），**前端与路由都不重算**；
- **blind 模式严禁下发 target**：沿用服务端白名单 `BLIND_CONTEXT_ALLOW`，target 键不在白名单内，由服务端剥离而非前端隐藏；
- 空态：无跨资产缓存时显示「未拉取日期线缓存」+ 复现命令，不显示 0；
- 单位标注：所有收益标 `ratio`（`+0.0276 = +2.76%`），免责块保留。

## 8. 验收标准（可机器判定）

1. `python3 65-标注系统工程/scripts/calibrate.py cross` 输出 `risk_on` 主窗口提升 ≥ +0.034（不劣化基线结论）；
2. 新增单测：τ 标定（三桶不空、边界值）、缺失处理（<4 成员 → null）、窗口选择（盘前/盘后/非交易日）、UUP 符号归一、**标注页不再接受 direction 写入（422）**；
3. `annotate.py export` 产出的 `gold.jsonl` 100% 含 `target_*` 或显式 null 且 manifest 记录缺口；
   - **P2 落地口径（2026-12-25）**：与 §3.3 冲突处按 §3.3 执行——target 为 null 的样本**不进** gold，
     缺口逐条原因写入 `manifest.missing_reason_histogram`；`G-target-coverage < 0.98` 时门禁 FAIL、不发布 gold，
     因此实际发布的 gold 是「100% 含 target 值」而非「含 null」。
4. blind 接口回归：`GET /api/tasks` 响应体不含 `target_` 子串（断言级检查）；
5. 契约变更后 `schema_guard` 能加载 v1.2.0（numeric 标签的 `values` 写法以 `schema_guard` 实测为准，若拒绝则改为整数档位集合）
   - **实测结论（2026-12-25）**：`values: ["-0.5","0.5"]`（区间端点声明）+ `kind=numeric` + `range{-0.5,0.5}` **被接受**，无需改整数档位集合；`load_label_schema()` 返回 `news_event_v1@1.2.0`，5 个标签、`units.neutral_tau=ratio` 均可用。
   - 配套（必须同步）：`validate_labels` 对 `label_source_allowed` 不含人工来源的标签**拒绝人工写入**（direction/target_* 提交即 422），必填校验也只覆盖人工可写标签；前端表单只渲染人工标签，派生标签显示为只读提示。；
6. 65 全量测试通过，且 `ruff` / `black` / `pre-commit` 零告警。

## 9. 分期

| 阶段 | 内容 | 退出判据 |
|---|---|---|
| P0 | 口径固化 + `cross_asset.py` 生产化（已完成）+ τ 标定函数 | 单测通过 |
| P1 | 契约 v1.2.0 + 三条门禁 | `audit` 命令输出新门禁 |
| P2 | gold/sft/dataset_card/manifest 扩展 + 复盘视图（并入「进度看板」页，Tab 不增） | 验收 3/4 通过 |
| P3 | 学生模型训练验证（29 域 trainer）：单资产 vs 跨资产 holdout 对比 | 跨资产提升 ≥ +0.05 才推广 |

## 10. 风险与回滚

| 风险 | 影响 | 对策 |
|---|---|---|
| 跨资产数据不可得（云端无 yfinance 出口） | target 全部 null | P1 落 DAL 表后由云端定时任务拉取；缺失时门禁失败而非降级 |
| 复合收益波动小、τ 过窄导致 neutral 崩塌 | 三分类失衡 | τ 标定强制约束 neutral ∈ [20%,40%] |
| 训练混用 v1.1/v1.2 血缘 | 结论不可比 | gold/manifest 强校验 `schema_version` |
| 前端泄漏 target | 盲标失效、α 虚高 | 服务端白名单 + 回归断言 |

**回滚**：契约回退 v1.1.0 一行（registry 指针），gold 以 `schema_version` 过滤旧版；门禁开关由 `gate.py` 常量控制，回滚不改数据。

## 11. 三图（评审输入，必须与本文逐条对齐）

- 架构链路图：[DESIGN-65-跨资产监督目标-arch.md](./DESIGN-65-跨资产监督目标-arch.md)
- 数据消费图：[DESIGN-65-跨资产监督目标-data.md](./DESIGN-65-跨资产监督目标-data.md)
- 前端设计图：[DESIGN-65-跨资产监督目标-frontend.html](./DESIGN-65-跨资产监督目标-frontend.html)

| 自检项 | 判据 | 结论 |
|---|---|---|
| 链路图 ↔ SPEC | §2 非目标（29/23/64 schema/store 表）均在图里标"本次不改"；§5 数据链路 5 段全部出现；§6 三条门禁在 A4 汇聚后才写 O4 | ✅ |
| 数据图 ↔ SPEC | §5 每个产物键都有 producer（65）与 consumer（29/23 或前端）；§7 盲态分离为 R1/R2 两路，前端零重算；降级分支 6 条齐 | ✅ |
| 前端图 ↔ SPEC | Tab 总数 4（原 3 + 复盘 1）；M1–M4 对应 §3.4/§5/§7/§6；空态、target=null、门禁失败三态俱备；免责块与单位（ratio / score_1_5）标注齐全 | ✅ |
