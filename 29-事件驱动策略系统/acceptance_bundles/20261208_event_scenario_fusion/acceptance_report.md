# 29 时序融合预测 shadow 验收报告

## 基本信息

- 验收对象：analog 分场景响应、实时场景融合、29→42→50 shadow 路由
- 验收时间：2026-12-08
- 关联设计：29-事件驱动策略系统/docs/TECHNICAL_DESIGN-时序融合预测与42-50双通道-v0.1.md
- 关联 commit：无；本任务未 commit/push/deploy

## 五维证据矩阵

| 维度 | 状态 | 证据 | 备注 |
|---|---|---|---|
| 症状复测 | PASS | repro_after.log | 已知答案 fixture 得到 down、up/down/neutral=0.125/0.625/0.25，20d p50=-0.02；真实 21 目标缺证时 signals=[] |
| 日志证据 | PASS | repro_after.log | SPEC→29 构建→42 CLI→50 evidence/path 链实际执行；accepted=1、shadow 三源、live 两源、path 仅 fusion |
| 回归测试 | PASS | test.log | 29 全量 exit=0（1 条既有滚动 digest skip）；42 46 项 exit=0；50 83 项 exit=0；git diff --check exit=0 |
| 影响面 | WARN | fix.diff + 本报告红旗清单 | 源码范围符合 29/42/50 设计，22 无改动；42 runtime/bus_state.json 被子任务首轮测试刷新，未纳入功能差异且未擅自恢复 |
| 边界验证 | PASS | repro_after.log + test.log | 未来证据、身份错误、负概率、缺来源、缺/空场景响应、过期与损坏快照、legacy veto 真值表、live 过滤均覆盖 |

## 关键验收结果

- analog 与实时事件推演保留独立输入和血缘；融合只读快照，不训练或回写任一来源。
- 新增 `29-event-fusion` 独立 source，未覆盖旧 `29-event`；25h 文件窗与逐信号 expires_at 同时生效。
- 50 shadow 将显式 `veto_active=false` 的融合信号识别为 `event_forecast`；live 排除非 live fusion。
- 50 shadow 初始 raw weight=0.15；同 symbol fusion path 抑制旧事件 path，不删除输入 evidence。
- 22 仍只消费既有 VetoState；event_signal_state 与 event_veto_state 前后 SHA256 不变。
- 23 不在 29→42→50 链中。本任务未改 23；工作区既有 23 改动不属于本验收包。
- 未写 18/19 生产表，未自动晋升模型，未启用新 22 live 门禁。

## 警告与后续输入缺口

1. `42-神经网络交易协调层/runtime/bus_state.json` 曾被首轮旧事件回归刷新。后续主线程端到端测试均使用 /tmp 隔离；该运行期文件未被恢复，以免覆盖可能存在的先前工作区状态。提交前必须单独审查，禁止随源码批量提交。
2. 真实 `event_cases.jsonl` 当前 consensus 与 pm_implied_bps 覆盖均为 0，真实融合 21/21 为 `scenario_evidence_unavailable`。这是输入缺口，不以合成概率填补生产产物。
3. 当前仅验收 shadow。任何 live 晋升、22 gate_score 投影、commit/push/deploy 均需另行确认。

## 验收结论

功能、日志、回归与边界验收通过；影响面带一条运行期生成文件警告。允许保留为本地 shadow 研发成果，不表示工作区可直接整体提交或发布。

AI 验收：2026-12-08
用户确认：待确认
