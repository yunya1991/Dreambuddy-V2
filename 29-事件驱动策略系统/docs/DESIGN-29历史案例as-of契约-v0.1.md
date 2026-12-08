# DESIGN — 29 历史案例 as-of / vintage 契约（v0.1）

> 依据：`SPEC-29历史案例库与历史周期推演-v0.1.md` §2/§4.0/§10
> 目的：保证“历史推演”只使用当时可得的数据，杜绝未来函数。
> 状态：M0 设计稿，待随 P-1 覆盖结果验证。

---

## 1. 三个时间必须分开

| 字段 | 含义 | 示例 |
|---|---|---|
| `event_time` | 事件发生/发布时刻 | FOMC 决议 2026-12-09T19:00:00Z |
| `available_at` | 该条数据**实际可得**时刻（发布/采集） | CPI 2026-10 数据在 2026-11-13T13:30:00Z 发布 |
| `as_of` | 本次推演/回放的截止时刻 | 2026-12-07T12:00:00Z |

**规则**：
- 预测特征：只允许 `available_at <= as_of`。
- 结果回写：只允许 `event_time < outcome_date` 且结果窗已走完。
- 同一 case 的预测与结果必须分开存放，禁止同一条记录里“结果字段被预测读取”。

---

## 2. 数据分级与处置

| 数据类型 | 有无 vintage | 处置 |
|---|---|---|
| FRED 月度（CPI/PCE/PAYEMS/UNRATE/INDPRO） | ALFRED 有（需 vintage_date） | 优先取 `vintage_date=as_of`；无则按发布滞后 1 期 + `revised=true` |
| FRED 日频（DGS10/DGS2/T10Y2Y/DFII10/DTWEXBGS/DCOILWTICO/NASDAQCOM/SP500） | 基本不修订 | 直接用交易日，`revised=false` |
| BLS actual（CPI/NFP） | 有初值与修订 | 事件结果取**初值**（首发布）；修订值另存 `revision_of` |
| 事件 consensus | 无 vintage | 以数据源抓取时间戳为 `available_at`；抓不到则 `consensus_missing` |
| 预测市场报价 | 有报价时间 | 取 `event_time` 前最近一条 `available_at <= as_of` 的报价 |
| 资产 K 线 | 不修订 | 用交易日收盘；盘中事件用事件前最后一根已完成 K 线 |

---

## 3. 字段契约（案例表）

必填：
- `case_id`, `event_type`, `event_time`, `bucket`, `as_of`, `schema_version`
- `available_at`（案例级：该 case 预测所用数据的最大可得时间）
- `meta.revised`（bool）、`meta.data_version`
- `prediction.*`
- `outcome.*`（预测生成时写入为空/不写）

推荐：
- `meta.coverage`: `{price_days, macro_vintage, pm_history}`
- `meta.flags`: `["low_n","short_history","pm_missing","consensus_missing","revised"]`

**禁止**：
- 用 `event_time` 代替 `available_at`（发布常有延迟）。
- 把“今天下载的最新修订值”写进历史 `as_of` 的预测特征。
- 在预测阶段读取 `outcome.*`。

---

## 4. 回放校验（G1）

对任意 30 个历史 case：
1. 固定 `as_of = event_time - 1min`。
2. 重新计算特征，断言每个输入 `available_at <= as_of`。
3. 与归档的特征快照对比，差异必须为 0（或仅有浮点误差）。
4. 若某序列无 `available_at`，必须命中 `revised=true` 白名单，否则判失败。

**自动化**：`tests/test_asof_contract.py`
- 构造 3 个“未来数据注入”反例（把结果窗数据塞进特征），断言被拦截。
- 构造 1 个“缺 available_at”反例，断言 `ValueError`/降级标记。

---

## 5. 存储与迁移

- P0：`runtime/event_cases.jsonl`，每条带 `available_at`、`schema_version`。
- P1：DAL `evt_cases` 同字段；`evt_case_outcomes` 单独表，按 `case_id, horizon`。
- 迁移：按 `case_id` 对比行数与关键字段 checksum；DAL 为唯一读源，JSONL 只读保留。

---

## 6. 失败模式与处置

| 失败 | 处置 |
|---|---|
| 某序列完全没有发布时间 | 标 `revised=true`，回测中按发布滞后 1 期；UI 显示“修订近似” |
| 事件 consensus 缺失 | `consensus_missing`，该 case 不参与方向命中统计，仅保留 actual/结果 |
| PM 报价缺失 | `pm_missing`，类比距离剔除该维并重归一化 |
| 资产历史不足 8 年 | `short_history`，该桶不参与推演，UI 显示 `null` |
| 结果窗未走完 | 不写 `outcome`；夜间任务到点再补 |

---

## 7. 验收

- G1 通过标准：30 case 回放 0 泄漏；3 个注入反例全部被拦截。
- 文档与代码同 commit；后续任何新增数据源必须补 `available_at` 说明。
