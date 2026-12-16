# 63-金融书籍蒸馏

> 版本：v0.1（2026-12-16）　定位：金融书籍的**合法获取登记 + 章节级知识卡蒸馏**工厂
> 上游：`59-通用组件管理/components/book-distiller`（解析 / 切章 / 卡片骨架 / 合规校验）
> 下游：62（周期理论）、29/40/43 等理论与策略域，**只读消费卡片**，不回写本域

## 为什么单独成域

62 域只该持有「周期理论的口径」，不该同时持有「所有书的语料」。书是会持续增加的资产（周期 / 宏观 / 交易 / 方法论），它的生命周期比任何单一理论都长；把它锚在 62 会导致：换一本书 = 改理论域，理论域越滚越脏。

本域只做三件事：**登记一本书怎么合法拿到 → 把它切成章 → 每章出可审计的卡片**。理论口径的裁决权仍在 62（`theory_contract`），本域不碰。

## 目录

```
63-金融书籍蒸馏/
├── domain.yaml                  # 域声明（定位 / 契约 / 边界）
├── README.md                    # 本文件
├── SPEC-63-金融书籍蒸馏.md       # 定位 / 边界 / 准入 / 验收 / 索引格式
├── ACQUISITION-POLICY.md        # 合法获取渠道 + 禁入清单（红线）
├── INDEX.md                     # 书台账（唯一总览入口）
├── .gitignore                   # 正文格式 / private 目录 / 打包件 一律忽略
├── tools/
│   └── purge_private.py         # 正文层守卫：体检 / 门禁 / 清理
└── books/
    ├── _TEMPLATE/               # 新书骨架（META + chapters + cards）
    │   ├── META.json
    │   ├── chapters.json
    │   └── cards/README.md
    └── <book-id>/
        ├── META.json            # 版次 / 获取状态 / 证据上限 / 卡片位置
        ├── chapters.json        # 章目索引（book.chapters.v1）
        ├── SOURCES.json         # 公开来源登记（L4，含 URL 与抓取日）
        ├── DISTILL-v*.md        # 综述层（框架、口径冲突、待核进度）
        └── cards/README.md
└── corpus/                      # 卡片语料根（book-distiller 的 --corpus 目标）
    ├── INDEX.json               # corpus.index.v1：书 → 章 → 卡
    └── cards/<book-id>/*.json   # 证据层（corpus.card.v1）
```

> 卡片的机器契约由 `book-distiller` 定义（`corpus.card.v1`），本域不另造 schema。
> 卡片必须放 `corpus/cards/<book-id>/`：`validate` 只认 `--corpus corpus` 这一个根，放 `books/` 下会扫不到。

## 加一本书（五步）

```bash
# C0 起骨架：复制模板，改 META.json 的 id/title/author/publisher
cp -R books/_TEMPLATE books/<book-id>

# C1 合法取证：购买纸质/正版电子版，副本放仓库外（见 ACQUISITION-POLICY.md）
BOOKS=~/Documents/books-private

# C2 解析 + 切章（输出必须落在仓外）
python3 ../59-通用组件管理/components/book-distiller/skill/scripts/distiller.py parse --src $BOOKS/<file>.pdf --out $BOOKS/work
python3 ../59-通用组件管理/components/book-distiller/skill/scripts/distiller.py split --work $BOOKS/work

# C2.5 用切章结果回填 books/<book-id>/chapters.json
#      （章目改 title_verified=true，补 print_pages，source.kind 改 e-toc/print-toc）

# C3 生成卡片骨架（写入本域 corpus）
python3 ../59-通用组件管理/components/book-distiller/skill/scripts/distiller.py cards-init \
  --chapters $BOOKS/work/chapters.json --book-id <book-id> --book-title <书名> --corpus corpus

# C4 人工/Agent 填 claim 与三栏，然后门禁 + 正文层体检
python3 ../59-通用组件管理/components/book-distiller/skill/scripts/distiller.py validate --corpus books/<book-id>
python3 tools/purge_private.py --check
```

## 三层分离（方案 A：全文不入 git）

| 层 | 放哪 | 内容 | 进 git |
|---|---|---|---|
| 正文层 | `~/Documents/books-private/`（仓外） | PDF/EPUB、parse 出的章节文本 | ❌ |
| 索引层 | `books/<id>/chapters.json` | 章目、页码范围、卡片归属（无正文） | ✅ |
| 证据层 | `corpus/cards/<id>/*.json` | claim + ≤120 字摘录 + 三栏 + 口径映射 | ✅ |

`.gitignore` 已拦截正文格式、`private/`、`work/`、打包件；`tools/purge_private.py` 兜底体检：

```bash
python3 tools/purge_private.py           # 体检，只报告
python3 tools/purge_private.py --check   # 门禁：有命中退出码 1
python3 tools/purge_private.py --apply   # 删除命中文件（先跑体检确认）
```

> 守卫只看域内相对路径，且卡片/索引/文档不参与体积规则，避免误删。

## 硬约束（红线）

1. **全文不入 git**：仓库只有卡片（claim + ≤120 字摘录 + 定位），没有 PDF/EPUB/OCR 全文。
2. **不下载盗版**：盗版站、网盘打包、Z-Library 类镜像一律拒绝；也不接受"帮我去找免费 PDF"的执行请求。
3. **证据上限由获取状态决定**：没拿到原书 → `evidence_ceiling = C`，卡片 `status = pending_source_verification`，`quote` 必须留空，禁止臆造原文。
4. **口径不越界**：卡片只陈述"书中说了什么"，不下"这个理论该不该进契约"的结论——那是 62 的决定。

## 当前状态

| 书 | 来源级别 | 证据上限 | 卡片 |
|---|---|---|---|
| 《涛动周期论》（周金涛） | L4：中信建投研报 2 篇 + 媒体专访 1 篇 | C | `corpus/` 14 张（全 `pending_source_verification`），62 旧卡已迁入 |

详见 [INDEX.md](./INDEX.md)。
