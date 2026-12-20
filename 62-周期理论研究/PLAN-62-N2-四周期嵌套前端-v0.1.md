# PLAN-62-N2 · 四周期嵌套前端落地（v0.1）

> 上游 SPEC：[SPEC-62-四周期嵌套融合-v0.1.md](./SPEC-62-四周期嵌套融合-v0.1.md)（v0.7，P0=0）
> 设计三图：[架构链路图](./docs/DESIGN-62-N2-arch.md) · [数据消费图](./docs/DESIGN-62-N2-data.md) · [前端设计图](./docs/DESIGN-62-cycle-tabs-frontend.html)（v0.5）
> 前置：**N1 已交付**（`p1b_theory_cycle.py` 输出 `nesting_view`，40 侧 15 项测试全绿）
> 范围：**只做 theory 链路**（API 白名单 + 前端两子页）。资产配额 Tab = N3，太阳黑子 Tab = N4，V1/V2 实数据 = N5。

---

## 一 · 目标与非目标

**目标**

1. `/api/cycle/theory` 以**白名单**方式透传 `nesting_view`（逐键裁剪，`direction` 恒 null）；
2. 「曲线」Tab 更名「四周期嵌套理论」，拆两子页：`四周期曲线`（默认）/ `周期嵌套系统`；
3. 子页 A：康波相位带（保留可点）+ 四张周期卡 + 减半并入基钦卡作子分支；
4. 子页 B：M1 相位条 / M2 4×4 共位矩阵 / M3 约束条 / M4 双口径徽标 + V1/V2 占位；
5. 全程零重算、无汇总分、不新增主 Tab（N2 仍 4 个）。

**非目标**

- ❌ 改 `p1b_theory_cycle.py` 与四层计算（N1 已冻结）；
- ❌ 改 `theory_contract.v1.json`（N-AC9）；
- ❌ 新增「资产配额」「太阳黑子」Tab（N3/N4）；
- ❌ V1 龙头资产 / V2 新闻实数据接入（N5，N2 仅占位）；
- ❌ 任何计权、门禁、信号字段。

---

## 二 · 任务分解

