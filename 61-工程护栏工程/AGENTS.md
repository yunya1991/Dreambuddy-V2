# 61-工程护栏工程 · Agent 入口

**一句话**：五层工程护栏体系的可执行落地模块。管"代码如何被生产出来才可信"——lint 规则、边界契约、ratchet 基线、验收登记、进化度量。**治理决策在 1-ARCHITECTURE，本域只放可执行资产。**

## 什么时候来这里

- 要新增/修改一条工程规则（lint / 边界 / ratchet）→ 查 `GUARDRAIL_REGISTRY.md`，在对应子系统落地
- 要跑本地全套门禁 → `make check`
- 要看体系是否在进化（prose↓ machine↑）→ `make metrics` 或看 `metrics/baseline_report.md`
- 要确认某条护栏资产现在在哪、归谁管 → 查 `INDEX.md`
- 要走五维验收 → 看 `acceptance/checklist.md`（执行用 dream-acceptance-verify SKILL）

## 边界（不要越界）

| 事项 | 归属 |
|---|---|
| 治理决策文档（五层定义/原则/路线图） | `1-ARCHITECTURE/ENGINEERING_GUARDRAIL_SYSTEM.md`（本域只引用） |
| CI workflow 本体 | `.github/workflows/`（本域只登记指针，不持有） |
| 工具配置单一入口 | 根 `pyproject.toml`（本域只登记基线） |
| L2b 评测口径与执行 | `45-评测系统`（本域只接入与登记，不重复定义） |
| 各业务域自身的测试/类型注解 | 留在域内（本域只提供门禁规则与检查器） |

## 核心文件

- `domain.yaml`：域声明（layer=cross, chain=cross）
- `Makefile`：统一入口（`make check` / `make metrics` / `make ratchet`）
- `GUARDRAIL_REGISTRY.md`：规则运营台账（每条规则的载体/状态/证据）
- `INDEX.md`：全量护栏资产索引
- `boundary/`：模块边界契约（import-linter）
- `ratchet/`：地板基线登记
- `rules/`：自定义 AST lint 规则（带单测）
- `acceptance/`：五维验收清单入口
- `metrics/`：体系进化指标采集

## 硬约束（继承护栏体系 §1）

- 规则向上迁移：能代码层消灭的不写 lint，能 lint 的不写测试，能测试的不写 prose
- 每条机器规则必须有真实命令可复现；台账状态为 active 的必须有 CI blocking 证据
- ratchet 只升不降：存量问题不一次性清零，逐步收敛
