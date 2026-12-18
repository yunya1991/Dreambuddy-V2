# C2 首值金融语义方向上线验收报告

## 基本信息

- 验收对象：C2 情绪/叙事面板首值方向、真实数据落库、云端双前端 API 与健康端点。
- 验收时间：2026-12-13 19:17–19:25（Asia/Shanghai）。
- 验收人：AI；用户裁决：「金融语义是确定的，即时数据即会产生方向，历史积累主要校正权重等。需要直接上线」。
- 关联 commit：`f2eda9d1486c05baf93f52bf95db370df98843fd`。
- SPEC 追溯：`SPEC-20261212-C2情绪叙事扩容-v0.2.md` FR-6/AC-4 定义有观测即可 available、历史不足标 warming_up；本补充实现只提前输出方向，不伪造强度/力量/权重。

## 五维证据矩阵

| 维度 | 状态 | 证据 | 备注 |
|---|---|---|---|
| 症状复测 | 通过 | `repro_after.log`：3001/3002 均 C2=13、available=9 | 四个有锚新增因子首值即有多空；搜索注意力显式中性；不再只有 2 个真实可用因子 |
| 日志证据 | 通过 | `repro_after.log`：真实 overview JSON、面板只读 SQL、health HTTP 200 | 7 个新增采集指标均有面板行；PCR 与 6 个榜单指标各 19 行，DVOL 17869 行 |
| 回归测试 | 通过 | `test.log`：本地定向 33 项 exit=0；feature_layer 全量 exit=0；云端定向 33 项 exit=0 | 云端 pytest cache 权限警告不影响测试结果 |
| 影响面 | 通过 | `fix.diff`：精确 3 文件，110 additions、6 deletions | 未改训练矩阵、生产交易执行、前端源码或服务配置 |
| 边界验证 | 通过 | `test.log` 8 类边界全通过 | 无数据不伪造；无锚不定向；非方向中性；历史前缀不变；DVOL 250 天门槛不变 |

## 实时方向结果

| 因子 | API raw | direction | 说明 |
|---|---:|---:|---|
| fear_greed | 20 | +1 | 原有多头方向 |
| dvol_btc | 69.64 | +1 | 原有多头方向 |
| opt_put_call_oi_ratio | 0.791591 | +1 | PCR 均衡轴 1.0，沿用 inverse 位置语义 |
| social_sentiment_btc | -1 | -1 | 零轴以下为空 |
| social_sentiment_breadth | 0.384615 | -1 | 0.5 均衡轴以下为空 |
| search_attention | 30 | 0 | 注意力本身无多空方向，显式中性 |
| smart_buy_tx_ratio | 0.724704 | +1 | 0.5 均衡轴以上为多 |
| smart_money_participation | 100 | null | 无首值方向锚，不伪造 |
| smart_holder_pct | 0.000001 | null | 无首值方向锚，不伪造 |

首值阶段只补 `direction`；`strength`、`force`、`weighted_force` 继续等待历史统计，快照因子保持 `warming_up=true`。`fg_momentum`、`fg_volatility`、`fg_capital_flow`、`fg_funding` 无当前值，继续 unavailable。

## 限制与观察项

1. 最终复测 3001/3002 的 overview 均返回 `stale=true`。这是 SWR 缓存标记；响应负载已经是 C2=13、available=9 且方向正确，但不能据此宣称缓存刷新链路无告警。
2. overview 是缓存读模型，面板 SQL 是存储读模型；两者 latest raw 可处于不同快照。面板重导出已落库，overview 的方向功能以实际 API 响应验收。
3. 健康端点本轮 4 次请求均 HTTP 200，实际 `time_total=0.006918–0.510690s`，C2=13、available=9；响应内历史 `build_seconds=3.773` 是构建耗时字段，不能当作本轮请求耗时，也不宣称首次冷构建 <2s。
4. 浏览器环境此前报 `Browser guest is not ready/viewport is not ready`，未完成像素级截图验收；本报告只声明代码、数据与云端 API 上线验收通过。
5. 认知裁决已记录并验证：`VM-1797160673454-9f73f4cb`，B 级置信度由 0.4 升至 0.7。

## 验收结论

五维证据全通过：C2 首值方向补充实现已在云端 commit `f2eda9d148` 生效，9 个因子有真实可用数据，其中有明确金融锚的新增因子即时输出方向。上述限制如实保留，不扩大为“13 个因子全部有方向”或“浏览器像素验收完成”。

