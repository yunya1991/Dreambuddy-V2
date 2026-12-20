# CONTRACT — `cycle_forecast` 输出消费契约（v1）

> 契约版本：`cycle_forecast.consumer@1.0.0`　产物 schema：`cycle_forecast.v1`
> Owner：62-周期理论研究（定义层）　Producer：40-周期神经网络系统（唯一写入口）
> 机器可读：[cycle_forecast_consumer_contract.v1.json](./config/cycle_forecast_consumer_contract.v1.json)
> 产物 schema：[cycle_forecast.v1.schema.json](./schemas/cycle_forecast.v1.schema.json)
> 上游 SPEC：[SPEC-62-周期预测引擎](./SPEC-62-周期预测引擎-v0.1.md) §5「下游白名单」

---

## 0 · 五步接入（给下游域）

1. **确认准入**：查 §2 矩阵，未列出的域默认禁止，须先向 62 登记。
2. **选获取方式**：3.1 用 HTTP `/api/cycle/forecast`；其他获批域用只读适配，**不得直读文件**。
3. **先读状态**：`status ∈ {ok, stale}`；HTTP 额外有 `not_ready`。非 `ok` 一律灰显并保留原因。
4. **只读白名单字段**（§5），单位按 §5 表解析，不重算、不插值、不补造。
5. **fail-open**：缺失/损坏/过期 → 行为与未接入完全一致，不沿用旧值。

---

## 1 · 契约标识与生成

| 项 | 值 |
|---|---|
| `contract_id` / `contract_version` | `cycle_forecast.consumer` / `1.0.0` |
| 产物路径 | `40-周期神经网络系统/cycle_forecast.json` |
| 产物 schema | `cycle_forecast.v1`（`additionalProperties=false`） |
| 生成方式 | systemd timer `dreambuddy-cycle-forecast.timer`，季度首日 08:40（`*-01,04,07,10-01`） |
| 幂等 | 是（`INSERT OR REPLACE` 语义，可重复执行） |
| 新鲜度 | `generated_at` 起 **180 天**；超期 → `stale: artifact_expired` |
| 版本锚点 | `schema` + `engine_version` + `rule_set_version` + `allocation.run_hash` |

---

## 2 · 消费准入矩阵

| 消费方 | 允许方式 | 文件直读 | 说明 |
|---|---|---|---|
| 3.1-FRONTEND | HTTP `/api/cycle/forecast` | ❌ | 白名单透传，零重算 |
| 62-周期理论研究 | 只读（定义/核对/测试） | ✅ | 契约 Owner |
| 40-周期神经网络系统 | 写入 | ✅ | 唯一 Producer |
| 15-监控告警系统 | — | ❌ | **不接入**，继续直读 `allocation_plan.json` |
| 23 / 11 / 6-TRADING | 禁止 | ❌ | 不得 import、不得读文件、不得经 API 间接消费 |
| 42 / 43 / 50 | 禁止直读 | ❌ | 如需承接叙事，只能由 62 出报告 |
| 其他域 | 登记后只读适配 | ❌ | 先向 62 提交用途与字段清单 |
| 任何脚本 | — | — | **禁止写** `macro_constraint.caps` |

---

## 3 · 获取方式

### 3.1 HTTP（3.1 前端）

```ts
const res = await fetch('/api/cycle/forecast', { cache: 'no-store' });
const body = await res.json();
// body.status: 'ok' | 'stale' | 'not_ready'
// body.usable_for_engine_context: 仅 status==='ok' 且无 stale_inputs / stale_reasons 时为 true
if (!body.success || body.status !== 'ok') {
  // 灰显 + body.reason / body.hint；不补造
}
```

`not_ready` 时响应**不含** `data`，禁止用任何默认值填充。

### 3.2 只读文件（已登记域 / 62 / 40）

```python
from pathlib import Path
import json

path = Path("40-周期神经网络系统/cycle_forecast.json")
try:
    data = json.loads(path.read_text(encoding="utf-8"))
except (OSError, json.JSONDecodeError):
    data = None  # fail-open：按未接入处理

if not data or data.get("schema") != "cycle_forecast.v1" or data.get("status") != "ok":
    data = None
```

---

## 4 · 状态机

