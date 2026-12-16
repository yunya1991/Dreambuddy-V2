# INDEX — 63 书台账

> 唯一总览入口。规则：每本书必须有 `books/<id>/META.json` 才能登记；无 META、无章目、无卡片的书不登记（SPEC §四）。
> 渠道分级见 [ACQUISITION-POLICY.md](./ACQUISITION-POLICY.md)：L1 正版电子 / L2 纸质 / L3 图书馆 / L4 公开材料 / L5 用户自有。

## 一、书目

| book-id | 书名 | 作者 | 渠道 | 获取状态 | 证据上限 | 章目 | 卡片 | 卡片位置 | 阻塞原因 |
|---|---|---|---|---|---|---|---|---|---|
| `theory-of-tide` | 涛动周期论 | 周金涛 | L4（研报 2 + 专访 1） | `not-acquired` | C | 6 章（`public-toc`，未核） | 14 张（全 `pending`） | [corpus/cards](./corpus/cards/theory-of-tide/) | 未取得正版副本；美林改造 / 地产判定 / 局限声明 3 项无公开来源 |

章目索引：[books/theory-of-tide/chapters.json](./books/theory-of-tide/chapters.json)　来源登记：[SOURCES.json](./books/theory-of-tide/SOURCES.json)　综述：[DISTILL-v2.md](./books/theory-of-tide/DISTILL-v2.md)

## 二、域级指标（当前）

| 指标 | 目标 | 现值 |
|---|---|---|
| 已登记书数 | — | 1 |
| 取得合法副本的书 | 100% | 0 / 1（L4 替代证据 3 篇） |
| 章节覆盖率 | 100% | 83.3%（5/6，缺「改造美林时钟」） |
| 三栏覆盖率 | 100% | 100%（11/11） |
| 摘录合规率 | 100% | 100%（最长 56 字） |
| 待核清除率 | 按书 | 0/10 全解，6 项部分（见 DISTILL-v2 §三） |

## 三、决议与待决策

| # | 事项 | 结论 | 状态 |
|---|---|---|---|
| D0 | 正文层如何存放（内部共享） | **方案 A**：正文留仓外 `~/Documents/books-private/`，git 只收卡片 + 索引；`.gitignore` + `tools/purge_private.py` 双保险 | ✅ 2026-12-16 已定 |
| D1 | 62 存量卡片/综述是否迁入 63 | **P1 已执行**：3 张卡（tot-001~003）已迁入 `corpus/cards/theory-of-tide/`，62 的 `corpus/` 目录移除，书库入口唯一在 63；综述 v1 仍留 62（理论域归档） | ✅ 2026-12-16 |
| D2 | 《涛动周期论》取证渠道 | 能否关闭 10 项待核、C→B 升级 | ⏸ L1 微信读书 / L2 纸质 / L3 馆藏 |

## 四、变更记录

| 日期 | 变更 |
|---|---|
| 2026-12-16 | 域建立（S0）；登记首本书 `theory-of-tide`，接管 62 的书库职责，卡片暂不迁移 |
| 2026-12-16 | 落地方案 A：`.gitignore` 正文黑名单、`books/_TEMPLATE` 骨架、`chapters.json` 索引（book.chapters.v1）、`tools/purge_private.py` 守卫；正文层体检 0 命中 |
| 2026-12-16 | 公开研报构建：登记 3 个 L4 来源，新增 11 张卡片（`corpus/cards/theory-of-tide/004–014`），章节覆盖 5/6、三栏 100%、最长摘录 56 字；产出 `DISTILL-v2.md`（10 项待核：0 全解 / 6 部分 / 3 未解） |
| 2026-12-16 | 62 存量 3 张卡的迁移（`mv`）被安全策略拒绝，需 D1 显式批准后方可执行；当前不复制、不双写 |
