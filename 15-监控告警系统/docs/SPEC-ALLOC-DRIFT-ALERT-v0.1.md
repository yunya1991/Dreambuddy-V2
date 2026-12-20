# SPEC：资产配额份额变化告警（alloc-drift-alert）v0.1

> **状态**：draft（待「SPEC + 三图」评审）
> **日期**：2026-12-20
> **归属**：15-监控告警系统（告警侧，`source="alloc-drift"`）；被监控对象归 40-周期神经网络系统
> **上游依据**：`40/scripts/asset_alloc.py`（allocation_plan.v1 / weights_history.v1）、`62/docs/DESIGN-62-cycle-tabs-frontend.html`（表 B 口径）
> **红线**：只读 40 产物、零统计重算、不产方向/价格/买卖动作、不进入 23 域门禁、不改变任何计权；告警缺失信息一律显「—」，不补造

---

## §1 背景与问题（事实基线）

1. 表 B「当期快照（8 类）」展示 `SAA / 偏离 / 相对 / 目标 / 状态 / 先验`，其中**偏离 = target − SAA**（战术偏离），**不是**与上期的份额变化；前端零重算，只读 `/api/cycle/allocation` 透传的 `allocation_plan.json` 白名单字段。
2. 40 域已算出三类「值得告警」的量，但**从未外发**：
   - `band.hit[]` / `band.status`（`|target−SAA| ≥ trigger_pp=5.0`）；
   - `turnover.est_annual_pct` / `limit_pct=20.0` / `alarm`；
   - `constraints.clamped[]` / `clamped_rel[]`（cap 5pp、rel_cap 0.5、crypto_cap 20pp、cash_floor 8pp）。
3. `weights_history.json` 已有 append-only 历史（`seq / as_of_quarter / target / deltas / hit / run_hash / history_conflict`），但当前**仅 1 条**（2026-Q4）；`snapshots/alloc/` 同样仅 1 期。
4. 结论：**「跨期份额变化 → 飞书告警」可行且字段齐备**；从第二期起产生真实跨期信号，首期以「无上期」降级（`not_run`，不算失败、不补造）。

## §2 范围

**本期（M1，告警最小闭环）**
- 15 域新增只读告警脚本：读 40 两份产物 → 判定三口径 → 15 域 `send_alert` → 飞书；
- 新增去重台账与 systemd service + timer；
- 40 域产物与 62 前端**零改动**（不新增字段、不改白名单、不改 Tab）。

**非范围（本期不做）**
- 不优化 SAA/TAA 参数、不跑回测、不产出「最佳份额配比」；
- 不改 40 域生成逻辑、不改表 B 展示；
- 不新增前端 Tab / 子页 / API 路由；
- 不接 22/23 执行链路，不产生任何交易动作。

## §3 定义：三种「份额变化」口径

| 口径 | 判定（全部按 8 类逐类计算，单位 pp） | 级别 | 通道（15 域既有映射） |
|---|---|---|---|
| **D1 跨期份额变化** | 取 `weights_history` 倒数第二条为基线、末条为当期：单类 `|Δtarget| ≥ 1.0`，或 `Σ|Δtarget| ≥ 5.0` | warning | trading |
| **D2 换手超限** | `turnover.est_annual_pct > turnover.limit_pct`（当前 20%） | warning | trading |
| **D3 带宽/约束触发** | `band.hit` 非空，或 `constraints.clamped` / `clamped_rel` 非空 | info | management |

- D1 阈值 `1.0pp / 5.0pp` 为**本期常量**，写死在 SPEC；后续如需可配置，走参数评审，不在脚本内隐式读取环境变量。
- 同一期同一类别可同时命中多口径：卡片内按口径分组，不做去重合并，但**发送条数**受 §4.4 限制。

## §4 判定与降级规则

### 4.1 前置校验（任一不满足即安全退出，不告警）
| 条件 | 行为 |
|---|---|
| `allocation_plan.json` 缺失 / 解析失败 | 退出码 0，日志 `not_ready:artifact_missing`，**不发**（避免误报） |
| 产物 `degraded=true` | 仅发 1 条 info「配额产物降级（原因…），本期不做份额变化告警」 |
| `weights_history.json` 缺失或 `entries < 2` | D1 记 `not_run`（理由 `history_lt_2`），D2/D3 照常 |
| 历史末条 `as_of_quarter` ≠ 产物 `as_of_quarter` | D1 记 `not_run`（理由 `history_out_of_sync`），D2/D3 照常 |
| `history_conflict=true` | D1 记 `not_run`（理由 `history_conflict`），并发 1 条 info 提示历史冲突；D2/D3 照常 |
| 单条去重键已存在（quarter + run_hash + kind + class） | 该口径跳过；全部已存在则不发（幂等） |

### 4.2 数值口径
- 全部字段直接取自产物，**不做任何重算**；`Δtarget` 由「末条 − 倒数第二条」求得（历史已有字段的减法，属于比对而非重新分配）。
- 阈值比较使用产物原值；展示保留 2 位小数，单位标注 `pp`。
- 单类缺失（非 8 类齐全）时该行显「—」，不补 0。

