# cards/ — 章节级知识卡

卡片契约由 `59-通用组件管理/components/book-distiller` 的 `corpus.card.v1` 定义，本域不另立 schema。

- 命名：`<seq>-<topic-slug>.json`，如 `001-four-cycle-nesting.json`
- 必填：`id / book / chapter / chapter_title / claim / locator / evidence_level / falsifiable / three_column / status`
- `three_column ∈ {computable, narrative, rejected}`；`status ∈ {pending_source_verification, verified, retired}`
- `quote` 未取得原文时**必须为空**，禁止用模型补写原文
- 单卡摘录 ≤120 字；单书累计摘录 ≤5%

校验：

```bash
python3 ../../../59-通用组件管理/components/book-distiller/skill/scripts/distiller.py validate --corpus .
```
