# book-distiller — 书籍蒸馏管线

> 版本 0.1.0　归属：`59-通用组件管理`　下游消费：`63-金融书籍蒸馏/corpus`（62 域的旧语料已于 2026-12-16 迁入 63）
> 定位：**只做机械环节**（解析 → 切章 → 卡片骨架 → 合规校验）；语义抽卡由 Agent/人工完成。

## 为什么需要它

后期会有多本书要蒸馏（周期、交易、宏观、方法论）。每本书都手写一遍解析脚本不可持续，而通用开源工具（book-to-skill 等）产的是"按章摘要"，不是我们要的「三栏归类 + 契约字段映射」。本组件只补中间那段可复用机械层。

## 合规闸门（硬编码在代码里，不靠自觉）

1. `parse` 的输出目录若落在仓库内 → 直接拒绝（退出码 2）
2. 卡片摘录 `quote` 超过 120 字 → `validate` 报违规
3. 卡片里出现 `text` / `fulltext` / `content` 等全文字段 → `validate` 报违规
4. 全书累计摘录占比 > 5% → `validate` 报违规

## 用法

```bash
# 1) 解析（输出必须在仓外，例如 ~/Documents/books-private/work）
python3 skill/scripts/distiller.py parse --src ~/Documents/books-private/xxx.pdf --out ~/Documents/books-private/work

# 2) 切章
python3 skill/scripts/distiller.py split --work ~/Documents/books-private/work

# 3) 生成卡片骨架（写入 63 域 corpus）
python3 skill/scripts/distiller.py cards-init \
  --chapters ~/Documents/books-private/work/chapters.json \
  --book-id theory-of-tide --book-title 涛动周期论 \
  --corpus ../../63-金融书籍蒸馏/corpus

# 4) 校验（提交前门禁）
python3 skill/scripts/distiller.py validate --corpus ../../63-金融书籍蒸馏/corpus
```

## 输出契约

- 卡片字段：`id / book / chapter / chapter_title / claim / quote / locator / evidence_level / falsifiable / three_column / contract_field / status / source_tier`
- `three_column ∈ {computable, narrative, rejected}`
- `status ∈ {pending_source_verification, verified, retired}`
- 只有 `quote` 可为空（未获原文时留空，禁止臆造）

## 依赖

`PyMuPDF (fitz)`、`pypdf`。EPUB 需另行安装 `ebooklib`（未装时明确报错，不静默降级）。
