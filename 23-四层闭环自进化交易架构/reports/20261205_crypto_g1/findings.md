# 加密 G1 就绪度审计（Phase 1a）

- as_of: `2026-12-05`
- 标的池: 40 域 `asset_classes.py`，crypto 22 个
- 结论: **BLOCKED**
- 阻塞门禁: G1-U2, G1-U3, G1-U5
- 归一化数据源: `WAITING_FOR_18_SNAPSHOT`
- 只读：未写库、未训练、未部署

## G1 记分卡

| 门禁 | 项目 | 状态 | 证据 |
|---|---|---|---|
| G1-U1 | 标的池唯一来自 40 域注册表 | **PASS** | crypto members=22, G1 anchors=['BTC', 'XAU', 'CL', 'US500', 'JP225', 'TLT'] |
| G1-U2 | 逐标的 OHLCV/成交量覆盖 | **BLOCKED** | DAL /Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/19-数据访问层/data/dreambuddy_core.db，0/22 标的达标 |
| G1-U3 | 逐标的 C1 微观结构（funding/OI/清算/多空/taker） | **BLOCKED** | 0/5 表有数据；总行数 0 |
| G1-U4 | 市场级八维因子覆盖 | **PASS** | 36 因子中 34 可训练；无观测 ['stablecoin_total'] |
| G1-U5 | PIT（发布/可用/vintage/revision） | **BLOCKED** | vintage 等级 {'C_BACKFILL': 7, 'C_BATCH_OBSERVED': 24, 'C_LIVE_OBSERVED': 4, 'D_UNVERIFIED': 1}；published_at/revision_id 缺失 |
| G1-U6 | donor/补维拒绝规则 | **PARTIAL** | 策略已写入跨资产评估稿；尚未有逐标的补维统计与消融 |
| G1-U7 | F/R/HJB/N5/ESS 唯一计权台账 | **PASS** | 6 组件唯一 owner；13 个唯一计权字段；禁止二次乘权已登记 |
| G1-U8 | 未来扰动不变性 | **PASS** | 3 个 as_of 切点 PASS，负控可检出泄漏 |
| G1-U9 | 只读与回放基线 | **PASS** | 本轮仅读；未写库/未训练/未部署 |

## 逐标的覆盖

| 标的 | 层级 | 市场级代理 | 自有 OHLCV | 自有衍生品 | 状态 |
|---|---|---|---|---|---|
| BTC | L1_anchor | True | False | False | BLOCKED_OWN_DATA |
| ETH | L2_major | True | False | False | BLOCKED_OWN_DATA |
| SOL | L2_major | True | False | False | BLOCKED_OWN_DATA |
| AVAX | L3_growth | True | False | False | BLOCKED_OWN_DATA |
| LINK | L3_growth | True | False | False | BLOCKED_OWN_DATA |
| ADA | L3_growth | True | False | False | BLOCKED_OWN_DATA |
| DOGE | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| PEPE | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| WIF | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| BNB | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| XRP | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| SUI | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| APT | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| DOT | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| ATOM | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| LTC | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| ARB | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| OP | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| UNI | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| AAVE | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| NEAR | L4_meme | True | False | False | BLOCKED_OWN_DATA |
| HYPE | L3_growth | True | False | False | BLOCKED_OWN_DATA |

## 数据源现状

| 库 | 表 | 存在 | 行数 | symbol 数 |
|---|---|---|---:|---:|
| dreambuddy_core.db | mm_funding_rate | True | 0 | 0 |
| dreambuddy_core.db | mm_open_interest | True | 0 | 0 |
| dreambuddy_core.db | mm_liquidation | True | 0 | 0 |
| dreambuddy_core.db | mm_long_short_ratio | True | 0 | 0 |
| dreambuddy_core.db | mm_taker_volume | True | 0 | 0 |
| dreambuddy_core.db | mm_funding_rate | False | 0 | - |
| dreambuddy_core.db | mm_open_interest | False | 0 | - |
| dreambuddy_core.db | mm_liquidation | False | 0 | - |
| dreambuddy_core.db | mm_long_short_ratio | False | 0 | - |
| dreambuddy_core.db | mm_taker_volume | False | 0 | - |

- 本地行情文件命中: 0

## 结论

加密 G1 **无法关闭**：标的池已对齐 40 域，但本地快照缺少逐标的 OHLCV 和衍生品微观结构，PIT 也只有回填级证据。市场级八维代理存在，但不能冒充逐标的 own 覆盖。

下一步需要在云端只读快照或授权导出中补齐：
- 逐标的 OHLCV（至少日线+成交量，最好 1h）
- 逐标的 funding_rate / open_interest / liquidation / long_short_ratio / taker_volume
- 每类数据的 published_at/available_at/ingested_at 与 revision_id

补齐前不进入 Phase 2，也不训练、不部署。