| 状态 | 触发 | 消费方必须做什么 |
|---|---|---|
| `ok` | 产物完整、`generated_at` 未超 180 天、`stale_inputs` 为空 | 正常只读渲染 |
| `stale` | `allocation_hash_mismatch`（与当前 `allocation_plan.json#run_hash` 不一致）/ `artifact_expired` / `stale_inputs` 非空 | 灰显 + 显示 `stale_reasons`，**不回退旧值** |
| `not_ready`（API 态） | 产物缺失 / schema 不符 / JSON 损坏 | 视为未接入，保持原有行为 |

> `status` 与 `stale_reasons` 由 Producer/API 写入，消费方**不得自行重算**。
> `months_remaining` / 窗口 `status` 以 `as_of_month` 为基准，消费方展示时必须同时显示 `as_of_month`。

---

## 5 · 字段契约

### 5.1 顶层（23 个，全部 required）

| 字段 | 类型 | 单位/格式 | 稳定性 | 说明 |
|---|---|---|---|---|
| `schema` | string | 常量 `cycle_forecast.v1` | stable | 版本守门，不等即拒 |
| `engine_version` | string | — | stable | 引擎实现版本 |
| `rule_set_version` | string | — | stable | 规则台账版本（如 `jwz_rules.v1`） |
| `generated_at` | string | RFC3339 | stable | 新鲜度锚点 |
| `as_of_quarter` | string | `YYYY-Qn` | stable | 工具口径季度 |
| `as_of_month` | string | `YYYY-MM` | stable | 月数计算基准，展示必带 |
| `data_cutoff` | string | `YYYY-MM` | stable | 输入数据最末月 |
| `status` | string | `ok/degraded/stale` | stable | 产物状态 |
| `not_a_forecast` | boolean | 恒 `true` | stable | 非预测声明 |
| `degraded` | string[] | — | stable | 降级原因码 |
| `stale_inputs` | string[] | — | stable | 过期输入列表 |
| `stale_reasons` | string[] | — | stable | `allocation_hash_mismatch` / `artifact_expired` 等 |
| `capability` | object | 枚举见 §5.3 | stable | 10 项能力状态 |
| `phases` | array | 见 §5.2 | stable | 四层相位（`direction` 恒 null） |
| `nesting` | object | 见 §5.2 | stable | 嵌套比例/违例/主导层 |
| `clock` | object | 见 §5.2 | stable | 美林基线 + 相位标签 + 改造美林状态 |
| `windows` | array | 见 §5.2 | stable | 四类窗口（唯一 SOT） |
| `preregistered_available` | boolean | — | stable | 预注册窗口是否落地 |
| `asset_map` | array | 见 §5.2 | stable | 文献主张（`display_only`） |
| `gaps` | array | 见 §5.2 | stable | 能力/数据缺口 |
| `rules` | object | `effective/unresolved/rejected/not_triggered/gap_only` | stable | 规则台账视图 |
| `allocation` | object | 见 §5.2 | stable | SAA + 有界 TAA 配额 |
| `disclaimer` | string | — | stable | 固定免责文案 |

### 5.2 关键嵌套字段

| 路径 | 类型 | 单位 | 约束 |
|---|---|---|---|
| `phases[].cycle` | string | — | `kondratieff/kuznets/juglar/kitchin` |
| `phases[].direction` | null | — | **恒 null，禁止方向票** |
| `windows[].id/kind/cycle/phase` | string | — | `kind ∈ {phase_calendar,duration_window,historical_cluster,preregistered}` |
| `windows[].from/to` | string | `YYYY-MM` | `historical_cluster` 等可为 null |
| `windows[].offset_days` | number[] | 天 | 减半后偏移区间，仅背景带 |
| `windows[].horizon_months` | number | 月 | `to − from`；可为 null |
| `windows[].months_remaining` | number | 月 | 以 `as_of_month` 为基准；可为 null |
| `windows[].counts_weight` | boolean | — | **恒 false**，不得用于计权/配比 |
| `windows[].status` | string | — | `scheduled/open/expired/pending/hit/miss/not_scored` |
| `nesting.implied_cycle_years` | object | 年 | 仅四个经济周期层 |
| `nesting.dominance_by_horizon` | object | — | `1y/3y/10y/30y`，可为 null |
| `clock.merrill.quadrant` | string | — | 基线象限；`proxy=true` 表示代理口径 |
| `clock.modified_merrill.status` | string | — | 恒 `unresolved`（原书规则未取得） |
| `asset_map[].apply_scope` | string | — | 恒 `display_only` |
| `allocation.saa/target` | object | **% (0–100)** | 8 类齐全或整体为 null |
| `allocation.deltas` | object | **pp** | `target − saa`，可为负 |
| `allocation.band.*_pp` | number | pp | 触发/目的地带宽 |
| `allocation.turnover.*_pct` | number | % | 估算/上限换手 |
| `allocation.run_hash` | string | — | 与 `allocation_plan.json#run_hash` 对齐 |
| `allocation.acknowledged_by/at` | string \| null | — | null = 未签署；**只影响标签，不影响精度** |
| `allocation.rel_delta` | object | 比率 | `target/saa − 1`；**不是 %**，展示需 ×100 |
| `allocation.kondratieff_constraint` | null | — | **恒 null** |

