# 61 域 · 护栏资产索引

> 全量护栏资产的"现居位置 → 61 归属 → 迁移优先级"登记表。
> **原则**：不强行搬移现有资产（避免破坏 CI），先登记收拢，按优先级逐步迁移。
> 迁移优先级：`P0-不动`（现位置正确，61 只登记指针）/ `P1-收拢`（迁入 61，保留原位兼容指针）/ `P2-重构`（重构为 61 原生实现）。

## 规则运营台账

| 台账 | 位置 | 说明 |
|---|---|---|
| GUARDRAIL REGISTRY | [`./GUARDRAIL_REGISTRY.md`](./GUARDRAIL_REGISTRY.md) | 每条可机器判定规则的载体/状态/证据（prose→机器迁移清单） |

## L0 代码库 · 边界契约

| 资产 | 现居位置 | 61 归属 | 优先级 | 对应规则 |
|---|---|---|---|---|
| C10 DB 直连棘轮检查器 | [`scripts/check_db_direct_imports.py`](../scripts/check_db_direct_imports.py) | `boundary/` | P1-收拢 | GR-L0-001 |
| DB 直连白名单 | [`0-系统文档管理/db_direct_whitelist.tsv`](../0-系统文档管理/db_direct_whitelist.tsv) | `boundary/` | P1-收拢 | GR-L0-001 |
| Python 模块边界契约 | 新建（本域） | [`boundary/boundaries.yaml`](./boundary/boundaries.yaml) | 已建 | 护栏 §2 L0 |
| 59 域边界校验 | [`59-通用组件管理/tools/check_boundaries.py`](../59-通用组件管理/tools/check_boundaries.py) | 留在 59（域内自治） | P0-不动 | — |
| 前端路由边界 | `3.1-FRONTEND` check:boundary | 留在前端 | P0-不动 | — |
| secret scan（pre-commit） | [`scripts/precommit_secret_scan.py`](../scripts/precommit_secret_scan.py) | `boundary/`（安全扫描） | P1-收拢 | GR-L2-003 |
| sys.path.insert 白名单（B-003） | 新建（本域） | [`rules/sys_path_whitelist.tsv`](./rules/sys_path_whitelist.tsv) | 已建（2220 行，CI blocking） | GR-L0-002 |
| 跨域 import 检查器 + 白名单（B-001） | 新建（本域） | [`boundary/checkers/check_cross_domain_scripts.py`](./boundary/checkers/check_cross_domain_scripts.py) | 已建（36 行基线，CI blocking） | GR-L0-003 |

## L1 静态分析 · ratchet 基线

| 资产 | 现居位置 | 61 归属 | 优先级 | 对应规则 |
|---|---|---|---|---|
| ruff / black / mypy 配置 | 根 [`pyproject.toml`](../pyproject.toml) | `ratchet/`（登记基线） | P0-不动 | GR-L1-001/003 |
| mypy CI job | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | 留在 CI | P0-不动 | GR-L1-001 |
| eslint 配置 + ratchet | [`3.1-FRONTEND/eslint.config.mjs`](../3.1-FRONTEND/eslint.config.mjs) + `scripts/eslint-ratchet.mjs` + `eslint-baseline.json` | `ratchet/`（登记基线） | P0-不动 | GR-L1-002 |
| 自定义 AST lint 规则 | 新建（本域） | [`rules/`](./rules/) | 已建 | 护栏 §2 L1 |
| ratchet 地板登记 | 新建（本域） | [`ratchet/baselines.yaml`](./ratchet/baselines.yaml) | 已建 | 护栏 §1 原则 6 |

## L2 验证 · CI 门禁

| 资产 | 现居位置 | 61 归属 | 优先级 | 对应规则 |
|---|---|---|---|---|
| 核心白名单 test | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | 留在 CI（61 登记） | P0-不动 | GR-L2-001 |
| 架构层测试（A1-A3/A5） | [`.github/workflows/p0-architecture.yml`](../.github/workflows/p0-architecture.yml) | 留在 CI | P0-不动 | GR-L2-007/009/010 |
| 45 自测 + 契约 | [`.github/workflows/45-verify.yml`](../.github/workflows/45-verify.yml) | 留在 CI | P0-不动 | GR-L2-008 |
| SBOM/构建溯源证据门禁 | 新建（本域）[`supply_chain/provenance_gate.py`](./supply_chain/provenance_gate.py) + [选型决策记录](./acceptance/20261214_gr_l2_005_sbom_toolchain/DECISION.md) | `supply_chain/` | P1（工具链已实测；CI blocking/根密钥待授权） | GR-L2-005 |
| 59 域验证 | [`.github/workflows/59-verify.yml`](../.github/workflows/59-verify.yml) | 留在 CI | P0-不动 | — |
| L0 契约 | [`.github/workflows/l0-contracts.yml`](../.github/workflows/l0-contracts.yml) | 留在 CI | P0-不动 | — |
| 漂移守卫 | [`.github/workflows/drift-guard.yml`](../.github/workflows/drift-guard.yml) | 留在 CI | P0-不动 | L4 回流 |
| 45 工程类评测器（L2b） | [`45-评测系统/evaluators/engineering/`](../45-评测系统/) | 留在 45（口径 SSoT） | P0-不动 | GR-L2-002~006 |

## L3 Prose · L4 Review

| 资产 | 现居位置 | 61 归属 | 优先级 | 对应规则 |
|---|---|---|---|---|
| CLAUDE.md 硬约束 | 根 [`CLAUDE.md`](../CLAUDE.md) | 留在根（prose 入口） | P0-不动 | L3 |
| 五维验收 SKILL | [`1-ARCHITECTURE/skills/dream-acceptance-verify/SKILL.md`](../1-ARCHITECTURE/skills/dream-acceptance-verify/SKILL.md) | `acceptance/`（登记入口） | P0-不动 | L4 验收 |
| PR 模板 | 已存在（小写路径） | [`.github/pull_request_template.md`](../.github/pull_request_template.md) | 留在 .github | 已建 | GR-L4-001 |
| 三端评审 | `44-三端协作架构系统` | 留在 44 | P0-不动 | L4 |
| review 回流机制 | 新建（61 metrics 采集"可机器化问题占比"） | [`metrics/`](./metrics/) | 已建 | 护栏 §1 原则 5 |

## 度量

| 资产 | 现居位置 | 61 归属 | 优先级 |
|---|---|---|---|
| 体系进化指标采集 | 新建（本域） | [`metrics/collect.py`](./metrics/collect.py) | 已建 |
| 基线报告 | 新建（本域） | [`metrics/baseline_report.md`](./metrics/baseline_report.md) | 已建 |
