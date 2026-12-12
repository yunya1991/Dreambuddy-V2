# SPEC 评审报告：C2 情绪/叙事扩容 v0.1

- **评审对象**：[SPEC-20261212-C2情绪叙事扩容-v0.2.md](./SPEC-20261212-C2情绪叙事扩容-v0.2.md)（评审时内容为 v0.1；本报告结论已并入 v0.2 修订）
- **评审日期**：2026-12-12
- **评审视角**：架构 / 工程 / 风险（三视角，逐条对代码取证）
- **配套**：[RESEARCH-20261212-C2情绪叙事扩容调研评估](./RESEARCH-20261212-C2情绪叙事扩容调研评估-v0.1.md)、[PLAN-20261212-C2情绪叙事扩容实施](./PLAN-20261212-C2情绪叙事扩容实施-v0.2.md)
- **结论**：**有条件通过**。2 项阻塞、5 项重要、4 项建议；修订后可进入实施（无需推翻设计）

---

## 0. 结论速览

| 编号 | 严重度 | 问题 | 修订要求 |
|---|---|---|---|
| A1 | **阻塞** | `PANEL_EXTRA_FACTOR_METRICS` 若放 `core/exogenous_data_bridge.py`，torch-free 的 AST 兜底只解析 `CROSS_ATTENTION_FACTOR_METRICS_P0` → 投影进程看到 44、健康端点看到 36，**两套注册表** | 新增 torch-free 模块 `feature_layer/panel_extra_factors.py`，registry 直接 import；bridge 不动，AST 路径无需改 |
| A2 | **阻塞** | `_ensure()` 懒建注册表，缺 `ProcessingSpec`/`day_agg` 时首次调用即抛异常 → 健康/投影 API 直接 500 | 清单、processing、day_agg **同一 PR 原子提交**；新增「注册完整性自检」测试 |
| A3 | 重要 | `test_wp_r2_processing.py:52` 断言 `PROCESSING_REGISTRY == DAY_AGGREGATION_REGISTRY == 36`，新增 8 条必然失败；`day_agg_registry` 文档不变量「键与 P0 完全一致」与解耦冲突 | 断言改为与 `P0 ∪ PANEL_EXTRA` 比较；文档同步；**禁止**再写死 36 |
| A4 | 建议 | 未定义新因子的结构锚，`opt_put_call_oi_ratio` 等只能靠滚动 z 读「位置」，语义变弱 | 新增 `opt_put_call_oi_ratio=1.0`、`smart_buy_tx_ratio=0.5`、`social_sentiment_breadth=0.5` |
| E1 | 重要 | 6 个新指标的字段其实**已存在**于 18 记录（`search_count_24h / smart_money_pct / tx_count_buy / tx_count_sell / smart_traders / sentiment_score / holders`），SPEC 未写明「不新增采集」，易被实现成重复采集 | FR-5 明确「只用现成 metrics 聚合，不改 collector 字段」 |
| E2 | 重要 | `web3_holders_tag_smart_share = smart_money_holders / holders` 的字段不存在（profile 未进 agg 输入） | 改为 `smart_money_pct` 中位，命名 `web3_smart_holder_pct_med` |
| E3 | 重要 | DVOL 若把当日未收盘 bar 当收盘写入 → PIT 污染 | 只写已收盘 UTC 日，丢弃当前未收盘 bar |
| E4 | 重要 | FR-4 直接改 `web3_hype_med` 等既有指标口径 → 40 域 L4_meme 温度断点跳变 | 改为「新增 clean 指标，既有 5 个 L4_meme 指标一律不动」 |
| R1 | 建议 | DVOL 与 VIX 共线 | 已登记 `requires_pairing`；验收需体现「联读不双计权」 |
| R2 | 建议 | 新因子会进入既有审计/价值验证输出，报告因子数从 35/36 变 43/44 | 在验收报告中注明基线差异，避免误判回归 |
| R3 | 建议 | C2 卡片从 5 因子变 13 因子，前端布局未验证 | T8 增加布局/可读性验收项 |
| R4 | 建议 | torch-free 契约只在 health 脚本注释里，无自动守护 | 增加 CI 断言：health 脚本输出因子集 == 投影注册表因子集 |

---

## 1. 架构视角

### A1（阻塞）面板扩展清单放错模块会造出两套注册表

