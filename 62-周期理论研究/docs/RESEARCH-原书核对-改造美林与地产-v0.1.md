# RESEARCH — 原书核对：改造美林时钟 / 地产判定 / 作者局限（v0.1）

> 日期：2026-12-21　归属：62-周期理论研究（定义层）
> 对应：[PLAN-62-周期预测引擎](../PLAN-62-周期预测引擎-v0.1.md) E4-T1/T2/T3；[SPEC-62-周期预测引擎](../SPEC-62-周期预测引擎-v0.1.md) §三 R05/R08、§八
> 上游证据层：[63 · theory-of-tide META](../../63-金融书籍蒸馏/books/theory-of-tide/META.json)、[chapters.json](../../63-金融书籍蒸馏/books/theory-of-tide/chapters.json)、[DISTILL-v2](../../63-金融书籍蒸馏/books/theory-of-tide/DISTILL-v2.md)
> 证据上限：**C**（未取得原书，全部材料为 L4 公开来源）

---

## 〇 · 三句话结论

1. **三项全部「未取得」原文**：改造美林时钟规则、康波中地产周期的判定方法与数据、作者对自身方法的局限声明，现有语料均无原文支撑。
2. **因此不具备升级证据**：`R05` 维持 `unresolved`、`R08` 维持 `partial`、`clock.modified_merrill` 维持 `unresolved`，`cycle_forecast` 不开 v2。
3. **不用二手转述顶替**：书摘页、媒体转述、研报概括只能作为「线索」，一律不得写成规则或数据。

---

## 一 · 核对方法与检索范围

本次核对的唯一合法口径是**原书正文（含页码）**。可复现的检索范围如下：

| # | 材料 | 位置 | 关键状态 | 可否作原书证据 |
|---|---|---|---|---|
| 1 | 书籍元数据 | `63/books/theory-of-tide/META.json` | `acquisition.status="not-acquired"`；`blocked_reason` 明确「未取得合法副本」；`evidence_ceiling="C"` | 否（声明本身即缺口） |
| 2 | 章目 | `63/books/theory-of-tide/chapters.json` | `source.kind="public-toc"`、`verified=false`；`ch-merrill-remake`：`title_verified=false`、`print_pages=null`、`sections=[]`、`cards=[]` | 否（仅公开目录页标题） |
| 3 | 章节索引 | `63/corpus/INDEX.json` | 仅出现章目「改造美林投资时钟」，无正文卡片 | 否 |
| 4 | 蒸馏进度 | `63/books/theory-of-tide/DISTILL-v2.md` §三 | #4 改造规则 ❌ 未解、#5 地产判定 ❌ 未解、#8 局限声明 ❌ 未解 | 否（结论即为缺口） |
| 5 | 公开来源 | `63/books/theory-of-tide/SOURCES.json` | 2 篇中信建投研报 + 1 篇媒体专访，`tier=L4`；`usable_for` 不含「改造美林」 | 否（研报/访谈非原书） |
| 6 | 书摘页 | `62/docs/DISTILL-涛动周期论-v1.md` S27（daowen.com 书摘） | 第三方摘要页，无页码、无上下文 | 否（按 `ACQUISITION-POLICY` 不得替代原文） |

**章目锚点（取得正版后按此核对）**

| 章 id | 标题 | 章目状态 | 本次需核对内容 |
|---|---|---|---|
| `ch-merrill-remake` | 改造美林投资时钟 | `topic-verified-title-pending` | 四象限如何改造、叠加哪些周期、是否有阈值/参数 |
| `ch-real-estate-cycle` | 康波中的房地产周期研究 | `topic-verified-title-pending` | 地产周期的判定指标、数据口径、拐点判据 |
| 前言/后记/结论（章目未收录） | — | — | 作者对自身方法的适用边界与局限声明 |

---

## 二 · 三项逐条核对结果

### 2.1 改造美林时钟（E4-T1）

**结论：未取得。** 现有材料只有两层二手信息：

- 章目存在「改造美林投资时钟」专章（`chapters.json` `ch-merrill-remake`），但章目本身 `title_verified=false`，且 `print_pages` 为空。
- v1 综述层写的是「以增长×通胀四象限为基础，叠加康波/中周期相位作为约束（专章存在，具体改造规则待原书核对）」（`62/docs/DISTILL-涛动周期论-v1.md:58`）——这句是**推断性概括**，不是原文，`DISTILL-v2` §三 #4 也已判为 ❌ 未解。

**工程处置（不变）**

| 产物/字段 | 现值 | 本次动作 |
|---|---|---|
| `cycle_engine_rules.v1.json#R05.engineering_status` | `unresolved` | 保持 |
| `cycle_forecast.clock.modified_merrill.status` | `unresolved` | 保持 |
| `clock.modified_merrill.implemented_as` | `baseline_quadrant_plus_phase_tag` | 保持（基线象限 + 相位标签，`effect=tag_only`） |
| 前端 M1 徽标 | 「改造美林 不可用」 | 保持固定展示 |