| # | 任务 | 文件 | 做法 | 验收 |
|---|---|---|---|---|
| T1 | 产物冒烟（不改代码） | — | 跑 `python3 40-周期神经网络系统/scripts/p1b_theory_cycle.py`，确认 `nesting_view` 六键齐全、`pairs` 恰 6、`direction` 全 null | 产物存在且 `degraded=null`；`git diff 62/theory_contract.v1.json` 为空 |
| T2 | API 白名单 | `3.1-FRONTEND/src/app/api/cycle/theory/route.ts` | 新增 `pickNestingView(raw)`：逐键 pick `schema/generated_at/display_only/not_for_execution/degraded/layers/resonance/dominance_by_horizon/constraint/ratio_check/windows/tech_regime`；`layers` 逐字段 map，`direction` 强制 `null`；`pairs` 逐条 map 且长度 ≠ 6 时返回 `null`；响应 `data.nesting_view` 挂载 | 单测：`direction` 恒 null、`pairs` 6 条、无 `score`、`history_n` 类型正确 |
| T3 | 前端类型 | `src/components/features/cycle/useTheoryCycle.ts` | 新增 `NestingView` 接口（layers / resonance / dominance_by_horizon / constraint / ratio_check / windows / tech_regime），`TheoryCycleData` 增 `nesting_view: NestingView \| null` | `tsc --noEmit` 通过 |
| T4 | Tab 更名 + 子页状态 | `src/components/features/cycle/CycleWorkspace.tsx` | Tab 文案 `曲线` → `四周期嵌套理论`（id 保持 `curves`）；新增 `sub` 状态（`curves`/`nesting`），与 URL `?tab=curves&sub=...` 同步；`TABS.length` 仍为 4 | 组件测试：默认 `sub=curves`；`#nesting` 深链可进 |
| T5 | 子页 B 新组件 | 新建 `src/components/features/cycle/CycleNestingSystem.tsx` | M1：4 轨相位条（`phase_deg/360` 位置，`phase_half` 分段，**不画方向**）；M2：4×4 矩阵（对角置灰，6 对对称补齐，按 `label` 配色，无总分）；M3：`tier` 决定配色 + `note` 原文 + `n/evidence` 脚注；M4：主徽标 = `ratio_verdict`，`sensitivity.verdict_stable=false` 时以「结论不稳」覆盖并显示 `ratio_verdict_raw`；V1/V2 占位卡（「N5 接入」） | 组件测试：无 `score` 元素；`verdict_stable=false` 时文案含「结论不稳」；`degraded` 非空时数值区隐藏 |
| T6 | 子页 A 改造 | `src/components/features/cycle/CycleCurves.tsx`（+ 复用 `CycleMacroRows` / `CycleHalvingBranch`） | 康波相位带保留可点（点击显示区间/时长/口径/证据）；三周期各成一张卡（实际曲线 + 端点灰区 + 右端预期窗口 + 实测/期望/偏差/相位四格）；康波卡仅画契约相位块（不造正弦）；`CycleHalvingBranch` 从独立区块移入**基钦卡内部**作子分支 | 视觉核对：4 卡不重叠；减半子分支在基钦卡内；点击相位块出现说明条 |
| T7 | 路由与回归测试 | `src/app/api/cycle/theory/__tests__/`（新建）+ `cycle-nodes.test.tsx` | route 单测（白名单/降级/条数）；组件测试补 Tab 文案变更与子页切换 | `vitest run` 全绿；`tsc` 通过 |
| T8 | 端到端验证 | — | `agent-browser` 打开 `/dashboard/cycle?tab=curves`：默认子页 A；点「周期嵌套系统」；`#nesting` 深链；产物缺失时灰显 | 截图 3 张（A / B / 降级态） |
| T9 | 收尾 | — | 更新 SPEC 状态、注册表 R25、认知 record/verify；`dream_wrapup.py --write-index` | 文档与代码一致 |

---

## 三 · AC 映射（SPEC §七）

| AC | 落点 | 验证 |
|---|---|---|
| N-AC2 `direction` 恒 null | T2 强制 null + T5 不画方向 | route 单测 + 组件测试 |
| N-AC3 恰 6 对、无 `score`/总标签 | T2 条数校验 + T5 矩阵 | 单测断言 `pairs.length===6` 且无 `score` |
| N-AC4 约束无系数 | T5 M3 只读 `tier/note/n/evidence` | 组件测试：DOM 不含 `factor/multiplier/cap_pct` |
| N-AC5 关闭时整键缺席 | T2 `nesting_view=null` | 单测：产物无键 → API 为 null 且其余字段不变 |
| N-AC6 不新增主 Tab | T4 `TABS.length===4` | 组件测试 |
| N-AC9 契约零改动 | T1 `git diff` 为空 | CI 检查 |
| fail-open | T2 全包 try/catch → `degraded` | 单测：畸形产物不抛异常 |
| 11b 敏感性降级 | T5 M4 覆盖优先级 | 组件测试 |

---

## 四 · 风险与回滚

| 风险 | 影响 | 处置 |
|---|---|---|
| R1 拆分 `CycleCurves` 破坏康波可点/减半卡 | 子页 A 回归 | 先加测试再拆；保留旧组件分支到 T6 完成；`git revert` 单文件可回 |
| R2 Tab 文案变更打断既有测试 | CI 红 | T7 同步断言；文案集中常量 |
| R3 API 白名单漏字段 → 前端空态 | 页面上出现「未生成」 | T2 白名单与 `DESIGN-62-N2-data.md` 字段表逐行对齐；单测覆盖每个键 |
| R4 `pairs ≠ 6` 时矩阵空 | 子页 B 缺块 | 显示「产物异常」并降级，不补造 |
| R5 深链 `sub` 参数与旧链接冲突 | 分享链接失效 | `sub` 缺省回落到 `curves` |

