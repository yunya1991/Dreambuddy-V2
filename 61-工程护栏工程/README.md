# 61-工程护栏工程

> **定位**：五层工程护栏体系的**可执行落地模块**（横切工程层）。把散落在多处的护栏可执行资产收拢到一个有边界的归属地，服务于"后续代码开发工程系统"。
> **治理 SSoT（为什么/做什么）**：[`1-ARCHITECTURE/ENGINEERING_GUARDRAIL_SYSTEM.md`](../1-ARCHITECTURE/ENGINEERING_GUARDRAIL_SYSTEM.md) v1.1 —— 五层模型定义、设计原则、路线图、验收标准，**留在 1-ARCHITECTURE 不动**。
> **运营台账（规则清单）**：[`./GUARDRAIL_REGISTRY.md`](./GUARDRAIL_REGISTRY.md) —— 每条可机器判定规则的真实载体与证据。

## 与 1-ARCHITECTURE 的分工

| 位置 | 放什么 | 不放什么 |
|---|---|---|
| `1-ARCHITECTURE/ENGINEERING_GUARDRAIL_SYSTEM.md` | 治理决策文档（五层定义 / 原则 / 路线图 / 验收） | 可执行代码、运营数据 |
| `61-工程护栏工程/`（本模块） | 可执行资产、运营台账、度量采集 | 架构决策文档（留在 1-ARCHITECTURE） |

## 范围（什么进 61）

| 子目录（按需创建） | 内容 | 现状来源 |
|---|---|---|
| `rules/` | 自定义 AST lint 规则源码（从 CLAUDE.md 高频 prose 提炼，P1） | 新建 |
| `boundary/` | 模块边界契约（`boundaries.yaml` 机器可读声明 + AST 检查器；C10 DB 直连棘轮检查器） | 现散落在 `scripts/check_db_direct_imports.py`、`0-系统文档管理/db_direct_whitelist.tsv` |
| `ratchet/` | ratchet 基线配置（mypy / eslint / coverage 地板，只降不升） | 现散落在 `3.1-FRONTEND/eslint-baseline.json`、CI 内联 |
| `acceptance/` | 验收 harness（dream-acceptance-verify 的可执行部分，五维验收） | 现散落为 SKILL |
| `metrics/` | 护栏有效性度量采集（prose↓ / machine↑ 信号、CI 拦截次数、ratchet 收敛趋势） | 新建 |
| `GUARDRAIL_REGISTRY.md` | 规则运营台账 | 从 `1-ARCHITECTURE/` 迁入 |

## 当前结构（已建成）

```
61-工程护栏工程/
├── domain.yaml              # 域声明（layer=cross, chain=cross, owner=architecture）
├── AGENTS.md                # Agent 入口：什么时候来这里、边界、硬约束
├── Makefile                 # 统一入口：make check / metrics / ratchet / rules
├── README.md                # 本文件
├── GUARDRAIL_REGISTRY.md    # 规则运营台账（GR-L* 条目，active/draft + 证据）
├── INDEX.md                 # 全量护栏资产索引（现居位置 → 61 归属 → 迁移优先级）
├── boundary/                # 模块边界契约
│   ├── README.md
│   ├── boundaries.yaml      # B-001~B-004 机器可读声明（检查器指针 + 状态）
│   ├── checkers/            # B-001 原生检查器 + 存量白名单 36 行（CI blocking）
│   └── tests/               # B-001 单测（16 个）
├── ratchet/                 # 地板基线（只升不降）
│   ├── README.md
│   └── baselines.yaml       # 7 条地板：eslint 583 / db 白名单 288 / mypy 0 / collect 0 / 架构测试 1.0 / sys.path 2220 / 跨域 import 36
├── rules/                   # 原生 AST lint 规则（可运行 + 带单测）
│   ├── README.md
│   ├── no_sys_path_insert.py   # B-003：禁止新增 sys.path.insert（白名单 ratchet + # noqa: guard-sys-path 豁免）
│   ├── sys_path_whitelist.tsv  # B-003 存量基线 2220 行（CI l0-contracts.yml blocking）
│   └── tests/
│       └── test_no_sys_path_insert.py   # 13 个单测
├── acceptance/              # 五维验收入口
│   ├── README.md
│   └── checklist.md
└── metrics/                 # 体系进化指标采集（prose↓ / machine↑）
    ├── README.md
    ├── collect.py           # --check 快速校验 / 默认全量采集写报告
    └── baseline_report.md   # 第一个数据点（程序实时计算，无硬编码）
```

