# GUARDRAIL REGISTRY — prose → 机器校验台账

> **定位**：登记每一条"可机器判定"的工程规则与其真实载体，作为《五层工程护栏体系》v1.1 §5 的落地台账。
> **单一目标**：prose 规则条数 ↓、机器规则条数 ↑。新增 prose 前先查本台账，能落成 lint/test/CI 的不写 prose。
> **维护**：每条规则必须有真实命令可复现；状态为 `active` 的必须有 CI blocking 证据。

## 字段

| 字段 | 说明 |
|---|---|
| `GR-ID` | 规则唯一编号（`GR-<层>-<序号>`） |
| 层 | L0 / L1 / L2a / L2b / L3 / L4 |
| 规则 | 一句话描述 |
| 载体 | 代码结构 / ruff / mypy / pytest / eslint / CI workflow / 脚本 |
| 来源 prose | 迁移前所在的 CLAUDE.md / SPEC 条目（迁移后应从 prose 删除） |
| 阻断性 | blocking / ratchet / advisory |
| 状态 | draft / active / ratchet / deprecated |
| 证据 | 本地/CI 可复现的命令与结果 |

---

## 台账

| GR-ID | 层 | 规则 | 载体 | 来源 prose | 阻断性 | 状态 | 证据 |
|---|---|---|---|---|---|---|---|
| GR-L2-001 | L2a | 核心白名单测试必须 blocking | `ci.yml` quality-gate 纳入 test | 护栏 §2 L2 | blocking | **draft**（受阻：14-V15 套件 3 红） | `pytest 14-V15经典马丁策略/tests` → 3 failed |
| GR-L2-002 | L2b | 新增行覆盖率 ≥0.80（按 base_sha 自算） | 45 工程类评测器 | 45 SPEC E-H4 | blocking | draft | 45 评测器已实现，CI 待接 |
| GR-L2-003 | L2b | 秘密泄露命中即失败 | secret scan + 45 | 45 SPEC E-H1 | blocking | active | `.github` secret scan + 45 E-H1 |
| GR-L2-004 | L2b | 依赖 CRITICAL=0；HIGH 且有修复版本=0 | 45 工程类评测器 | 45 SPEC E-H2 | blocking | draft | 45 评测器已实现 |
| GR-L2-005 | L2b | commit ↔ build_digest ↔ SBOM 三方一致 | 45 工程类评测器 | 45 SPEC E-H3 | blocking | draft | 45 评测器已实现 |
| GR-L2-006 | L2b | CI 无旁路痕迹（`\|\| true` / `--exit-code 0` / 未登记 skip） | 45 旁路痕迹检测 | 45 SPEC E-H5 | blocking | draft | 45 评测器已实现 |
| GR-L2-007 | L2a | DreamOS 内核（S/A/C/G）+ C0-C8 架构测试 blocking | `.github/workflows/p0-architecture.yml` | 护栏 §3 A3 | blocking | **active** | `pytest dreamos-tests dreamos/capabilities/trading/nodes/tests` 全绿 |
| GR-L2-008 | L2a | 45 自测 + 契约测试 blocking（根门禁） | `.github/workflows/45-verify.yml` | 护栏 §3 A5 | blocking | **active** | `pytest tests/unit tests/contract` exit 0 |
| GR-L2-009 | L2a | 44 共享契约 + C10 直连 ratchet blocking | `.github/workflows/p0-architecture.yml` | 护栏 §3 A1 | blocking | **active** | `pytest 44-.../shared/tests` 全绿；`--ratchet` exit 0 |
| GR-L2-010 | L2a | MCP shell 契约 blocking | `.github/workflows/p0-architecture.yml` | 护栏 §3 A2 | blocking | **active** | `pytest mcp_shells` 全绿（1 条有意 skip） |
| GR-L0-001 | L0 | 禁止新增 DB 直连（sqlite3/psycopg2/pg8000） | `scripts/check_db_direct_imports.py --ratchet` + 白名单 | SPEC-L0 §6 C10 | ratchet | **active** | 白名单 288 行；2026-12-11 收编 WP-R3 测试与八维健康矩阵新文件后实测 ratchet **exit 0** |
| GR-L0-002 | L0 | 禁止新增 sys.path.insert（B-003） | `61-工程护栏工程/rules/no_sys_path_insert.py --ratchet` + `rules/sys_path_whitelist.tsv` + `l0-contracts.yml` | 护栏 §2 L0 / B-003 | ratchet | **active** | 22 单测全绿；白名单 2220 行；2026-12-11 实测：全仓 exit 0 / 新文件 exit 1 / 超量 exit 1；CI 已接 blocking |
| GR-L0-003 | L0 | 业务域不得 import 其他域 scripts/ 或 *_internal（B-001） | `61-工程护栏工程/boundary/checkers/check_cross_domain_scripts.py --ratchet` + `cross_domain_whitelist.tsv` + `l0-contracts.yml` | 护栏 §2 L0 / B-001 | ratchet | **active** | 16 单测全绿；白名单 36 行（43 处存量）；2026-12-11 实测：全仓 exit 0 / new_import exit 1 / count_exceeded exit 1；CI 已接 blocking |
| GR-L1-001 | L1 | mypy 核心目录严格（基线 0 错） | `.github/workflows/ci.yml` mypy job | 护栏 §2 L1 | blocking | **active** | `mypy dreamos/shared dreamos/core/sense` → 0 errors（33 files） |
| GR-L1-002 | L1 | eslint 前端检查（只降不升） | `3.1-FRONTEND/eslint.config.mjs` + `scripts/eslint-ratchet.mjs` + `ci.yml` | 护栏 §2 L1 / §6 P0③ | ratchet | **active** | 基线 583 error；`node scripts/eslint-ratchet.mjs` exit 0 |
| GR-L1-003 | L1 | ruff + black 阻断 | `ci.yml` lint job | CLAUDE.md | blocking | active | `ruff check .` + `black --check .` |
| GR-L4-001 | L4 | PR 必须填结构化摘要 | `.github/pull_request_template.md` | 护栏 §2 L4 | advisory | **active** | 模板已含「意图/AC→测试/风险/回滚」段（文件存在，路径小写） |

---

## 当前 ratchet 基线（只降不升）

| 指标 | 基线 | 位置 | 下降后动作 |
|---|---|---|---|
| ESLint error | 583 | `3.1-FRONTEND/eslint-baseline.json` | 下调 `errors` 值 |
| DB 直连命中 | 288 行登记 | `0-系统文档管理/db_direct_whitelist.tsv` | 收编后删除对应行 |
| 根 pytest collect 错误 | 0 | `pyproject.toml` + 根 `conftest.py` | 不得回升 |
| DreamOS 架构测试 | 全绿 | `1-ARCHITECTURE/dreamos-tests` | 不得回红 |
| mypy error（DreamOS shared+core/sense） | 0 | `.github/workflows/ci.yml` mypy job | 不得回升（新增即失败） |

## 待解除阻塞（进入下一阶段前必须清零）

1. **GR-L2-001**：`14-V15经典马丁策略/tests` 3 红（`test_v15_exit_shadow` 2 项、`test_v15_suite` 循环导入 1 项）。修绿后方可把 `ci.yml` 核心白名单 test 改 blocking 并纳入 quality-gate。
2. ~~**GR-L0-001**~~（2026-12-11 已处置）：WP-R3 测试文件 2 处 `sqlite3.connect` 属测试夹具合法用途，遵循 104 条 tests 登记先例，`--write-whitelist` 收编（286→287 行），ratchet 复绿 exit 0。

---

**最后更新**：2026-12-11