**回滚**：单个 commit 粒度按 T2–T6 拆分，任一步可独立 revert；产物侧不涉及写库。

---

## 五 · DoD

1. `pytest`（40 侧 theory/halving/nesting）全绿；
2. `vitest run` + `tsc --noEmit` 全绿；
3. E2E 三张截图（子页 A / 子页 B / 降级态）；
4. `git diff 62/theory_contract.v1.json` 为空；
5. 无 `sys.path.insert`、无跨域 `scripts/` import（61 护栏）；
6. SPEC 状态更新 + 注册表 R25 更新 + 认知闭环记录。

---

## 六 · 后续（不在本 Plan）

- **N3**：资产配额 Tab（[SPEC-62-周期资产配置表](./SPEC-62-周期资产配置表-v0.1.md)）——窗口推演 + 表 A/B；
- **N4**：太阳黑子 Tab（[SPEC-62-太阳黑子周期板块](./SPEC-62-太阳黑子周期板块-v0.1.md) v0.5）——双子页 M1–M4 / C1–C4；
- **N5**：V1 龙头资产（数据研究·技术图表）+ V2 新闻聚合。

---

## 七 · 执行结果（2026-12-20）

| 任务 | 状态 | 落点 |
|---|---|---|
| T1 产物冒烟 | ✅ | `/tmp` 冒烟产物：4 层 / 6 对 / `direction` 全 null / 无 `score` / `r=0.1596` / `inconclusive` / `stable=false`；契约 diff 空 |
| T2 API 白名单 | ✅ | 抽出纯函数到 [cycle-nesting.ts](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/3.1-FRONTEND/src/lib/cycle-nesting.ts)（route 仅引用，便于 Jest 单测）；`direction` 强制 null、`pairs≠6 → null`、`windows` 恒数组 |
| T3 前端类型 | ✅ | `useTheoryCycle.ts` 增 `NestingView / NestingLayer / ResonancePair / SelfcheckEntry` |
| T4 Tab + 子页 | ✅ | [CycleWorkspace.tsx](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/3.1-FRONTEND/src/components/features/cycle/CycleWorkspace.tsx)：文案改「四周期嵌套理论」，`TABS.length===4`，`?sub=curves|nesting` 双向同步 |
| T5 子页 B | ✅ | 新建 [CycleNestingSystem.tsx](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/3.1-FRONTEND/src/components/features/cycle/CycleNestingSystem.tsx)：M1 相位条 / M2 4×4 矩阵 / M3 约束条 / M4 「结论不稳」覆盖 + 自洽表 + V1/V2 占位 |
| T6 子页 A | ✅ | [CycleMacroRows.tsx](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/3.1-FRONTEND/src/components/features/cycle/CycleMacroRows.tsx) 增 `kitchinExtra`，减半分支并入基钦卡；康波标题标注 52.5y 人工分期 |
| T7 测试 | ✅ | 新增 `route.test.ts`（6 项）+ `CycleNestingSystem.test.tsx`（5 项）；与既有 `cycle-nodes.test.tsx` 合计 **16 项全绿**；`tsc --noEmit` 通过 |
| T8 E2E | ⚠️ 部分 | dev(3001) 打开 `?tab=curves&sub=nesting`：子页切换、减半子分支、降级提示「产物未包含 nesting_view」均正常，控制台无 Error；**正常态截图待新产物** |
| T9 收尾 | ✅ | SPEC 状态 / 注册表 R25 已更新；认知 record + verify |

**遗留**：仓库内 `theory_cycle.json` 仍是旧产物（无 `nesting_view`），因此线上/本地 UI 目前走降级分支。正常态需重跑 `p1b_theory_cycle.py` 写默认产物（本地 DAL 无全量镜像会按预期降级，建议在云端日更或授权后本地重跑）。

