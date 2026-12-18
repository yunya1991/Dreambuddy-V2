# 61 metrics 台账规则族漏计修复 · 五维验收报告

- 验收时间：2026-12-14 04 时（Asia/Shanghai）
- 验收对象：`metrics/collect.py::parse_registry` 只统计 GR-L、漏计 GR-F 与 GR-PIPE
- 关联 commit：无（按硬约束不 commit / 不 push）

## 五维证据矩阵

| 维度 | 状态 | 证据 | 备注 |
|---|---|---|---|
| 症状复测 | PASS | `repro_after.log`：新增测试通过；`observed=registry_total:24,active:20,draft:4` | 修复前同测试 RED：4 != 6 |
| 日志证据 | PASS | `repro_after.log` 的 CLI stdout 含 `observed=` 与 `observed_boundary=` 非空指标 | 工具型修复，以真实 CLI 输出为运行日志，不新增生产 logger |
| 回归测试 | PASS | `test.log`：`test_collect.py` 11 项通过；`make check` PASS；exit=0 | 61 原生 rules/metrics/boundary 套件均通过 |
| 影响面 | PASS | `fix.diff` 仅 2 个声明文件；`git diff --check` exit=0 | 未改台账、baseline floor、CI、实盘或云端 |
| 边界验证 | PASS | GR-L/GR-F/GR-PIPE 合法 ID 均接受；GR-ID、不完整 GR-F、未知 GR-UNKNOWN 均拒绝 | 另有既有测试覆盖表头与反引号内嵌 pipe |

## 范围外既有红灯

- 14-V15：4 个既有失败，与本修复无关，仍需人工判定测试陈旧或生产缺陷。
- C10：19 条白名单外 DB 直连，与本修复无关；收编或改实现需按授权流程处理。
- 因全仓并非全绿，本修复不更新 GUARDRAIL_REGISTRY 或 metrics/baseline_report.md。

## 验收结论

- 本最小修复五维全部通过。
- 结论仅覆盖 61 metrics 解析口径，不代表全仓 CI 全绿，不代表 OKA 候选可落地。

AI 验收：2026-12-14
用户确认：可选