### 4.3 消息内容约束
- 只写：`as_of_quarter / run_hash 前 8 位 / 类别中文名 / 上期 target / 本期 target / Δpp / 口径 / 阈值 / 相位与 λ 摘要`。
- **禁止**出现：买/卖/加仓/减仓等动作词、目标价、方向判断、收益预测、仓位建议。
- 每张卡片必须包含免责块（见 §5.2）。

### 4.4 发送与去重
- 去重键：`sha1(as_of_quarter | run_hash | kind | class)`；`kind ∈ {drift, turnover, band, constraint}`。
- 台账：`15-监控告警系统/runtime/alloc_drift_ledger.json`（schema `alloc_drift_ledger.v1`），仅追加 `{key, at, as_of_quarter, run_hash, kind, class}`；已存在同键即跳过。
- 单次运行最多发送 **3 条**卡片：D1 一条（聚合所有变化类别）、D2 一条、D3 一条；超出部分只写台账不发送，并在日志汇总。
- 飞书发送失败：重试 1 次；仍失败 → 退出码 2，台账**不写入**（下次可重发）。

## §5 消息契约

### 5.1 字段（卡片 payload，供 dry-run 与测试断言）
| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | string | 固定 `alloc_drift_alert.v1` |
| `kind` | enum | `drift / turnover / band / constraint / degraded / conflict` |
| `level` | enum | `warning / info` |
| `as_of_quarter` | string | 产物 `as_of_quarter` |
| `run_hash` | string | 产物原值（卡片仅显示前 8 位） |
| `rows[]` | array | `{class, label, prev_pp, curr_pp, delta_pp, reason}`；缺失为 `null` → 渲染「—」 |
| `meta` | object | `{trigger_pp, turnover_limit_pct, history_seq, history_conflict, degraded}` |
| `disclaimer` | string | 固定免责文案 |
| `system` | string | 固定 `40/62 资产配额` |

### 5.2 免责文案（固定，不得裁剪）
`参考配额，非投资建议；SAA=战略基准，TAA=有界战术偏离；数值为先验规则（P1，未检验），非最优解。告警仅提示份额变化，不含任何买卖动作。`

### 5.3 级别与通道
沿用 15 域既有映射（`warning → trading`、`info → management`），不新增群组、不改 `monitor_config.json` 映射。可在配置中新增 `alert.alloc_drift_enabled` 开关，默认 `true`。

## §6 运行形态

- 脚本：15 域 `scripts/alloc_drift_alert.py`，参数 `--dry-run`（打印 payload、不发送、不写台账）、`--json-out <path>`（落 payload 便于验收）、`--as-of <quarter>`（仅调试，不可伪造产物）。
- 触发：`deploy/systemd/dreambuddy-alloc-drift-alert.{service,timer}`，每日 08:20（Asia/Shanghai）执行一次；脚本以 `run_hash` 判重，产物未变时 0 成本退出。
- 退出码：`0` 正常/无变化/降级/not_run；`1` 参数或产物异常；`2` 飞书发送失败。
- 日志：stdout 单行 JSON 摘要（`status / kinds / sent / skipped / reason`），交 systemd journal。
- 依赖：仅标准库 + `requests`（15 域既有）+ 15 域 `feishu_alert`；不 import 40 域任何模块（护栏 B-001/B-003）。

## §7 契约与产物影响

| 项 | 变化 | Owner |
|---|---|---|
| `allocation_plan.json` / `weights_history.json` | **不改**（只读） | 40 |
| `/api/cycle/allocation`、表 B | **不改** | 3.1-FRONTEND |
| 新增 `alloc_drift_ledger.v1`（15 域 runtime） | 新增产物键 | 15 |
| 新增 `alloc_drift_alert.v1`（dry-run payload） | 新增产物键（不外发） | 15 |
| 新增 systemd service + timer | 新增定时任务 | 15 / deploy |
| `config/monitor_config.json` | 新增 1 个开关 key（默认 true） | 15 |

## §8 回测线（M3，后置，本 SPEC 只定义前置条件）

### 8.1 数据补齐（M2 · 复用 OKX，已核验）
- 数据源：OKX 公开行情（54 域 `scripts/backfill_okx_prices.py`，1D bar、`years=3`、含 TradFi 代币化资产），按日回填 `mm_metrics`（`source=okx`、`metric=close_usd`），云端每日 04:41 由 `dreambuddy-daily-ohlc-backfill.timer` 更新（2026-12-20 运行成功，最新日线 12-19）。
- 8 类映射与实测覆盖（云端 2026-12-20）：

| 类别 | OKX 锚定品种 | 起始 | 点数 | 可用性 |
|---|---|---|---|---|
| CRYPTO | BTC / ETH / SOL | 2023-11 | ~1,148 | 3 年 |
| GOLD | XAU | 2023-11 | 1,129 | 3 年 |
| COMM | XCU（辅 XAG / XPT / XPD） | 2026-01~03 | 274~321 | 9–10 个月 |
| US_EQ | AMD / SPCX / SKHYNIX | 2026-03~06 | 193~281 | 7–9 个月 |
| CN_EQ | TENCENT / MEITUAN / XIAOMI / KUAISHOU / POPMART / KR200 | 2026-07~11 | 22~143 | 1–5 个月 |
| BOND / US_SEC | OKX 无对应品种 | — | — | **不可比**（诚实标注） |
| CASH | 无行情（定义为零波动） | — | — | 作为 0 收益参照 |

