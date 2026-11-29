# 60-Agent工具面

## 定位

面向 Agent（L2）的**统一工具面 / 能力路由指针层**。解决"工具散落、L2 找不到顺手工具"的问题：
把 Agent 真正会用到的关键工具（决策门禁 / 知识工具 / 技能索引）集中登记到一处，供 L2 快速发现与调用。

**本域只做注册、发现与门禁编排，不持有任何实现。**

## 三块内容（引用，不复制）

| 工具 | 作用 | owner（实现归属） | 本域角色 |
|---|---|---|---|
| **JEV / 决策门禁** | 即便 L2 开启，L1 可解的问题先过门禁走 L1；L1 不可解才交 L2 | 34-前端应用训练系统（`core/jev_gate.py`、`core/sufficiency.py`、`core/c_drive_v3_router.py`） | 统一入口 `gate.route()` 编排 |
| **LLM Wiki** | 让大模型快速调用系统知识与能力 | 2-KNOWLEDGE（`9-RAG-INFRA/evolution/wiki_compiler.py`、`wiki/`） | 工具卡索引 |
| **superpower / 调研 skills** | 各类专用与调研技能，L2 顺手工具 | 各域与 `.trae/skills`、`docs/superpowers` 等 | 指针索引 `registry/agent_tools.yaml` |

## 目录

```
60-Agent工具面/
├── domain.yaml              # 域声明（layer=cross, chain=cross）
├── AGENTS.md                # Agent 入口
├── README.md                # 本文件
├── gate.py                  # 能力决策门禁（L1 优先，FAIL-OPEN）
├── registry/
│   └── agent_tools.yaml     # 工具卡指针索引
└── tests/
    └── test_gate.py         # 门禁路由测试
```

## 决策门禁语义（gate.route）

```
route(query, l2_enabled, l1_probe):
  L1 充分 → L1（reason=l1_first）           # 即使 l2_enabled=True 也走 L1
  L2 关闭  → L1（reason=l2_disabled）
  L1 不足  → L2（reason=l1_insufficient）    # 交 L2，并尝试 JEV 改写
  L1 未知  → L2（reason=l1_unknown）         # FAIL-OPEN，标注 l1_checked=False
```

- **引用而非复制**：L1 充分性与 JEV 优先调用 34 的实现；不可用时退回安全默认（FAIL-OPEN）。
- 可通过 `l1_probe` 注入自定义判定，便于测试与替换。

## 边界（防重叠）

- 不接管 MCP 生命周期 → `47-MCP管理系统`
- 不加载插件 → `53-DSH插件模块`
- 不存提示词正文 → `57-Agent提示词工程`
- 不复制组件/技能实现 → `59-通用组件管理`

## 迁移说明

先在旧架构独立建域（本目录），仅注册与编排、零迁移；稳定后再并入新架构三层三链目录（`NEW_ARCH_DOMAIN_CATALOG` 增 60，域数 61→62）。
