# REVIEW2 — SPEC-62-周期预测引擎 v0.2 + 三图（复审）

> 复审对象：[SPEC v0.2](../SPEC-62-周期预测引擎-v0.1.md)、[架构图 v0.2](./DESIGN-62-cycle-forecast-arch.md)、[数据图 v0.2](./DESIGN-62-cycle-forecast-data.md)、[前端图 v0.2](./DESIGN-62-cycle-forecast-frontend.html)
> 首轮：[REVIEW v0.1](./REVIEW-SPEC-62-周期预测引擎-v0.1.md)（P0×6 / P1×11 / P2×8）
> 日期：2026-12-21　方式：逐条闭环核对（P0/P1 全量 + 图↔SPEC 清单）
> 结论：**P0 6/6 关闭、P1 11/11 关闭**；允许进入 Plan，附 3 项遗留 P2 与 2 项 E1 验证条件（见 §四）。

---

## 一 · P0 闭环（6/6）

| ID | 首轮问题 | v0.2 处置 | 证据位置 | 判定 |
|---|---|---|---|---|
| P0-1 | 调度前提「现有季度任务」不存在 | 改为**新增** `dreambuddy-cycle-forecast.{service,timer}`；E-AC11 改为「恰好两个新文件」 | §6、§9 E-AC11、架构图 `IN2` | 关闭 |
| P0-2 | 窗口双实现（前端 `cycle-window.ts` vs 引擎） | `cycle_forecast.windows` 为唯一 SOT；旧函数降为布局适配器；新增 E-AC15 | §3.4 SOT 声明、§7、E-AC15 | 关闭 |
| P0-3 | 类归属被标成"原文" | 拆 `claim_origin` / `class_mapping_origin`；类归属恒「本仓映射」 | §3.5、§4 `asset_map`、E-AC3 | 关闭 |
| P0-4 | 规则枚举与 E-AC9 自相矛盾 | 6 值枚举 + `surrogate`；统计重算；R06 落层 `null` + surrogate | §1、E-AC9 | 关闭 |
| P0-5 | 15 告警冗余消费 | 15 改为**不接入**；非法消费写入禁止区 | §5 表、架构图 `N5`、E-AC8 | 关闭 |
| P0-6 | 缺 `run_hash` 校验，旧 target 可长期可见 | 产物/API 双处校验；`stale_reasons` + `usable_for_engine_context`；E-AC14 | §5、§8、E-AC14、数据图 `DG6` | 关闭 |

---

## 二 · P1 闭环（11/11）

| ID | 问题 | v0.2 处置 | 判定 |
|---|---|---|---|
| P1-1 | 窗口状态缺 `open/expired`，窗口可早于当期 | `status` 增 `open/expired`；增 `months_remaining`；M2 增状态/剩余列 | 关闭 |
| P1-2 | 单一 `data_cutoff` 掩盖逐层滞后 | `phases[]` 透传 `as_of_period` / `data_lag_months`；`data_cutoff` 取最旧；E-AC17 | 关闭 |
| P1-3 | 康波年→月换算未声明 | 增 `granularity`；KD 标 `year_to_month`；note 说明 | 关闭 |
| P1-4 | capability 缺「改造美林」 | 增 `modified_merrill="unavailable"`；M1 增徽标；E-AC13 | 关闭 |
| P1-5 | API 白名单未列字段 | §5 增「允许/禁止」白名单表；E-AC7 可执行 | 关闭 |
| P1-6 | 规则台账缺失无降级 | §8 增 `rules_missing`；禁止代码内硬编码顶替；E-AC6 | 关闭 |
| P1-7 | 约束层字段名与既有 SPEC 不一致 | 统一为 `kondratieff_constraint` + `_status`；E-AC4 | 关闭 |
| P1-8 | `window_quality` 与 `status` 语义重叠 | 两字段正交，各自枚举；E-AC16 | 关闭 |
| P1-9 | 三图缺 `phase_table → L4` | 架构图 `S1 --> L4`；数据图 `DS1 --> G1` | 关闭 |
| P1-10 | `gaps` 两处不一致 | 统一为 6 条（5 类 + 预注册）；§3.5 与 §4 对齐 | 关闭 |
| P1-11 | 缺绝对化措辞检查 | E-AC2 增词表（必然/一定/将会涨/目标价） | 关闭 |

---

## 三 · P2 处置（8/8 已处理）