**证据**
- registry 有双路径：直接 import bridge（有 torch）→ 失败则 `_load_p0_via_ast()`（[registry.py:64-88](../dreambuddy_evolution/feature_layer/registry.py)）；
- AST 兜底只认 `CROSS_ATTENTION_FACTOR_METRICS_P0` 这一个符号；
- health 脚本明确要求 torch-free，走的就是 AST 路径（[visual_eight_dim_health.py:1-12](../../3.1-FRONTEND/scripts/visual_eight_dim_health.py)）。

**后果**：新因子在投影（torch 路径）可见、在健康面板（torch-free 路径）不可见；反过来若以后 torch 不可用，投影也会退化。两条路径产出不同注册表，属于最危险的一类不一致。

**修订**：`PANEL_EXTRA_FACTOR_METRICS` 定义在**纯数据、无 torch 依赖**的 `feature_layer/panel_extra_factors.py`；registry 顶部直接 `from .panel_extra_factors import PANEL_EXTRA_FACTOR_METRICS`，两条路径共用同一清单；bridge 保持只装 P0。

### A2（阻塞）懒加载失败会直接打挂 API

**证据**：`_ensure()` 在首次调用才 `_build()`（[registry.py:207-210](../dreambuddy_evolution/feature_layer/registry.py)）；`_build()` 内 `get_day_aggregation`/`PR.get_processing` 未登记即抛异常（[processing_registry.py:391-393](../dreambuddy_evolution/feature_layer/processing_registry.py)）。

**修订**：
1. 清单、`ProcessingSpec`、`DayAggregationSpec` 必须**同一个 commit** 落地（禁止分三步上线）；
2. 新增 `test_panel_registry_decoupling.py::test_extra_factors_fully_registered`：遍历 `PANEL_EXTRA`，断言 `get_processing`/`get_day_aggregation` 均不抛异常；
3. 运维侧：上线后先打 `/api/visual/eight-dim/health` 冒烟，再刷新前端。

### A3（重要）既有「36」断言要区分「护栏」与「计数」

- **必须保持不动**（宽度护栏）：`test_dim_spec_p0.py` 里 `len(P0)==36`、`dim_factor_indices` 合计 36、`test_legacy_rollback_keeps_width==36`；这些保护 ckpt 宽度，改了就是自毁护栏。
- **需要改**（计数型）：`test_wp_r2_processing.py:52` 的 `len(PROCESSING_REGISTRY) == len(DAY_AGGREGATION_REGISTRY) == 36` → 改为与 `P0 ∪ PANEL_EXTRA` 的长度比较。
- `day_agg_registry.py` 头部注释「键与 CROSS_ATTENTION_FACTOR_METRICS_P0 完全一致」需改为「与 P0 ∪ PANEL_EXTRA 一致」。

### A4（建议）补结构锚

`STRUCTURAL_ANCHOR_VALUE`（[registry.py:41-54](../dreambuddy_evolution/feature_layer/registry.py)）目前无新因子的平衡点：
- `opt_put_call_oi_ratio: 1.0`（看跌/看涨平价轴，教科书中性点）；
- `smart_buy_tx_ratio: 0.5`（买卖笔数均衡）；
- `social_sentiment_breadth: 0.5`（情绪广度中性）；
- `dvol_btc`、`smart_holder_pct` 不设结构锚（无公认平衡点，只保留滚动 z 与相对历史）。

---

## 2. 工程视角

### E1（重要）6 个新指标所需字段已就绪，SPEC 需写明不新增采集

**证据**（18 记录 metrics 已含）：
- `searchCount24h → search_count_24h`、`smartMoneyHoldingPercent → smart_money_pct`、`holders → holders`（[binance_web3_market_collector.py:44-64](../../18-数据获取中心/data_center/collectors/chain/binance_web3_market_collector.py)）；
- 聪明钱组：`countBuy/countSell → tx_count_buy/sell`、`traders → smart_traders`、`inflow → inflow_usd`（同文件 382-395）；
- 社交组：`sentiment → sentiment_score`（`_SENTIMENT_SCORE` 映射），`raw.tagInfoList` 已保留（同文件 276-297）。

**结论**：T5 只需改 `aggregate_web3_metrics`（纯函数），**不需要**动三个采集器的字段映射。SPEC 需显式写明，避免实现时重复采集与字段漂移。

### E2（重要）`holders_tag_smart_share` 口径不存在，需换字段

