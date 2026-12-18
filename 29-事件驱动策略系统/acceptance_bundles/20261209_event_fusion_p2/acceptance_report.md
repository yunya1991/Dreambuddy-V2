# 29 时序融合 P2 验收报告

## 基本信息

- 验收对象：PM 场景证据超时修复、事件级缓存、三系统评分编排与真实云端运行。
- 验收时间：2026-12-09 02:44 CST。
- 本地提交：`3fafdcd0a6`、`83e85fead2`。
- 云端部署提交：`ee2bb0c5fa`、`564ddf0dd8`（部署分支仅含 29 域改动）。
- 技术依据：`TECHNICAL_DESIGN-时序融合预测与42-50双通道-v0.1.md` §3.3、§5、§7。

## 五维证据矩阵

| 维度 | 状态 | 证据 | 备注 |
|---|---|---|---|
| 症状复测 | PASS | `repro_after.log`：`observed=cloud_pipeline_exit=0`、nightly 9 步、无 failed_step | 原 evidence 单步 >600s；修复后独立复测 0.44s，完整 nightly 79.62s |
| 日志/运行证据 | PASS | 云端 CLI JSON + `event_cycle_nightly_last_run.json` + `event_fusion_scoring_report.json` | fusion 输入 21/21/7/2527；评分真实执行并写报告；成熟 outcome=0 时 comparison=null |
| 回归测试 | PASS | `test.log`：106 passed in 12.74s，exit=0 | 云端同一组 106 项亦 exit=0 |
| 影响面 | PASS | `fix.diff`：6 个 29 域文件，604 insertions、48 deletions | 未带入本地其他 23 域提交；未改 22 live 消费端，未重启交易服务 |
| 边界验证 | PASS | 重复 outcome、空/非法最新报价、未来报价、跨 bucket 缓存、不可用 fusion、跨快照 evidence、未成熟 case | 均有 RED→GREEN 或回归覆盖 |

## 生产产物

- `event_scenario_evidence.json`：7 条，全部来自 prediction_market。
- `event_fusion_state.json`：mode=shadow；21 targets / 6 available / 15 unavailable / 6 degraded。
- 不可用原因：14 `scenario_evidence_unavailable`，1 `scenario_response_missing`。
- `event_fusion_scoring_report.json`：availability=none，mature_outcome_count=0，aligned_count=0，comparison=null。
- 门禁文件在验收窗口的哈希变化发生于 nightly 结束之后，文件 mode=live，写入者为既有 `run.py gate` 链；本 nightly/融合/评分代码不写这两个文件。

## 未决项

- 当前事件尚未形成可对齐的成熟 outcome，因此三系统效果优劣不可判定；禁止把 comparison=null 解读为无提升或无退化。
- L0 Contracts 的 C10 历史直连违规仍属独立架构债务；本轮未使用 whitelist 掩盖，也未新增生产直连点。
- 部署分支 push 未触发 GitHub Actions 记录；云端真实运行与两端 106 项回归是本次验收依据。

## 验收结论

- 超时修复、生产 shadow 解锁、评分编排及零样本降级：PASS。
- 三系统全量效果对照：WAITING_FOR_MATURE_OUTCOME。
