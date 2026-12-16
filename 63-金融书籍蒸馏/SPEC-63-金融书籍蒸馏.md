# SPEC: 63-金融书籍蒸馏 — 书库登记与「书 → 可计算知识」工厂

> 版本：v0.1（2026-12-16）　状态：骨架已建，尚未接入任何合法副本
> 上游组件：`59-通用组件管理/components/book-distiller`（v0.1.0，`corpus.card.v1`）
> 下游消费：62（周期理论口径）、29/40/43（策略与叙事，只读）

## 零 · 为什么单独成域

62 的 SPEC 已经证明「理论资产与计算实现同域」会互相污染；同理，「书库」与「理论口径」同域也会污染：书是持续增长的资产，口径是低频冻结的契约。混在一起会让每新增一本书都变成理论域变更。

| 维度 | 62 周期理论研究 | 63 金融书籍蒸馏 |
|---|---|---|
| 持有物 | 理论契约（`theory_contract`）、三栏登记 | 书目录、卡片、摘录、获取台账 |
| 变更节奏 | 季度/年度评审 | 按书推进（每本一次性） |
| 失败代价 | 口径错 → 全下游污染 | 卡片错 → 局部可重做 |
| 产出 | 版本化契约 | `books/<id>/cards/*.json` |

**63 生产证据，62 做裁决。** 63 不能因为"某章写了什么"就修改任何理论契约。

## 一 · 定位与 SSoT 切分（硬约束）

**63 拥有**：书目元数据（版次/印次/获取状态）、章节级卡片、有限摘录、卡片三栏归类的**原始证据**、覆盖率与合规指标。
**62 拥有**：理论定义、久期口径、证据分级裁决、相位表、口径冲突登记、契约版本。

- 卡片 `contract_field` 只是**建议映射**，不等于已进契约；是否采纳由 62 评审决定。
- 63 对 62 的文件**只读**；需要改 62 的内容必须由 62 侧发起变更。

## 二 · 边界红线（强制）

1. **全文不入库**：不提交 PDF / EPUB / OCR 全文 / 整章复制文本；摘录单卡 ≤120 字、单书累计 ≤5%。
2. **不获取盗版**：不访问、不下载、不转存盗版站与网盘打包内容；参见 `ACQUISITION-POLICY.md`。
3. **证据不得越上限**：`books/<id>/META.json` 的 `evidence_ceiling` 是硬顶；无原书时上限 `C`，且卡片 `quote` 必须为空、`status = pending_source_verification`。
4. **不产交易信号**：不输出方向量、仓位先验、调制器；不直连 40/42/43/50。
5. **不重复造轮子**：解析 / 切章 / 卡片骨架 / 合规校验统一复用 59 `book-distiller`，本域不新写解析脚本。
6. **不做出版级复刻**：目标不是"还原这本书"，而是"章节 100% 覆盖 + 三栏 100% 归类 + 口径映射"，可审计、可消费。

## 三 · 目录与产物

```
63-金融书籍蒸馏/
├── domain.yaml
├── README.md
├── SPEC-63-金融书籍蒸馏.md      # 本文件
├── ACQUISITION-POLICY.md       # 合法渠道 + 禁入清单
├── INDEX.md                     # 书台账（唯一总览）
├── .gitignore                   # 正文格式 / private / 打包件忽略
├── tools/purge_private.py       # 正文层守卫（体检 / 门禁 / 清理）
└── books/
    ├── _TEMPLATE/               # 新书骨架
    └── <book-id>/
        ├── META.json            # 版次 / 获取状态 / 证据上限 / 卡片位置 / 缺口指针
        ├── chapters.json        # 章目索引（book.chapters.v1，无正文）
        ├── DISTILL-v*.md        # 综述层：框架、口径冲突、事后检验
        └── cards/*.json         # 证据层：逐章卡片（corpus.card.v1）
```

卡片字段以 59 `book-distiller` 的 `corpus.card.v1` 为准，本域不另立 schema，避免双份漂移。

### 3.1 索引格式 `book.chapters.v1`

索引层只描述「这本书有哪些章、每章对应哪些卡片、正文在第几页」，**不含任何正文**——它是正文层与卡片层之间唯一的合法连接点。

