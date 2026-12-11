# rules/ · 61 原生 AST lint 规则

> 从 CLAUDE.md / SPEC 的高频 prose 约束中提炼出的**可机器判定**规则，每条带单测、可独立运行、可被 CI 接入。
> 与 `boundary/` 的关系：`boundary/boundaries.yaml` 声明"有哪些边界规则"，本子目录放"规则的真实检查器实现"。

## 规则清单

| 规则 ID | 文件 | 作用 | 状态 | CI 接入 |
|---|---|---|---|---|
| B-003 | [`no_sys_path_insert.py`](./no_sys_path_insert.py) | 禁止新增 `sys.path.insert`（存量白名单登记 / 单行 `# noqa: guard-sys-path` 豁免） | 检查器可运行 | **已接 blocking**：`l0-contracts.yml` ratchet step，白名单 [`sys_path_whitelist.tsv`](./sys_path_whitelist.tsv) 2220 行 |

## 运行

```bash
# 单测（make check 调用此条）
python3 -m pytest rules/tests -q

# 扫指定文件/目录
python3 rules/no_sys_path_insert.py path/to/file.py

# 扫全仓 + 机器可读
python3 rules/no_sys_path_insert.py --json

# 存量收编：刷新白名单基线（C10 同构）
python3 rules/no_sys_path_insert.py --write-whitelist

# CI 门禁：白名单外新增/超量 exit 1（l0-contracts.yml 调用此条）
python3 rules/no_sys_path_insert.py --ratchet
```

## ratchet 语义（与 C10 DB 直连门禁同构）

- 白名单外文件出现 `sys.path.insert` → 违规 exit 1；
- 白名单内文件 insert 数超登记值 → 违规 exit 1（**存量只减不增**）；
- 白名单内减少/收编的文件不影响结果（允许只减）；
- `# noqa: guard-sys-path` 豁免的调用不计入任何计数；
- 存量基线：`sys_path_whitelist.tsv`（TSV：`path<TAB>max_count`），收编/包化后删除对应行。

## 设计原则

- **AST 优先于正则**：精确识别调用节点，避免字符串/注释误报（对比 `grep sys.path.insert` 得 2802，AST 得 2710，差值即误报）。
- **noqa 豁免**：同一逻辑行（含跨行调用的任一物理行）含 `# noqa: guard-sys-path` 即豁免，与 ruff 惯例一致。
- **可测试**：`check_text(source, filename)` / `scan_path(path)` 纯函数可单测，不依赖仓库布局。
- **ratchet 而非清零**：存量技术债（中文编号目录名导致每个 test/script 手动插路径）不一次性清零，登记豁免后只拦新增。

## 新增规则的步骤

1. 在 [`../boundary/boundaries.yaml`](../boundary/boundaries.yaml) 声明规则（id / description / checker 指针 / status）。
2. 本目录新建 `<rule>.py`：实现 `check_text` + `scan_path` + `main` CLI，带 `--json`。
3. `tests/test_<rule>.py`：用 `tmp_path` 造正反例夹具，覆盖命中 / 豁免 / 不误报 / 语法错误不崩。
4. 在 [`../GUARDRAIL_REGISTRY.md`](../GUARDRAIL_REGISTRY.md) 登记 GR 条目（active 必须有 CI blocking 证据）。
