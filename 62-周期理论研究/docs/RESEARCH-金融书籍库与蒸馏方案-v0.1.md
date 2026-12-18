# RESEARCH — 金融书籍库与「书→结构化知识」蒸馏方案（v0.1）

> 日期：2026-12-16　归属：`62-周期理论研究`（R2 支撑）
> 目的：回答「《涛动周期论》这本书能否在 GitHub 找到、用什么工具做完整保留与实现、合规边界在哪」
> 结论先行：**GitHub 上没有可用的《涛动周期论》全文库**；「金融书籍库」多为书单索引或侵权 PDF 聚合；可行路径是「合法电子版 + 章节级知识卡 + 有限摘录 + 契约映射」，**全文不入 git**。

## 一、GitHub / 开源侧调研结果

| 类别 | 代表 | 实质 | 可用性 |
|---|---|---|---|
| 金融书籍**索引/书单** | awesome-quant（GitHub/Gitee 镜像）、Quant Wiki 的 book library [S31][S32] | 书目 + 豆瓣链接 + 简介，**不含正文** | ✅ 可作选书与版本核对参考；❌ 不能当语料 |
| 金融书籍**全文仓** | 各类 `ebooks`/`pdf` 聚合仓 | 多为未授权 PDF 聚合，随时下架 | ❌ 法务与稳定性双重不可用 |
| 《涛动周期论》全文 | 检索未发现合规开源版本；可见来源为 Z-Library 类镜像与网盘打包 [S33] | 侵权渠道 | ❌ 禁止进入工程链路 |
| **蒸馏工具**（可复用） | `book-to-skill`（Python CLI，PDF/EPUB → SKILL.md + 按章文件 + 术语表）[S34][S35]；`bookskill`（npm，同类）[S36]；`readanybook`（RAG → LaTeX cheat sheet）[S37]；Docling（表格/版式 → markdown）[S35] | 能产出"按章内容 + 结构化摘要" | ✅ 可借鉴其目录切分与按章产物形态 |

**关键判断**：开源工具解决的是「文本 → 章节文件 + 摘要」，而本域需要的是「文本 → 可计算/仅叙/拒绝三栏 + 契约字段映射」。后者没有现成工具，**必须自建卡片层**；工具只用于解析与切章。

## 二、合规红线（不可协商）

1. **全文不入 git**：仓库只存知识卡（claim + 有限摘录 + 定位），不存 PDF/EPUB/OCR 全文。
2. **摘录上限**：单卡摘录 ≤ 120 字；单书累计摘录 ≤ 全书 5%；每卡注明来源与用途（评论/研究）。
3. **获取途径**：购买纸质/合法电子版（微信读书、京东读书等）；本地私有副本放仓库外目录（如 `~/Documents/books-private/`），不入库、不进 CI、不外发。
4. **禁止**：爬取盗版站点、把网盘打包内容提交仓库、用工具批量转出全文再入库。

> 这条红线不是形式主义：62 域是要被 40 只读消费的契约域，一旦仓库里出现侵权全文，整个域的审计与对外可用性都会被否掉。

## 三、落地方案：章节级知识卡（corpus）

### 3.1 目录结构（仅 INDEX + cards 入库）

```
63-金融书籍蒸馏/corpus/
├── README.md                    # 获取途径与合规说明（不含正文）
├── INDEX.json                   # 书 → 章 → 卡片索引（唯一入口）
└── cards/
    └── theory-of-tide/
        ├── ch03-four-cycle-nesting.json
        ├── ch12-real-estate-cycle.json
        └── ...
```

### 3.2 卡片 schema

```json
{
  "id": "tot-ch03-001",
  "book": "涛动周期论",
  "book_version": "待核（版次/印次）",
  "chapter": "ch03",
  "chapter_title": "四周期嵌套（暂定名，待原书核对）",
  "claim": "60 年康波内含 3 个地产周期、6 个中周期、18 个库存周期",
  "quote": "（≤120 字原文摘录；未获原文时留空并标 pending）",
  "locator": { "page": null, "section": null },
  "evidence_level": "C",
  "falsifiable": "若原书为 9 个投资周期口径，则本条需拆分/改写",
  "three_column": "computable | narrative | rejected",
  "contract_field": "nesting.ratio",
  "status": "pending_source_verification"
}
```

