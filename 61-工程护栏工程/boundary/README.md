# boundary/ · 模块边界契约

> 对应护栏体系 **L0 代码库**：从结构上消除错误发生的可能。本目录登记模块间的硬边界规则，并对接现有检查器。

## 边界规则声明（机器可读）

见 [`boundaries.yaml`](./boundaries.yaml)。当前声明 4 条硬边界（对齐护栏文档 §2 L0 设计）：

| ID | 规则 | 检查器 | 状态 |
|---|---|---|---|
| B-001 | 业务域不得 import 其他域的 `scripts/` 或 `*_internal` | [`checkers/check_cross_domain_scripts.py`](./checkers/check_cross_domain_scripts.py) + 白名单 36 行 | active（CI blocking） |
| B-002 | 59 通用组件不得反向依赖主系统 | 59 域 `check_boundaries.py`（域内自治） | active（在 59） |
| B-003 | 禁止新增 `sys.path.insert`（继承 C10 口径） | [`rules/no_sys_path_insert.py`](../rules/) + 白名单 2219 行 + [`scripts/check_db_direct_imports.py`](../../scripts/check_db_direct_imports.py) | active（CI blocking） |
| B-004 | 3.1-FRONTEND 不得直连 DB | 前端 `check:boundary`（域内自治） | active（在前端） |

## 现有检查器（登记，不搬移）

- C10 DB 直连棘轮：[`scripts/check_db_direct_imports.py --ratchet`](../../scripts/check_db_direct_imports.py) + 白名单 [`0-系统文档管理/db_direct_whitelist.tsv`](../../0-系统文档管理/db_direct_whitelist.tsv)（对应 GR-L0-001）
- secret scan：[`scripts/precommit_secret_scan.py`](../../scripts/precommit_secret_scan.py)（对应 GR-L2-003）

## 61 原生检查器

- **B-001** [`checkers/check_cross_domain_scripts.py`](./checkers/check_cross_domain_scripts.py)：AST 提取 import → 文件系统解析归属（本域能解析=合法；本域无而他域有=跨域违规附证据；双方无=unknown 不报防误报）。`--ratchet` 白名单门禁已接 `l0-contracts.yml` blocking；存量 43 处（36 key）登记于 [`checkers/cross_domain_whitelist.tsv`](./checkers/cross_domain_whitelist.tsv)，收编后 `--write-whitelist` 刷新。
- **B-003** [`../rules/no_sys_path_insert.py`](../rules/no_sys_path_insert.py)：见 rules/README。

## 迁移计划

- **P1**：把 `check_db_direct_imports.py` 重构为 61 原生检查器，保留 `scripts/` 兼容指针
- **存量收编**：B-001 43 处跨域 import（多为各域引用 11-易经推理系统 scripts/memory_l4）应逐步改走契约层/共享包，白名单只减不增

## 为什么不用 import-linter

dreambuddy 顶层目录是中文编号名（如 `14-V15经典马丁策略`），不是合法 Python 包名，`import-linter` 的 `root_packages` 机制无法直接覆盖。因此边界检查采用自定义 AST 脚本模式（与现有 `check_db_direct_imports.py` 一致），规则声明放在 `boundaries.yaml` 供检查器消费。