AI 验收：2026-12-13。

## 增量：全部新增因子默认参与（2026-12-13 19:45）

- 用户裁决：「要让所有因子新增的都参与，如果历史不够也应该参与即时的」，并允许「可以有默认值，后续随着数据积累和反思，再考虑提高权重」。
- 关联 commit：`32446df5662ed5ddea73a795db32de476cef6c41`（4 文件，69 insertions / 2 deletions）。
- 变更：`fg_*` 四分量门槛由 250 天降为 1 天并声明零轴默认方向；无零轴的 `smart_money_participation`、`smart_holder_pct` 以显式中性 0 参与；默认方向只承载语义，强度与竞赛权重仍为默认低权重。

云端复测（3001 / 3002 一致）：C2 **13/13 available**。

| 因子 | min_calendar_days | direction |
|---|---:|---:|
| fear_greed | 250 | +1 |
| fg_momentum | 1 | +1 |
| fg_volatility | 1 | 0（波动无方向） |
| fg_capital_flow | 1 | +1 |
| fg_funding | 1 | +1 |
| dvol_btc | 250 | +1 |
| opt_put_call_oi_ratio | 1 | +1 |
| social_sentiment_btc | 1 | -1 |
| social_sentiment_breadth | 1 | -1 |
| search_attention | 1 | 0 |
| smart_money_participation | 1 | 0（默认中性） |
| smart_buy_tx_ratio | 1 | +1 |
| smart_holder_pct | 1 | 0（默认中性） |

- 本地与云端 `test_c2_extra_factors.py`：27 项全通过；`feature_layer` 全量：exit=0。
- overview 的 SWR `stale` 标记仍会按设计交替出现；同次复测两端口负载均为 13/13，不代表数据缺失。
- 36 列交叉注意力矩阵、训练侧与生产交易执行未改动。

## 增量：C2 因子价值收敛（2026-12-13）

用户裁决：剔除 `smart_money_participation` 与 `smart_holder_pct`，`search_attention` 保留观察。

证据（云端 19 条盘中快照）：

- `web3_smart_money_participation`：distinct=1，恒 100 = 榜单固定行数 × 每币交易员数，与市场无关。
- `web3_smart_holder_pct_med`：5e-7~6e-6（0.00005%–0.0006%），8 个不同值，经济含义退化为 0。
- `web3_search_attention_med`：25.5–31，9 个不同值；衡量榜内代币搜索量中位数，非 BTC 注意力，暂留作非方向状态。
- `fg_volatility`：0–97、1526 点、最新 3，口径正确，保留。

变更：面板 extras 8 → 6；C2 因子 13 → 11；语义/加工/日聚合登记同步移除两项，原始采集（18 域）不动；36 列矩阵、训练与生产交易零改动。

### 上线验证（2026-12-13 21:00）

- 云端 HEAD：`1662627a11`，两套前端 API 均返回 **C2 = 11 个因子、11 available**，`stale=None`。
- 保留：`fear_greed(+1)`、`fg_momentum(+1)`、`fg_volatility(0)`、`fg_capital_flow(+1)`、`fg_funding(+1)`、`dvol_btc(+1)`、`opt_put_call_oi_ratio(+1)`、`social_sentiment_btc(-1)`、`social_sentiment_breadth(-1)`、`search_attention(0)`、`smart_buy_tx_ratio(+1)`。
- 本地 `feature_layer` 全量 300 项通过；云端 `feature_layer` 有 2 项既存失败，与本次改动无关：
  - `test_real_db_calendar_availability`：C7 `stablecoin_total` 为 `stale`，属真实库数据新鲜度。
  - `test_health_cold_start_under_2s`：冷启动 2.336s，环境耗时波动。

## 增量：`fg_volatility` 修正为 DVOL 同源派生项（2026-12-13 21:40）

用户裁决：采用“降级为 DVOL 子项，修正名称/语义，面板保留但不独立计权”。

- 关联 commit：`7ae08d411d38159522619345c81237cafe8b99c2`（5 文件，+70/−14）；GitHub `main` 与云端 HEAD 均已对齐。
- 口径结论：`fg_volatility` 是 Deribit DVOL 的 365 日分位反向缩放情绪分，不是“情绪自身波动率/分析师分歧度”，也不是独立于 DVOL 的新波动信息源。
- 实现：新增 `parent_factor`；`fg_volatility` 归属 `vol_fear` 且父因子为 `dvol_btc`；力量分配保留 key 与展示，但排除出竞赛组和归一化，`weight=0`、`weighted_force=0`。`dvol_btc/vix` 的组内权重不因该子项稀释。
- 兼容性：C2 仍为 **11 个因子、11 available**；原始序列、维度内关系和面板卡片保留。36 列矩阵、`C2_fg_volatility_raw_ema20` 训练候选、ckpt、生产评分与交易执行均未修改。