| ID | 处置 |
|---|---|
| P2-1 | `allocation.constraints` 完整透传（含 `iterations/clamped/scale_factor/hard_clipped`） |
| P2-2 | `usable_for_alert` → `usable_for_engine_context`，并注明 15 不消费 |
| P2-3 | 明确 `not_ready` 为 API 态，不落盘 |
| P2-4 | `phase_tag.effect="tag_only"` |
| P2-5 | E-AC12 断言降级时「拐点预测 不可用」「改造美林 未复原」仍显示 |
| P2-6 | §7 写明 `CycleSub` 扩 `'engine'` |
| P2-7 | §3.4 增字段定义（`horizon_months`/`granularity`/`window_quality`/`status`） |
| P2-8 | §1 改为「本轮覆盖清单」，删除完备性暗示 |

---

## 四 · 遗留与 Condition（带入 Plan）

| # | 类型 | 内容 | 处置 |
|---|---|---|---|
| C1 | E1 验证 | `OnCalendar=*-01,04,07,10-01 08:40:00` 需在 Linux/systemd 上 `systemd-analyze calendar` 实测；macOS 本地无法验证 | E1 第一条任务；语法不符则改 `*-1,4,7,10-1 08:40:00` |
| C2 | 派生字段时效 | `months_remaining` / `status=open|expired` 在**生成时**派生；产物放置过久会与当期不符 | Plan 明确：API 读时按 `as_of_month` 重算这两个展示字段，或在页面显著显示 `as_of_month` |
| C3 | P2 遗留 | `rules.effective` 未包含 R10（无资产类，只产 gap），与「effective=产生输出」的措辞有歧义 | Plan 里把 R10 放入 `gaps` 的规则来源，或 `rules` 增 `gap_only[]`；不影响 P0/P1 |
| C4 | P2 遗留 | `asset_map` 的 `label`（现金/稳定币等）取自 `alloc_params.class_labels`，跨域读取 62 产物时需确认不复制权重 | Plan 明确只读 `class_labels`，不读 `saa/lambda` |

> 上述 4 项均不阻断 Plan；C1/C2 必须写入 Plan 的验收任务。

---

## 五 · 三图复审

| 图 | 首轮 P0/P1 | v0.2 状态 | 复审结论 |
|---|---|---|---|
| 架构图 | 缺 `phase_table→L4`、缺 hash 校验节点、规则只连 L7、15 缺位 | 均已补：`S1→L4`、`V1` 校验节点、`G0` 规则门禁、`N5` 15 禁止区、`U4` 既有直读 | 通过 |
| 数据图 | 缺 `DS1→G1`、缺 hash 分支、15 路径缺失、`horizon_months` 未进表 | 均已补：`DS1→G1`、`DG6`、`E1` 虚线、字段表含 `horizon_months/months_remaining/as_of_month` | 通过 |
| 前端图 | M1 缺改造美林、M2 缺状态、M3 缺类归属、空态缺失 | 均已补：M1 pill、M2 状态/剩余列、M3 类归属列、空态卡；Tab 仍 6、子页 3 | 通过 |

---

## 六 · 图 ↔ SPEC 不一致清单（首轮 8 条）

| # | 首轮不一致 | 状态 |
|---|---|---|
| 1 | arch 无 `phase_table → L4` | 已闭环（`S1 --> L4`） |
| 2 | data 无 `DS1 → G1` | 已闭环 |
| 3 | arch/data 无 `run_hash` 分支 | 已闭环（`V1` / `DG6`） |
| 4 | frontend M1 缺改造美林 | 已闭环 |
| 5 | frontend M3 缺类归属 | 已闭环 |
| 6 | arch 规则只连 L7 | 已闭环（`G0` 门禁连 7 层） |
| 7 | frontend M2 缺窗口状态 | 已闭环 |
| 8 | data 15 直读路径缺失 | 已闭环（`E1` 虚线） |

---

## 七 · 复审结论

- **P0 清零、P1 清零、图↔SPEC 清零**，满足进入 Plan 的门槛。
- 允许进入 Plan 的条件：C1/C2 写成 Plan 的必做验收任务；C3/C4 作为文档级修正随 Plan 落地。
- 独立性说明：本复审仍为作者自审；P0-1（新增 timer）与 P0-2（窗口 SOT 迁移）建议在 Plan 评审时由非作者再确认一次。

---

## 八 · 变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| v0.1 | 2026-12-21 | 首轮：P0×6 / P1×11 / P2×8；不放行 |
| v0.2 | 2026-12-21 | 复审：P0 6/6、P1 11/11 关闭；图↔SPEC 8 条闭环；附 C1–C4；允许进入 Plan |
