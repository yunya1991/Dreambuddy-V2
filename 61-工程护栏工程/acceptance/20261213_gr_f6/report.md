# GR-F6 优化防过拟合门禁 — 落地报告

- 日期：2026-12-13
- 对象：双层护栏 SPEC §2.2 GR-F6「优化防过拟合门禁」
- 工作区：dreambuddy-v2（本地，未 commit / 未 push）
- 硬约束遵守：recall 已执行；测试全绿才更新台账；未写生产表 / 未触碰实盘

## 1. 本轮变更

| 文件 | 变更 |
|---|---|
| `45-评测系统/core/optimization_gate.py` | 新增 `judge(journal)`：参数优化 journal 的统计三态裁决（pass/reject/insufficient-evidence），复用 `evaluators/finance/backtest.py` 的 `PBO_MAX`/`MIN_WF_FOLDS`，不重复定义阈值 |
| `45-评测系统/api/cli.py` | 新增 `evalctl optimize-gate --journal <json> [--out <json>]`，退出码 0=pass / 2=reject / 3=insufficient-evidence / 4=error |
| `45-评测系统/tests/unit/test_optimization_gate.py` | 新增 15 项单测（三态 + 各规则负向 + schema + CLI） |
| `61-工程护栏工程/GUARDRAIL_REGISTRY.md` | 新增 GR-F6 台账行（active） |
| `1-ARCHITECTURE/SPEC-...v0.1.md` / `reviews/REVIEW-...md` | 同步 GR-F2（F-H8 收口）与 GR-F6 状态 |

## 2. 门禁规则（三态）

1. `n_trials` 未登记（≤0）→ reject（数据窥探）
2. `selection_split=="oos"`（在测试集选参）→ reject
3. PBO 缺失 → insufficient；PBO>0.50 → reject
4. `walk_forward_folds < 5` → insufficient
5. 无任何样本外确认 → insufficient
6. 样本内最优参数 IS>0 且 OOS≤0 → reject（典型过拟合）；IS 最优缺 OOS → insufficient

裁决优先级：reject > insufficient-evidence > pass；只有 pass 允许晋级参数。

## 3. 验证

- 聚焦：`tests/unit/test_optimization_gate.py` → **15 passed**
- 全量：`tests/unit tests/contract tests/test_export_verdicts.py` → **765 passed / 2 skipped**（2 skip 为未设置 `EVAL_PG_DSN` 的既有 PG 集成）
- 静态：`ruff check` + `black --check` 三文件 → 通过

## 4. 边界与待接（未硬闯）

- 本门禁是「裁决入口」，真实 journal 需由 13 域贝叶斯搜索（`13-通用风控模块/core/exit_optimization.py`）等优化器产出后调用；尚未接线到具体优化器/晋级脚本。
- 未把 GR-F6 凭证接入 `deploy/preflight-eval-gate.sh`（与 GR-F3 的 eval_id 凭证链解耦，避免语义混淆）；如需部署侧双门禁，另行设计。
- 未 commit / 未 push（用户未要求）。

## 5. 复现命令

```bash
cd 45-评测系统 && python3 -m pytest tests/unit/test_optimization_gate.py -v
cd 45-评测系统 && python3 -m pytest tests/unit tests/test_export_verdicts.py -q
cd 45-评测系统 && python3 -m evalctl optimize-gate --journal <journal.json> --out <report.json>; echo rc=$?
```

## 6. 13 域优化器接入（2026-12-13 追加）

| 文件 | 变更 |
|---|---|
| `13-通用风控模块/core/gr_f6_adapter.py` | 新增：把优化/WF 证据映射为 GR-F6 journal（`build_journal`/`journal_from_optimization`/`journal_from_walk_forward`），并以子进程调用 45 `optimize-gate`（跨域走 CLI 契约，不 import 45 内部模块；执行异常 fail-closed） |
| `13-通用风控模块/scripts/optimize_exit_params.py` | `run_optimization(gr_f6=, eval_root=)` + CLI `--gr-f6/--eval-root`：产出后附加 `gr_f6` 裁决 |
| `13-通用风控模块/scripts/exit_training_pipeline.py` | `run_pipeline(gr_f6_mode=off/advisory/enforce)` + train CLI `--gr-f6`：WF pass 后附加裁决；`enforce` 非 pass 拒绝晋影子；默认 off 不改既有行为 |
| `13-通用风控模块/tests/test_gr_f6_adapter.py` | 新增 8 项（journal 映射 + stub 跨域协议 pass/reject/不一致 fail-closed + 缺 eval_root fail-closed） |

**验证**：13 全域 `cd 13-通用风控模块 && python -m pytest tests/ -q` 全绿（含新增 8 项）；真实跨域冒烟——构造达标 journal → `pass/allowed=True/rc=0`；13 全样本优化结果 → `insufficient-evidence`（`f6_pbo_missing / f6_folds_low:0 / f6_no_oos_confirmation / f6_winner_oos_missing`）。

**已补齐（2026-12-13）**：13 侧新增 `core/exit_optimization.py::cscv_pbo`（CSCV 过拟合概率，分块指标矩阵，奇数块自动截断）并将 `run_walk_forward` 折数放宽至 ≥4（pipeline 默认改为 5 折）；`exit_training_pipeline._gr_f6_decision` 以「最终搜索试次 × 各折 OOS 指标」计算真实 PBO 与对齐的 IS/OOS 证据（同一参数集天然匹配，供「IS 最优 OOS 塌陷」判定）。`--gr-f6 enforce` 现具备 pass 充分条件：数据有利即 pass，过拟合（PBO>0.5 或 IS 最优 OOS 塌陷）则 reject。验证：`cscv_pbo` 单测（dominant=0.0 / 反相关=1.0 / 截断 / 异常）；`enforce` pass/reject 集成测试（stub 门禁）；13 全域 232 passed。