- Yahoo 备用：`18/data_center/cli/backfill_yahoo_series_to_dal.py` 已提交但**未启用**（云端 IP 限流 429），保留待日后补非加密长历史；不挂 cron。

### 8.2 回测门禁（实测结论）
| 门禁 | 阈值 | 实测 |
|---|---|---|
| 8 类同时有数据的重叠窗口 | ≥ 15 年月频 | **≈ 9 个月**（2026-03-10 ~ 2026-12-15）→ 不满足 |
| 长样本类别 | — | 仅 CRYPTO/GOLD 3 年 |
| BOND / US_SEC、CASH | 需价格序列 | 缺失 / 零波动 |
| 相位序列 | 季度、只用当期已确认相位 | 可得（62 契约） |

结论：**不做参数寻优、不做显著性检验**；M3 降级为「8 类 9 个月描述性对比」，结论不得表述为「最佳份额配比」。

### 8.3 M3 方法（描述性对比）
- 窗口：2026-03-10 ~ 2026-12-15（日频，8 类重叠；BOND/US_SEC 缺价格→仅以 FRED DGS10 方向作注记，不构造价格；CASH 记 0 收益）。
- 指标：年化波动、与 XAU/BTC 的同向性（日收益相关）、当前配额 vs SAA 的累计收益差、实际换手。
- 禁止：参数寻优、walk-forward 拟合、把描述性结论写成「最优配比」；回测不写 40 产物、不改表 B、不进任何计权。

## §9 验收标准（M1）

- AC1：`--dry-run` 输出 `alloc_drift_alert.v1` payload，字段齐全，缺失显「—」。
- AC2：坐标三种口径各 1 个用例，pytest mock 飞书请求，断言标题/级别/通道/正文关键词。
- AC3：幂等：同 `run_hash` 连跑 3 次，仅第 1 次发送。
- AC4：`entries<2` → D1 `not_run(history_lt_2)`，D2/D3 正常。
- AC5：`history_conflict=true` → D1 `not_run` + 1 条 info；不发 D1 卡片。
- AC6：产物缺失 / 解析失败 → 退出码 0、无发送、日志 `not_ready`。
- AC7：`degraded=true` → 仅 info 一条，正文含原因。
- AC8：云端真发一次，trading / management 群收到卡片，且卡片内无动作词（人工核对）。

## §10 风险与回滚

| 风险 | 处置 |
|---|---|
| 告警刷屏 | 去重键 + 单次 ≤3 条 + `run_hash` 幂等 + 配置总开关 |
| 历史仅 1 期导致「假稳定」 | D1 显式 `not_run`，不把「无变化」当结论 |
| 产物降级时误报 | degraded 只发 info，不做份额判定 |
| 15 域凭证/群组问题 | 沿用既有 15 域配置；发送失败退出码 2 并留台账不写、可重试 |
| 误把告警当交易信号 | 免责块固定 + 文案禁动作词 + 不进 23 门禁 |
| 回滚 | 停用 timer + 删 service（不影响 40/62）；脚本纯只读，无数据回滚需求 |

## §11 三图（评审输入）

| 图 | 路径 |
|---|---|
| 架构链路图 | `15-监控告警系统/docs/DESIGN-15-alloc-drift-alert-arch.md` |
| 数据消费图 | `15-监控告警系统/docs/DESIGN-15-alloc-drift-alert-data.md` |
| 消息/前端设计图 | `15-监控告警系统/docs/DESIGN-15-alloc-drift-alert-frontend.html` |

自检交叉表：

| 检查 | 结论 |
|---|---|
| 链路图 ↔ SPEC | 入口（timer/CLI）、只读产物、15 域发送、台账落盘齐；「40 生成 / 62 前端 / 23 门禁」均标本次不改；无 15→40 写路径 |
| 数据图 ↔ SPEC | 两个输入产物键均有 producer/consumer；前端零重算；`not_ready / not_run / degraded / conflict` 四条降级分支齐 |
| 消息图 ↔ SPEC | 三种卡片 + 免发/降级/not_run 态与 §3/§4/§5 一一对应；单位 pp/% 与示例标注齐；Tab 总数不变（6） |

## §12 里程碑

| 阶段 | 内容 | 出口 |
|---|---|---|
| M1 | 告警脚本 + 台账 + systemd + 测试 + 云端真发 | AC1–AC8 全过 |
| M2 | 复用 OKX 行情（54 域日更，含 TradFi）+ 覆盖核验 | 已核验：CRYPTO/GOLD 3 年，其余 1–10 个月，BOND/US_SEC 无对应 |
| M3 | 8 类 9 个月**描述性对比**（不寻优、不显著性） | 输出描述性报告，明确「非最优配比」 |