### 3.3 覆盖率指标（替代"完整保留"的可度量定义）

| 指标 | 目标 | 说明 |
|---|---|---|
| 章节覆盖率 | 100% | 每章至少 1 张卡（目录以原书为准） |
| 三栏覆盖率 | 100% | 每张卡必须落入 computable / narrative / rejected |
| 契约映射率 | 100% | computable 卡必须映射到 `theory_contract` 字段；无字段可映射 → 降为 narrative |
| 待核清除率 | 阶段目标 | `status=pending_source_verification` 逐章清零 |
| 摘录合规率 | 100% | 单卡 ≤120 字、单书 ≤5% |

> **"完整保留"的正确实现是「章节 100% 覆盖 + 三栏 100% 归类 + 契约映射」**，而不是把全文塞进仓库。前者可审计、可消费、可持续；后者既侵权又无法被 40 读取。

## 四、工具选型

| 用途 | 推荐 | 理由 |
|---|---|---|
| 版式/表格解析 | Docling | 表格与代码块保留为 markdown，适合书中的分期表与数据表 [S35] |
| 纯文本书 | `pdftotext` → `pypdf` → `pdfminer` 兜底 | 快，零依赖 [S35] |
| 章节切分 | `book-to-skill` 的目录切分思路 [S34] | 已验证"按章 + 术语表 + cheatsheet"结构 |
| 卡片生成 | **自建组件 `59/components/book-distiller`**（已落地 v0.1.0） | 三栏归类与契约映射无现成工具；本组件只做机械层并把合规闸门写进代码 |
| 索引 | `book-distiller cards-init` 自动维护 `corpus/INDEX.json` | 避免手写漂移 |

## 五、实施步骤

| 步骤 | 内容 | 产出 |
|---|---|---|
| C1 | 取得合法电子版（购买），本地私有目录存放 | 不入库 |
| C2 | 解析 + 按原书目录切章 | 章节文本（私有，不入库） |
| C3 | 每章抽卡，三栏归类，映射契约字段 | `cards/theory-of-tide/*.json` |
| C4 | 生成 `INDEX.json`，跑覆盖率检查 | 100% 章节/三栏/映射 |
| C5 | 签约：`reviewed_by` 签署，契约升版 | `theory_contract` v0.2 |

## 六、对现有蒸馏稿的影响

- 现有 `docs/DISTILL-涛动周期论-v1.md` 保留为**综述层**（框架、口径冲突、预言检验）。
- 新增 `corpus/` 作为**证据层**（逐章卡片）；综述中每条结论都要能指向一张卡。
- v1 的「10 项待原书核对」改为卡片 `status` 字段逐条关闭，不再维护独立清单。

## 七、结论

1. **GitHub 没有可用的《涛动周期论》全文**；不要在这条路上继续投入。
2. **可复用的是蒸馏工具链**（Docling + book-to-skill 的按章结构），不可复用的是书目内容。
3. **"完整保留"用覆盖率定义**：章节 100% + 三栏 100% + 契约映射 100% + 摘录合规 100%。
4. 在拿到合法电子版之前，62 域只能维持 C 级二手蒸馏——这是当前唯一诚实的口径。

## 八、引用

| ID | 来源 |
|---|---|
| S31 | [awesome-quant（Gitee 镜像）](https://gitee.com/physer/awesome-quant/blob/master/README.md) |
| S32 | [Quant Wiki 书籍库](https://quant-wiki.com/library/book/) |
| S33 | [券研社·《人生财富靠康波涛动周期论》相关研报打包页](https://www.yanbaoshe.cn/col/120002.html)（侵权渠道，仅作"不可用"证据） |
| S34 | [book-to-skill（GitHub）项目页](https://topgit.dev/repo/virgiliojr94/book-to-skill) |
| S35 | [book-to-skill how-it-works（解析链路 Docling/pdftotext）](http://raw.githubusercontent.com/veyralabsgroup/bookskill/HEAD/docs/how-it-works.md) |
| S36 | [@veyralabs/bookskill（npm）](https://www.npmjs.com/package/@veyralabs/bookskill) |
| S37 | [readanybook（PyPI）](https://pypi.org/project/readanybook/) |