## 快速开始

```bash
cd 61-工程护栏工程
make check      # 本地全套门禁：规则单测 + 度量可运行（exit 0）
make metrics    # 采集进化指标，刷新 metrics/baseline_report.md
make ratchet    # 显示当前所有 ratchet 地板基线
make rules      # 跑自定义 lint 规则单测
```

## 自动应用链路（写代码即被拦）

护栏不靠人记，挂在两条既有通道上，**新增违规自动拦截**：

| 通道 | 时机 | 覆盖规则 | 行为 |
|---|---|---|---|
| **pre-commit**（`.pre-commit-config.yaml`） | `git commit` 前 | `g61-sys-path`（B-003）、`g61-cross-domain`（B-001） | 只校验暂存文件，白名单外新增即 `exit 1` **阻断提交** |
| **CI**（`.github/workflows/l0-contracts.yml`） | push / PR → main、develop | C10 DB 直连、B-003、B-001 | 全仓 ratchet，`exit 1` 变红阻断合并 |

本地手动全量校验（等价 CI）：

```bash
pre-commit run --all-files          # 全部 hook（ruff/black/secret/61 两闸）
pre-commit run g61-ratchet-all      # 仅 61 三闸全仓（C10 + B-003 + B-001）
pre-commit run g61-self-check       # 61 自检：单测 + metrics 可运行
```

**被拦后的三种处置**（按优先级）：

1. **改实现**（首选）：新代码改用合法导入（包化模块 / 契约层 / 共享包），不带 `sys.path.insert`、不跨域引 `scripts/`。
2. **单行豁免**：确需保留时行尾加 `# noqa: guard-sys-path`（仅 B-003 有效，会被审计看见）。
3. **基线收编**（最后）：`cd 61-工程护栏工程 && python3 rules/no_sys_path_insert.py --write-whitelist`（B-001 同法），并同步 `ratchet/baselines.yaml` 地板值。收编等于承认技术债，须在台账留痕。

> 门禁只拦**新增**：存量已在白名单内放行，白名单只减不增。

## 明确不进 61（留在原位）

- `.github/workflows/*.yml` —— CI workflow 是 GitHub 惯例位置，不动；61 只提供 workflow 调用的脚本/规则
- `pyproject.toml` —— 工具配置单一入口，不动
- `1-ARCHITECTURE/ENGINEERING_GUARDRAIL_SYSTEM.md` —— 治理 SSoT 文档，不动
- 各业务域自身的测试 / 类型注解 —— 留在域内，61 只提供门禁规则与检查器

## 边界（防反向依赖）

- **业务域不得 import 61 的实现**：61 是工程治理工具，通过 CI / pre-commit / make guard 调用，不是业务运行时依赖。
- **61 不得持有任何业务逻辑**：只做静态检查、边界校验、度量采集。
- 边界契约当前用 `boundary/boundaries.yaml` 声明（import-linter 因顶层中文编号目录名非合法包名而不适用，P1 再评估包化后接入）：`61` 属被治理的横切模块，禁止业务域反向依赖。

## 归属

在 [3+3 架构模块映射](../1-ARCHITECTURE/3+3架构模块映射.md) 中归类为**横切基础设施**（与 33-REA、45-评测、44-三端同类），不属于 L0/L1/L2 任何一层，也不属于三条能力链。
