# 23 域 R1–R6 验收报告

## 基本信息

- 验收对象：ARCH §16.5 的多 symbol 状态隔离、回放零写入、Q1 schema、Q2 状态边界、Q5 严格类型与 R6 生产证据。
- 验收时间：2026-12-05（Asia/Shanghai）。
- 关联文档：`docs/ARCH-20261204-23域设计架构与信号决策梳理.md` §16.5。
- 关联 commit：未提交；云端只读 HEAD=`a3846d6836c852c34e7f11893738d2eee692de39`。
- 边界：未改生产 DB，未 commit/push，未重启或部署。

## 五维证据矩阵

| 维度 | 状态 | 证据 | 备注 |
|---|---|---|---|
| 症状复测 | ✅ R1–R5 / ⚠️ R6 | `repro_after.log` L2-L7：A/B 分歧计数 `(1,1,2)`、回放 1 origin/0 error 且三类状态文件均未创建、30 条 Q1 日志得到 29 天与非空建议、head 被截断到 `[0.1,2.0]`、非布尔断裂分均为 0 | R6 没有真实质变事件，不做本地替代验收 |
| 日志/运行输出 | ✅ 本地 / ⚠️ 云端 | 真实 replay summary：`persist=false`、`state_root=/tmp/.../state`；`repro_after.log` 有明确 `observed=` 标记；云端 entry23 active 且 cv 状态持续更新 | 云端 `quality_change_log.jsonl` 与 Q1 报告仍缺失，见 L11-L16 |
| 回归测试 | ⚠️ | `test.log`：聚焦 40 passed、exit=0；ruff exit=0 | 相邻 80 项为 79 passed/1 failed；既有 D1 测试禁止全仓 long，与当前 ESS 对齐规则冲突，不能隐去 |
| 影响面 | ✅ | `fix.diff` 含 11 个代码/测试文件，均属于门禁、积累器、pipeline、Q1/readiness、replay 及其测试 | 工作树存在大量他人既有改动，未回退；未改 lockfile 或生产 DB |
| 边界验证 | ✅ | 损坏 JSON、非对象 root、NaN/Inf、负数、超 ceiling、非法 key、字符串/整数/list/dict 非布尔 detected、A/B 交替、状态重载、只读 replay 均有断言 | Q1 仍固定 `persistence_threshold=5`，未自动启用 |

## 红旗清单

1. **R6 待真实事件**：云端尚无 `quality_change_log.jsonl` 和 `data/cv_q1_readiness.json`；不能用本地合成样本宣称生产验收通过。
2. **既有 D1 回归失败**：`test_fail_open_no_paths_returns_wait` 实际返回全仓 `long`。当前修复 diff 未改 D1 规则或该测试；需单独决定修测试口径还是限制无数据全仓行为。
3. 首轮共享路径回放曾受另一会话测试写入干扰，未作为通过证据；最终证据来自独立 `state_root` 的真实 replay。

## 验收结论

- **R1–R5：本地代码与真实回放验收通过。**
- **R6：仅完成只读证据检查，生产验收仍待真实事件与 SPRT 真实一致率样本。**
- **整体五维全通过未达成**：保留上述红旗，不建议以本报告作为发布通过证明。

AI 验收：2026-12-05  
用户确认：待确认
