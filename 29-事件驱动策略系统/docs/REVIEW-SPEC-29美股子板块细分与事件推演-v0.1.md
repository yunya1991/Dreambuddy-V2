# REVIEW — 29 美股子板块细分与事件推演（v0.1）

> 评审对象：SPEC v0.1 + 三图（arch / data / frontend）
> 评审日期：2026-12-22　评审方式：自评审（逐图 + 逐节），结论分 P0/P1/P2

## 1. 评审结论摘要

| 维度 | 结论 | 阻断项 |
|---|---|---|
| 问题定义 | 成立。根因确认为「分类粒度不足」，已排除「没抓新闻」 | — |
| 板块清单 | 可行，全部映射到 22 live 池；消费/公用/铝/锂/日元/美元诚实标空 | — |
| 矩阵设计 | 方向逻辑成立，但**继承规则会跨族外溢** | **P0-1** |
| 契约 | 只增不改成立，12 桶零迁移 | — |
| 事件类型判别 | 案例 C1 依赖 `trade_policy` 命中，当前关键词表有缺口 | **P0-2** |
| 前端 | 两级 + 原因码成立 | P1-4 |
| 验收 | 6 条案例可测，但缺「矩阵阈值」定义 | P1-3 |

**结论**：不阻断进入 Plan，但 P0-1 / P0-2 必须在 Plan 的 P0 阶段先修，否则案例 C1 无法通过。

---

## 2. 逐图评审

### 2.1 架构链路图（DESIGN-29-us-sector-arch.md）

| 级别 | 问题 | 建议 |
|---|---|---|
| P0 | 图中 `C6 veto_reader.check_sector_veto（改）` 假设在现有函数内加子板块判定，但该函数已同时承担 symbol/sector 两层，再加一层会让单函数职责过载且回归面变大 | 改为**新增** `check_sub_sector_veto()`，`check_sector_veto` 只在其后追加一次调用；图中同步修正 |
| P1 | `sub_sector_matrix.py` 与 `sector_map.py` 的关系未画清（两套「板块」概念易混） | 图中加虚线：`sub_sector_matrix` 管「事件方向」，`sector_map` 管「新闻主体证据」，互不调用 |
| P2 | 未画 15 域监控对 `audit.sub_sector` 的消费 | 补一条虚线 29→15 |

### 2.2 数据消费图（DESIGN-29-us-sector-data.md）

| 级别 | 问题 | 建议 |
|---|---|---|
| P1 | 未定义子板块的 `on/off` 阈值来源（沿用 29 的 0.75/0.55？还是独立？） | 明确：v0.1 沿用 29 的 `on/off`，不新建阈值文件；P1 再标定 |
| P1 | `inherit` 的 strength 取值未定义（继承时用父桶 strength 原值还是乘系数） | 明确：继承取父桶 strength 原值，不衰减；因为继承只发生在同族内（见 P0-1 修复） |
| P2 | 未标 `members` 是静态配置还是运行时统计 | 明确：启动时由 `live_symbols.json` 计算，写入 impact 供前端展示 |

### 2.3 前端设计图（DESIGN-29-us-sector-frontend.html）

| 级别 | 问题 | 建议 |
|---|---|---|
| P1 | M2 中「加密权益代理 · 继承父桶拦多」暴露了继承外溢：芯片管制不应压制 COIN/MSTR | 由 P0-1 修复；前端保留该卡片作为反例测试 |
| P1 | 空态表 6 行（含 `conflict`），SPEC §6.2 只有 5 行 | 补 SPEC §6.2 第 6 行 |
| P2 | `兼容：12 桶视图` 默认折叠，但未说明何时自动展开 | 明确：`mode=off` 时自动展开且隐藏子板块 Tab |
| P2 | 免责块未说明「影子模式下不参与门禁」 | 已含，保留 |

---

## 3. 图 ↔ SPEC 不一致清单（必须逐条处理）