### 五维证据矩阵

| 维度 | 状态 | 证据 | 备注 |
|---|---|---|---|
| 症状复测 | 通过 | `repro_after.log`；`cloud-api-fgvol-evidence.json` | 首次默认 URL 命中旧 SWR 快照（旧名称、weight=0.2）；新缓存键实时计算及后续默认请求均返回新名称、parent、role 和 weight=0 |
| 输出/链路证据 | 通过 | 3001/3002 实际 overview JSON 断言；实时计算响应 SHA256 与字节数归档 | C2=11/11；11 个最新方向全部符合既有语义；4 条涉及 `fg_volatility` 的关系标签均更新；SPEC v0.2 G6/FR-6 的语义与竞赛登记、G8/NFR-3/4 的 PIT/不污染约束未破坏 |
| 回归测试 | 范围通过，全量带红旗 | `test.log`、`local-pytest-fgvol.log`、`cloud-pytest-fgvol.log`、`cloud-pytest-feature-layer-full.log` | 本地 feature_layer **302/302**；云端定向 **57/57**、exit=0；云端全量 302 项中同样 2 项既存失败，exit=1，不宣称云端全量绿 |
| 影响面 | 通过 | `fgvol-fix.diff`：仅 3 个生产模块 + 2 个测试文件 | 云端 5 个文件与 HEAD 无差异；未改 processing registry、训练矩阵、生产交易、前端源码或服务配置 |
| 边界验证 | 通过 | `test.log`：父引用、零权重、父权重不变、非方向排除、注册表哈希前后一致、ruff/black | C2 维度价格合成仍为 11 个输入、9 个可定向因子；`fg_volatility` 与 `search_attention` 不进入方向均值 |

### 方向与权重实测

- 方向保持：`fear_greed +1`、`fg_momentum +1`、`fg_capital_flow +1`、`fg_funding +1`、`dvol_btc +1`、`opt_put_call_oi_ratio +1`、`social_sentiment_btc -1`、`social_sentiment_breadth -1`、`smart_buy_tx_ratio +1`；`fg_volatility 0`、`search_attention 0`。
- `fg_volatility`：`semantics.parent_factor=dvol_btc`、`competition.role=derivative`、`weight=0`、`weighted_force=0`。
- `dvol_btc`：`role=primary`，`weight=1/3`（当前与 PCR、VIX 同组），未被子项稀释。
- 云端完整套件的 2 个失败与上一增量相同：C7 `stablecoin_total=stale` 的真实库新鲜度问题，以及健康冷启动超过 2 秒；均不位于本次改动路径。

### 限制与后续边界

1. overview 默认请求可能先返回 `stale=true` 的 SWR 旧快照并后台刷新。本次已观察到旧快照→实时新响应→两端默认新响应的收敛过程；`stale` 标记本身不等于 payload 旧，也不等于刷新失败。
2. 当前 `FactorForceCard` 会展示后端 `display_name`、`vol_fear` 组与竞赛权重 0，但没有专门的“DVOL 同源子项/不独立计权”徽标；完整 `economic_meaning` 与父子字段已由 API 下发。未做浏览器像素验收。
3. `processing_registry` 的 R2A 冻结哈希常量与当前注册表在本次提交前即不一致；本次提交前后注册表哈希均为 `223f7352b3e6`，未新增差异。该既存问题单独保留，不在本轮扩大处理。
4. 训练侧仍保留 `fg_volatility` 列与候选资格。若后续决定从 36 列或训练候选中剔除，必须另做特征宽度、模型输入和 ckpt 兼容性评估。

认知决策已记录并验证：`VM-1797168526808-dce6c35f`，B 级置信度 0.4→0.7。

### 验收结论

本次“DVOL 同源语义修正 + 面板保留 + 零独立竞赛权重”已在云端真实 API 生效，相关测试与边界断言通过。**不宣称云端全量 feature_layer 全绿，也不宣称浏览器视觉验收完成**；两项既存云端失败和上述展示/训练边界如实保留。
