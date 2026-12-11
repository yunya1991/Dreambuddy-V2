# acceptance/ · 五维验收门禁入口

> 对应护栏体系 **L2 验证 + L4 Review**：让"做完了"有证据，人工注意力只投在不可逆决策。
> 本域是验收门禁的**登记方**，执行方为 dream-acceptance-verify SKILL；不重复实现验收逻辑。

## 五维验收清单

见 [`checklist.md`](./checklist.md)。每次声称"完成/修复/通过"前必须过五维：

1. **症状复测**：原始问题是否真的消失（可复现命令 + 结果）
2. **日志证据**：关键路径有日志/trace 留痕，不是"应该通过"
3. **回归**：相关测试套件全绿，无新增红灯
4. **影响面**：改动波及哪些模块，是否有连带破坏
5. **边界**：异常/边界输入是否处理（空值/超时/并发/权限）

## 执行入口

- 本地验收：调用 `dream-acceptance-verify` SKILL（位于 [`1-ARCHITECTURE/skills/dream-acceptance-verify/`](../../1-ARCHITECTURE/skills/dream-acceptance-verify/)）
- CI 留痕：测试/类型/契约结果在 CI artifact 保留；45 终审签发 `eval_id` + 证据包
- 发布门禁：架构层测试集 A1–A6 全绿（见护栏文档 §3）+ 45 凭证新鲜度 ≤7 天

## 与 45 的边界

- L2b 终审口径（E-H1~E-H5）以 [45 SPEC](../../45-评测系统/SPEC-评测系统.md) 为准，61 不重复定义
- 61 只负责：把验收要求登记成 checklist、确保 CI 接入、追踪"自报完成但无证据"的提交数（metrics 采集）

## PR 模板（L4）

结构化摘要强制填写，让 reviewer 30 秒判断要不要细看 diff：
[`.github/pull_request_template.md`](../../.github/pull_request_template.md)（对应 GR-L4-001）