| # | 图 | 不一致点 | 处理 |
|---|---|---|---|
| D1 | arch | 图假设改 `check_sector_veto`，SPEC 未指定函数落点 | 修 SPEC §4.3，新增 `check_sub_sector_veto` |
| D2 | data | 图有 `T6 sector_thresholds.json → C1` 旁路，SPEC 未定义子板块阈值 | 修 SPEC §4.5：子板块沿用 29 `on/off`，不新建文件 |
| D3 | frontend | 空态 6 类，SPEC §6.2 仅 5 类 | 修 SPEC §6.2 补 `conflict` |
| D4 | frontend | 图中「美股 2/7 板块命中」，SPEC §3.2 首批只登记 7 族事件，未说明命中数来源 | 修 SPEC §6.1 说明族级汇总是运行时统计 |
| D5 | arch | 图中 `sub_sector_targets` 直接进 22，SPEC §4.3 写「优先级在 sector_targets 之前」但 22 现只调 `check_sector_veto` | 修 SPEC：22 侧新增一次调用，不改既有调用点语义 |

---

## 4. 关键缺陷详述

### P0-1　继承规则跨族外溢（阻断）

**现象**：SPEC §4.2 规定「未登记子板块继承父桶方向」。`trade_policy.escalation` 父桶 `us_stock=-2`，则未登记的 `us_crypto_equity`（COIN/MSTR）继承 -2 被拦多。但芯片管制与加密权益无因果，属误拦。

**根因**：继承把「类别级冲击」当「板块级冲击」，粒度反转。

**修复方案（采纳）**：
1. 美股（`us_stock` / `us_etf`）**强制显式登记**：7 个事件族 × 14 个子板块 = 98 格，全部显式给出 0/±1/±2，禁止继承；
2. 商品/避险子板块允许继承（同质性强，父桶方向即品种方向）；
3. `SUB_SECTOR_DEFS[].inherit_allowed` 显式声明，美股为 `false`；
4. 未登记且 `inherit_allowed=false` → `block_side=none` + `reason=unregistered`，**不拦不放，只提示**（保守）。

### P0-2　事件类型判别缺口（阻断案例 C1）

**现象**：标题「美国会通过芯片管制法案」不含 `trade_policy` 关键词（关键词为「关税/贸易战/出口管制/实体清单/反倾销/贸易协议」），但含 `product_tech` 的「芯片」→ 判为 `product_tech`，`infer_sub_type` 无「发布/新品/供应」→ `None` → `tighten_only` → 全桶 0 → 前端「无影响」。这与用户观察完全一致。

**修复方案（采纳）**：在 `_KEYWORD_EVENT_TYPES` 的 `trade_policy` 关键词中补「芯片管制、技术管制、半导体管制、管制法案、出口限制、技术封锁、实体清单」，并保持 `trade_policy` 顺序在 `product_tech` 之前（现状已是）；`infer_sub_type(trade_policy)` 补「管制/限制/禁令」→ `escalation`。

**边界**：此修复触及 `event_asset_matrix.canonical_event_type`，属 DESIGN arch §4 X1 越界点，**必须在 Plan P0 单列子任务并单独回归**（不得与子板块层混在一起提测）。

### P1-1　QQQ 归属粗放

`us_etf_broad`（SPY/QQQ/IWM）整体继承父桶，会低估芯片管制对 QQQ 的影响（QQQ 科技权重高）。v0.1 接受此偏差，在 SPEC 已知限制中声明；P1 拆 `us_etf_tech`。

### P1-2　同向双归属 strength 取值

XAU 同属 `metal_gold` 与 `haven_gold`，同向时 strength 取 `max`（更保守），异向时按冲突放行。SPEC 未写，需补。

### P1-3　子板块阈值

v0.1 沿用 29 `on=0.75 / off=0.55`，不新建 `sub_sector_thresholds.json`。SPEC §4.5 需补。

### P1-4　前端缺「未登记」态

P0-1 新增 `unregistered` 原因码，前端空态表需补第 7 行。

---

## 5. 已确认无需改动项

- 12 桶 `EXPOSURE_BUCKETS` 与 `asset_impacts` 契约；
- `RISK_BUCKETS` 现状（energy/industrial_metal 保持观察桶）；
- `sector_map.py` 5 个半导体赛道；
- 22 下单网关与 50-NN 注册表；
- 39 采集器与 `wallstreetcn_collector`（华尔街见闻快讯+深度已在范围）。

---

## 6. 放行条件

进入 Plan 前必须完成：

1. ✅ 修 SPEC：P0-1 继承规则、P0-2 事件类型缺口、D1~D5；
2. ⬜ 修 arch 图：`check_sub_sector_veto` 独立函数、15 域监控连线；
3. ⬜ 修 frontend 图：补 `unregistered` 空态、`mode=off` 自动展开说明；
4. ⬜ 用户确认「美股强制显式登记 98 格」的维护成本可接受。
