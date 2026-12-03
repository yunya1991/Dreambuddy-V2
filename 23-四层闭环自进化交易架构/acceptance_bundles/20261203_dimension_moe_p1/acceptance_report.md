# Dimension-MoE P1 验收报告

## 基本信息
- 验收对象：SPEC-DimensionMoE-20261203 §3 P1 Shared + Specialists 残差 MoE 本地实现、微调、OOS 对赌与上线门禁。
- 验收时间：2026-12-03 20:37 CST
- 验收人：AI
- 关联 commit：未提交（本地工作区）
- 生产状态：未替换 ckpt、未重启服务、未部署。

## 五维证据矩阵

| 维度 | 状态 | 证据 | 备注 |
| --- | --- | --- | --- |
| 症状复测 | PASS | `repro_after.log`：`observed=zero_init_exact_equal`；shared/diffusion 最大差均为 0；残差层非零；shared-only 与 prod 指标一致 | 直接读取正式候选与完整 OOS 报告重新断言，exit=0 |
| 日志证据 | PASS | `repro_after.log` 的 `[ACCEPTANCE] SPEC-DimensionMoE §3 P1 -> shared+specialists -> OOS metrics` | SPEC→代码→运行→非空 metrics 链完整；候选 1,036,471B，60 origins 报告字段完整 |
| 回归测试 | PASS | `test.log`：146 项，no failures/errors，`exit=0` | 3 条均为既有 warning，无新增失败 |
| 影响面 | PASS | `fix.diff`：P1 模型、训练、因子归一化、OOS/治理、测试及 FIXLIST | 无 lockfile/依赖变更；运行期 `architecture_health_report.json` 是既有改动，未纳入本 diff |
| 边界验证 | PASS | zero-init；availability 全零回退 shared；禁用单维消融；旧 checkpoint 兼容；常量因子列；共同随机数；promote 失败关闭 | 单测与 `repro_after.log` 共同覆盖 |

## 功能运行证据

- zero-init 的 `shared+learned` 与原 soft shared 输出逐值相等。
- 正式候选 shared/diffusion 权重及价格/log-signature 归一化与生产完全一致，六个残差层已训练为非零。
- 60 origins、n_paths=200、horizon=20 的完整报告包含 prod/shared-only/shared+equal/shared+learned、专家相关和六维消融。
- prod：MAE 224.5703、Sharpe 2.0396；learned：MAE 235.4648、Sharpe 1.5708。
- 专家最大两两相关 0.99999；C1/C2/C3/C6/C7/news 的消融 ΔSharpe 全为 0；最终 `promote=False`。

## 红旗清单

- **候选模型质量门禁未通过**：learned 未胜过 prod/shared-only/shared+equal，专家相关与逐维贡献也不满足 SPEC §6。该红旗阻止模型上线，但不否定本地工程实现与门禁本身的验收证据。
- 无测试、影响面或生产安全红旗。

## 验收结论

- [x] 五维工程证据完整：本地功能实现、复测、回归和失败关闭行为验收通过。
- [x] 候选质量门禁已真实执行：结论为 **不晋级、不上线**。
- [ ] 候选模型达到 SPEC §6 生产上线标准：未达到；保留 soft 等权，P2 不启动。

## 签字
AI 验收：2026-12-03
用户确认：待确认（可选）