无「KOL/聪明钱持有人数量」进入聚合输入；可用的是 `smart_money_pct`（聪明钱持仓占比）。改为：
`web3_smart_holder_pct_med = median(smart_money_pct)`，语义「持仓结构健康度（positional / inverse / reversal）」，与 L4_meme 的 `top10_conc` 不同构。

### E3（重要）DVOL 必须丢弃未收盘日

Deribit 返回含当日未完成 bar；`eod_ts_from_unix` 会把盘中价钉到当日 23:59:59，等于用未收盘价冒充收盘价。修订：`ts + 86400 <= now` 才写入（或显式 `--include-partial` 调试开关，默认关闭）。

### E4（重要）不改既有指标口径，改为「新增 clean 指标」

直接改 `web3_hype_med / web3_sentiment_mean` 的样本集合，会让 40 域 L4_meme 的温度/结构风险出现无法解释的跳变，且与用户 2026-11-20「同一指标不得两处口径」的治理方向相悖。

修订：**既有 5 个字段逻辑一行不动**；C2 新指标全部基于「剔除股票后的子集」自算，另加 `web3_crypto_sample_count` 观测代表样本量。代价是 `hype/sentiment` 在 23 域与 40 域口径不同——这是**有意为之**：C2 用干净横截面，L4_meme 保持历史连续。

### E5（建议）测试清单要分「新增」与「更新」

- 新增：`test_panel_registry_decoupling.py`、`test_backfill_dvol.py`、`test_binance_web3_aggregator_c2.py`、`test_c2_extra_factors.py`；
- 更新：`test_factor_semantics.py`（因子数 +8）、`test_wp_r2_processing.py:52`（计数）；
- 不动：`test_dim_spec_p0.py` 全部 36 断言、`test_factor_coverage_audit.py`（仅覆盖 P0，语义正确）。

---

## 3. 风险视角

| 风险 | 触发条件 | 影响 | 控制 |
|---|---|---|---|
| R1 共线双计 | DVOL 与 VIX 同时进力量合成 | 情绪波动通道权重被放大 | `requires_pairing` + 竞赛组 `vol_fear`；验收给出两序列相关系数 |
| R2 报告基线漂移 | 新增 8 因子后审计显示 43/44 | 被误判为「回归」或「数据异常」 | 报告头注明因子数变化；对比只对同因子 |
| R3 前端拥挤 | C2 从 5→13 因子 | 卡片溢出/可读性下降 | T8 加布局验收（1440/1280 宽度） |
| R4 torch-free 无守护 | 未来有人把 extras 挪回 bridge | 两套注册表重现（静默） | CI 断言 health 输出因子集 == 投影注册表因子集 |
| R5 快照因子噪声 | 聪明钱榜仅 7 行 | 参与度/笔数比抖动 | `candidate_eligible=False` + warming_up；90 天内不进结论 |
| R6 回填误写生产 | 本地直接跑回填 | 生产库污染 | 只在云端 `sudo -u luke` + 备份 + dry-run + 二次幂等验证 |

---

## 4. 必改清单（映射到 SPEC 章节）

1. **§FR-1 / §Constraints**：extras 迁到 `feature_layer/panel_extra_factors.py`；明确「原子提交」与 torch-free 一致性。
2. **§FR-2**：DVOL 仅写已收盘日。
3. **§FR-4**：改为「不改既有指标，新增 clean 指标 + `web3_crypto_sample_count`」。
4. **§FR-5**：`web3_smart_holder_pct_med`（=`smart_money_pct` 中位）替换原 `holders_tag_smart_share`；明确全部取自现成 metrics。
5. **§FR-6**：补结构锚（A4）与「注册完整性自检」测试。
6. **§AC-5**：改断言为「既有 5 指标值不变 + clean 指标只算 crypto 样本」。
7. **§AC-10（新增）**：torch-free 一致性 —— health 因子集 == 投影注册表因子集。
8. **§Open Questions**：股票剔除判定收敛为 `social` 用 `tagInfoList`、`rank` 用 `stockCompanyName`（不可互替）。

## 5. 通过条件

- 上述 8 条修订落入 SPEC v0.2 与 PLAN v0.2；
- 两条阻塞项（A1/A2）在 PLAN 中有可验证任务与测试；
- 复评触发：若实施中发现 18 记录缺字段、或 Deribit DVOL 历史不足 250 天，需回评审。