### 5.3 能力枚举

`available / available_proxy / partial / display_only / unavailable / not_implemented / forbidden`

> `point_turn` 恒 `unavailable`、`direction_vote` 恒 `forbidden`、`modified_merrill` 恒 `unavailable`，消费方不得改写或隐藏。

---

## 6 · 不变量与禁止

| ID | 不变量 |
|---|---|
| I1 | `phases[].direction` 恒 null，不得据此产生方向判断 |
| I2 | `windows[].counts_weight=false` 的窗口不得进入计权或配比 |
| I3 | `allocation.kondratieff_constraint` 恒 null（康波不约束配比） |
| I4 | `not_a_forecast` 恒 true（产物不是预测） |
| I5 | 产物任何层级不得出现 `point_date` / `next_turn` / `target_price` / `expected_return` |
| I6 | `allocation.run_hash` 与当前 `allocation_plan.json#run_hash` 一致，否则 `stale` |
| I7 | `generated_at` 超 180 天 → `stale: artifact_expired` |
| I8 | `asset_map` 仅 `display_only`，不得与 `allocation.deltas` 拼成因果链 |

**绝对禁止**：写 `macro_constraint.caps`；把窗口当拐点预测；把文献映射当配比依据；把 `stale` 数据当 `ok` 渲染。

---

## 7 · 兼容性与版本

- **只增不改**：v1 内只允许新增**可选**字段，且默认值语义必须与缺失一致；删除/改名/改单位 → 必须升 `cycle_forecast.v2`。
- 消费方**必须忽略未知字段**，不得因新增字段报错。
- 最低检查集：`schema`、`status`、`generated_at`、`as_of_month`。
- 契约与产物 schema 不一致时，以本契约 `fields`/`required` 为准并立即报 62 修正（自检见 §9）。

---

## 8 · 消费方检查清单

- [ ] 已查 §2 准入矩阵并获得 62 登记
- [ ] 读取前校验 `schema === "cycle_forecast.v1"`
- [ ] 非 `ok` 时不渲染数值、不补造、不回退旧值
- [ ] 展示窗口/剩余月时同时展示 `as_of_month`
- [ ] 配比按 %、偏离按 pp、相对偏离按比率（×100 展示）、窗口按月解析，未做单位换算
- [ ] 未签署态只用标签提示，未截断精度（截断会使 8 类合计显示 101%）
- [ ] 未把 `asset_map` 用于配比或因果解释
- [ ] 未写 `macro_constraint.caps`
- [ ] 未在 v1 内依赖「未来可能新增」的字段
- [ ] 缓存不超过下一次季度生成（或直接以 `generated_at` 判新鲜度）

---

## 9 · 自检

```bash
cd 62-周期理论研究 && python3 -m pytest tests/test_forecast_consumer_contract.py -q
```

自检覆盖：契约字段 ↔ schema 属性/required 完全一致；180 天与前端常量一致；准入矩阵红线；不变量与禁止键；产物（存在时）通过 JSON Schema 校验。

---

## 10 · 变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| 1.0.0 | 2026-12-21 | 首版：机器可读契约 + 消费文档 + 自检；固化准入矩阵、状态机、字段单位、8 条不变量与 v1 兼容策略 |
