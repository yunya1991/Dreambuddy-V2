# ratchet/ · 地板基线登记

> 对应护栏体系 **§1 原则 6（ratchet 只升不降）**：覆盖率、违规数、边界规则数均设地板，只允许改进，不允许倒退。存量问题不一次性清零，用 ratchet 逐步收敛。
>
> 本目录只**登记基线**（指针），不实现 ratchet 校验逻辑——校验复用各域现有脚本。下降后动作见下表。

## 基线清单

见 [`baselines.yaml`](./baselines.yaml)。当前 7 条地板：

| 指标 | 地板 | 位置 | 下降后动作 |
|---|---|---|---|
| ESLint error | 583 | `3.1-FRONTEND/eslint-baseline.json` | 下调 `errors` 值 |
| DB 直连命中（白名单行数） | 288 | `0-系统文档管理/db_direct_whitelist.tsv` | 收编后删除对应行 |
| mypy error（dreamos shared+core/sense） | 0 | `.github/workflows/ci.yml` mypy job | 不得回升（新增即失败） |
| 根 pytest collect 错误 | 0 | 根 `pyproject.toml` + `conftest.py` | 不得回升 |
| DreamOS 架构测试通过率 | 1.0 | `1-ARCHITECTURE/dreamos-tests` | 不得回红 |
| sys.path.insert 白名单行数（B-003） | 2220 | `61-工程护栏工程/rules/sys_path_whitelist.tsv` | 包化/收编后删除对应行 |
| 跨域 import 白名单行数（B-001） | 36 | `61-工程护栏工程/boundary/checkers/cross_domain_whitelist.tsv` | 收编（改走契约层）后删除对应行 |

## 现有 ratchet 执行器（登记，不搬移）

- ESLint ratchet：[`3.1-FRONTEND/scripts/eslint-ratchet.mjs`](../../3.1-FRONTEND/scripts/eslint-ratchet.mjs)（对应 GR-L1-002）
- DB 直连 ratchet：[`scripts/check_db_direct_imports.py --ratchet`](../../scripts/check_db_direct_imports.py)（对应 GR-L0-001）

## 待建（P1）

- 覆盖率 ratchet：新增行覆盖率 ≥0.80 的地板（对齐 45 E-H4），CI 侧校验
- mypy ratchet 扩面：从 dreamos shared+core/sense 逐步扩到 14/13/12/11 核心
- `make ratchet` 显示当前所有地板（已接入 Makefile）
