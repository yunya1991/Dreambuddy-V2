# 61 护栏体系进化指标 · 基线报告

> 生成时间：2026-12-14T10:06:46+08:00  
> 口径：所有数字由 `metrics/collect.py` 程序实时采集，无硬编码。本文件是趋势观测的第一个数据点。

## 一、核心指标（prose ↓ / machine ↑）

| 指标 | 数值 | 口径说明 |
|---|---|---|
| 机器规则总数（台账 GR 条目） | 24 | 解析 GUARDRAIL_REGISTRY.md 表行数 |
| └ active（已落地有证据） | 22 | 状态列为 active |
| └ draft（待解除阻塞） | 2 | 状态列为 draft |
| 原生 AST 规则模块 | 1 | rules/*.py（不含 tests） |
| 原生规则单测 | 22 个函数 / 1 文件 | rules/tests/test_*.py |
| boundary 声明规则 | 4 | boundary/boundaries.yaml |
| ratchet 地板基线 | 7 | ratchet/baselines.yaml |
| prose 约束行数（代理指标） | 17 | 根 CLAUDE.md 命中 必须/禁止/不得/上限/下限/阈值 的行数 |
| B-003 存量违规（sys.path.insert） | 2710 | 全仓 AST 实扫，已扣 noqa 豁免；0 处豁免 |
| CI workflow 总数 / 护栏相关 | 22 / 7 | .github/workflows/*.yml |

## 二、ratchet 地板明细（只升不降）

| 指标 | floor | 位置 | 关联规则 |
|---|---|---|---|
| ESLint error 数 | 583 | `3.1-FRONTEND/eslint-baseline.json` | GR-L1-002 |
| DB 直连白名单行数 | 288 | `0-系统文档管理/db_direct_whitelist.tsv` | GR-L0-001 |
| mypy error 数（dreamos shared + core/sense） | 0 | `.github/workflows/ci.yml mypy job` | GR-L1-001 |
| 根 pytest --collect-only 错误数 | 0 | `根 pyproject.toml + conftest.py` | GR-L2-001 |
| DreamOS 架构测试通过率 | 1.0 | `1-ARCHITECTURE/dreamos-tests` | GR-L2-007 |
| sys.path.insert 白名单登记行数（B-003） | 2220 | `61-工程护栏工程/rules/sys_path_whitelist.tsv` | GR-L0-002 |
| 跨域 scripts/_internal import 白名单登记行数（B-001） | 36 | `61-工程护栏工程/boundary/checkers/cross_domain_whitelist.tsv` | GR-L0-003 |

## 三、boundary 规则状态

| ID | 描述 | 状态 | 检查器 |
|---|---|---|---|
| B-001 | 业务域不得 import 其他域的 scripts/ 或 *_internal 模块 | active | `61/boundary/checkers/check_cross_domain_scripts.py` |
| B-002 | 59 通用组件不得反向依赖主系统 | active | `59-通用组件管理/tools/check_boundaries.py` |
| B-003 | 禁止新增 sys.path.insert（sys.path 操作必须登记豁免） | active | `61/rules/no_sys_path_insert.py` |
| B-004 | 3.1-FRONTEND 不得直连 DB（前端路由边界） | active | `3.1-FRONTEND check:boundary` |

## 四、解读与行动

- **machine ↑**：当前 active 规则 22 条，draft 2 条。draft 清零（尤其 GR-L2-001 受 14-V15 套件红灯阻塞）是下一阶段杠杆。
- **存量待治理**：B-003 当前 2710 处违规、0 处豁免。以 ratchet 节奏分批加 `# noqa: guard-sys-path` 登记存量，再把检查器接入 CI blocking 拦新增——一次性清零会冲击 2261 个文件，不可行。
- **prose ↓（代理）**：CLAUDE.md 硬约束关键词行 17 行。能落成 machine 规则的应从 prose 删除并登记到台账（规则向上迁移原则）。

## 五、GR-F4 有效性 metrics（拦截率 / 返工率代理 / 白名单递减）

| 指标 | 数值 | 口径说明 |
|---|---|---|
| SES 裁决总数 / 拦截数 / 拦截率 | 8 / 6 / 0.75 | eval_store.json reports；拦截=非 PASS（BLOCK 1 + INCONCLUSIVE 5 + OTHER 0），PASS 2 |
| 账本 backlog 总数 / 返工率代理 | 12 / 0.6667 | progress_ledger.json；(blocked 3 / done 4 / rejected 5)；返工率=(rejected+blocked)/总数【代理指标】，attempt 累计 10 |
| B-003 白名单数据行数 | 2220 | sys_path_whitelist.tsv 非注释行；D2 只减不增，递减趋势由历史报告对比观测 |

## 六、数据来源与口径声明

- `prose_keyword_lines` 是**代理指标**（关键词行数 ≠ 精确规则条数），只用于观察趋势，不作 KPI 考核。
- `b003_violations` 为 AST 真实调用计数（对比 `grep` 得 2802 行，AST 得本值，差值为字符串/注释误报）。
- 本报告每次 `make metrics` 或 `python3 metrics/collect.py` 重算覆盖，作为趋势序列的数据点。