| 字段 | 类型 | 约束 |
|---|---|---|
| `schema` | string | 固定 `book.chapters.v1` |
| `book_id` | string | 必须与目录名、`META.json.id` 一致 |
| `source.kind` | enum | `e-toc`（正版电子目录）/ `print-toc`（纸质目录）/ `public-toc`（公开目录页） |
| `source.verified` | bool | `public-toc` 恒为 `false`；章节覆盖率的计算分母只在 `verified=true` 时可信 |
| `chapters[].id` | string | `ch-<slug>`，一旦被卡片引用不得改名（改名须同步改卡片 `chapter`） |
| `chapters[].order` | int | 原书顺序，从 1 起 |
| `chapters[].title` | string | 未核对时与公开目录一致，不得改写 |
| `chapters[].title_verified` | bool | 核对原书目录后置 `true` |
| `chapters[].print_pages` | object | `{from, to}`，纸质页码；无副本时全 `null` |
| `chapters[].sections` | array | 可选二级节，无则空数组 |
| `chapters[].cards` | array | 卡片 `id` 列表（`tot-001` 形式），反向可校验 |
| `chapters[].status` | enum | `topic-verified-title-pending` / `toc-verified` / `distilled` |

一致性规则（提交前自检）：

1. `chapters[].cards` 里出现的每个 id，必须能在 `cards/` 找到同名文件且其 `chapter` 反向指回该章。
2. `status = distilled` 的章，`cards` 不得为空。
3. `source.verified = false` 时，INDEX 的章节覆盖率必须标「未测」，不得拿未核目录当分母。
4. `print_pages` 全为 `null` 时，卡片 `locator.page` 也只能为 `null`。

## 四 · 入库准入（一本书要满足什么才能进 INDEX）

| # | 条件 | 判据 |
|---|---|---|
| A1 | 有 `META.json` | 版次/来源渠道/获取状态非空 |
| A2 | 获取状态可核查 | `acquired-legal` 提供仓外路径；`not-acquired` 明确写缺口 |
| A3 | 目录已建立 | 章节清单来自原书目录页或正版副本，**不得由模型编造章节名** |
| A4 | 至少 1 张卡 | 每章 1 张，`three_column` 必填 |
| A5 | `validate` 通过 | 摘录长度、三栏、覆盖率、无全文字段 |

## 五 · 验收指标

| 指标 | 目标 | 说明 |
|---|---|---|
| 章节覆盖率 | 100% | 每章 ≥1 卡，章目以原书为准 |
| 三栏覆盖率 | 100% | computable / narrative / rejected 必须落地一栏 |
| 映射率 | 100% | computable 卡必须给出 `contract_field`，无字段可映射 → 降为 narrative |
| 摘录合规率 | 100% | 单卡 ≤120 字，单书 ≤5% |
| 待核清除率 | 按书 | `pending_source_verification` 逐条关闭，关闭依据须写进卡片 `locator`（页/节） |

## 六 · 与 62 的存量关系（待决策）

现状：62 已持有《涛动周期论》的 3 张卡片、`corpus/INDEX.json`、以及综述稿 `docs/DISTILL-涛动周期论-v1.md`，且 62 的卡片 README 反向引用了 59 组件。

三条路，二选一需用户拍板：

| 方案 | 做法 | 代价 |
|---|---|---|
| P1（已执行 2026-12-16） | 卡片与综述**迁入 63**，62 只留一行指针 + 契约里引用卡片 id | 已改 62 的路径引用（RESEARCH / DISTILL v1）；SSoT 唯一 |
| P2 | 存量留 62 不动，新书一律进 63 | 零改动，但"书在哪"分裂成两处，长期要还债 |
| P3 | 63 只做登记，卡片全部留在各理论域 | 否定本域存在意义，不采纳 |

未决策前：`META.json` 的 `corpus_location` 指向 62 现有路径，**不复制、不双写**。

## 七 · 实施阶段

| 阶段 | 内容 | 产出 | 状态 |
|---|---|---|---|
| S0 | 域骨架 + 获取政策 + 台账 + 方案 A 三层分离 | 本 SPEC / README / ACQUISITION-POLICY / INDEX / `.gitignore` / `tools/purge_private.py` / `books/_TEMPLATE` | ✅ 已完成 |
| S1 | 首本书取证（合法副本落仓外） | `META.json` 的 `acquisition.status = acquired-legal` | ⏸ 待用户购买/提供 |
| S2 | 解析切章 + 卡片骨架 | `cards/` 骨架，`pending_source_verification` | ⏸ 依赖 S1 |
| S3 | 逐章抽卡，关闭 62 的 10 项待核 | 证据等级 C → B | ⏸ 依赖 S2 |
| S4 | 存量迁移决策（§六）+ 台账回归 | INDEX 单一入口 | ⏸ 待拍板 |

## 八 · 反模式（禁止）

- 用模型"回忆"或"推测"书里的原文当 `quote`——一律算伪造证据。
- 把网盘打包的 PDF 提交进仓库、或让 CI 去下载书籍。
- 拿 62 的二手蒸馏稿反向当"原书证据"升级卡片等级。
- 为凑覆盖率而把同一句话拆成多张卡。