**明确不做**：不依据「叠加康波/中周期相位」这句二手概括去反推象限映射、不新增相位权重、不写 `caps`。

### 2.2 地产周期判定方法与数据（E4-T2）

**结论：未取得。** 现有材料仅有定性表述「本代人经历两个地产周期」（`DISTILL-v2` §三 #5），以及 `ch-real-estate-cycle` 章目与 1 张 `narrative` 卡片（`tot-012`）。判定指标（用什么数据、什么频率、如何确认拐点）与样本口径均无原文。

**工程处置（不变）**

| 产物/字段 | 现值 | 本次动作 |
|---|---|---|
| `R08.engineering_status` | `partial`（仅长周期定位） | 保持，不升 `computable` |
| `cycle_forecast.asset_map` | 无地产行 | 保持 |
| `gaps` 房地产项 | `class_missing`（无 REITs 类） | 保持 |
| 库兹涅茨层 | `display_only` / 仅窗口与相位 | 保持 |

**明确不做**：不用房价分项冒充库兹涅茨、不按约 20 年硬编拐点、不补造地产数据序列。

### 2.3 作者局限声明（E4-T3）

**结论：未取得。** 研报与访谈均无作者对自身方法的局限声明；`DISTILL-v2` §三 #8 判为 ❌ 未解。

需要区分两类「局限」，避免混写：

| 类型 | 内容 | 本次处置 |
|---|---|---|
| **作者自述局限**（原书口径） | 未取得 | **不写入**契约 `known_limits`，只保留为 open gap |
| **本仓实现局限**（工程已知） | 康波仅约 2 轮样本、基钦增量检验未通过、美林为 `indpro_cpi_proxy` 代理、减半样本 3 轮、窗口无到期评分 | 已在 SPEC/产物 `capability`、`gaps`、`disclaimer` 中表达，不冒充作者观点 |

**明确不做**：不把「样本不足」等本仓判断改写成「周金涛认为……」；不在契约新增 `known_limits` 字段的伪原文条目。

---

## 三 · 对 `cycle_forecast` 版本的影响

| 判定 | 结论 |
|---|---|
| 是否具备 `cycle_forecast.v2` 升级证据 | **否**（三项核心规则证据仍缺） |
| `evidence_ceiling` | 维持 **C** |
| 规则台账版本 | 维持 `jwz_rules.v1`，不升版 |
| 产物契约 | 维持 `cycle_forecast.v1`，字段与语义不变 |
| 前端 | M1 固定「拐点预测 不可用」「改造美林 不可用」；M3 保留地产缺口徽标 |

E4 的出口因此固定为：**无原文 → 结论「未取得」→ 不开 v2**，与 SPEC §八「改造美林 `unresolved` 恒不臆造」一致。

---

## 四 · 取证清单（取得正版后执行）

前置（机器可判定）：`META.json#acquisition.status` 改为已取得，且 `chapters.json#source.kind ∈ {e-toc, print-toc}`、`verified=true`、`print_pages` 非空。未满足前，下列任一项都不得改动工程状态。

| 目标 | 摘录要求 | 升级门槛 |
|---|---|---|
| 改造美林规则 | 专章逐字引文 + 页码；四象限改造方式、叠加层、任何参数/阈值 | 规则可映射为枚举或数值；至少 2 处互证；否则仍 `unresolved` |
| 地产判定方法 | 指标定义、数据来源、频率、拐点确认方式 + 页码 | 指标可在本仓数据层落地，且不违反「不用房价分项冒充」 |
| 作者局限声明 | 前言/后记/结论中逐字引文 + 页码 | 仅作 `known_limits` 的作者口径条目，不与本仓局限混写 |

**禁止事项**：以书摘页、公众号转述、研报概括替代原文；以「业内共识」补写作者观点；以模型记忆补全缺失段落。

---

## 五 · 参考

- [META.json](../../63-金融书籍蒸馏/books/theory-of-tide/META.json)
- [chapters.json](../../63-金融书籍蒸馏/books/theory-of-tide/chapters.json)
- [SOURCES.json](../../63-金融书籍蒸馏/books/theory-of-tide/SOURCES.json)
- [DISTILL-v2.md](../../63-金融书籍蒸馏/books/theory-of-tide/DISTILL-v2.md)
- [ACQUISITION-POLICY.md](../../63-金融书籍蒸馏/ACQUISITION-POLICY.md)
- [DISTILL-涛动周期论-v1.md](./DISTILL-涛动周期论-v1.md)（S27 书摘，不作原文）
- [cycle_engine_rules.v1.json](../config/cycle_engine_rules.v1.json)（R05 / R08）

## 六 · 变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| v0.1 | 2026-12-21 | E4 首次核对：三项均未取得原文；给出材料留痕、章目锚点、工程状态保持表与取得正版后的取证门槛；结论不开 `cycle_forecast.v2` |
