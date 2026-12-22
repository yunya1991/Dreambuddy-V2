# DIAGNOSIS — 29 域 M1 模型训练效果与特征诊断（v0.1）

> 日期：2026-12-22　范围：`29-事件驱动策略系统` M1 轻量模型（LightGBM + 等渗校准）
> 数据来源：云端 `43.160.201.117` 生产产物（`runtime/m1_retrain_{24h,4h}.json`、`models/model_manifest.json`、`models/event_model_v1.txt`）
> 结论：**训练在持续运行，但模型无有效增量；系统准入护栏已正确拦截，未影响生产**。根因顺序是「标签口径 → 特征结构 → 校准器」，不是「训练没跑」。

## 1. 训练是否持续：是

| 项 | 实测值 |
|---|---|
| 调度单元 | `dreambuddy-m1-retrain.timer`（enabled）、`dreambuddy-m1-features.timer`（每 5 min） |
| 最新模型 | `models/event_model_v1.txt`，2026-12-21 18:05 |
| 双前瞻通道 | 24h（`models/`）、4h（`models_4h/`） |
| 样本新鲜度 | `latest_event_ts=2026-12-18T18:51:50Z`，`sample_age_days=2`，`stale=false` |
| 样本规模 | 24h：5011 行 / 1263 事件；4h：8738 行 / 1262 事件 |

训练链路本身健康，不存在「停止训练」问题。

## 2. 效果差的量化证据（24h，最新 manifest）

| 指标 | 值 | 判读 |
|---|---|---|
| `brier_m0` | 0.354266 | 无模型基线 |
| `brier_m1_raw` | 0.244517 | 模型原始输出 |
| `brier_m1_cal` | 0.253649 | **等渗校准后反而变差 +3.7%** |
| `brier_base` | 0.246296 | 仅用基准率（永远输出上涨频率） |
| `edge_vs_base` | **-0.029855** | 模型**不如**基准率 |
| `hit_rate`(test) | 0.484487 | 低于 50% |
| `balanced_accuracy` | 0.515657 | 接近随机 |
| `hit_rate`(valid) | 0.583658 | valid 好、test 崩 → 分布漂移 |

4h 通道同向且更差：`brier_m1_raw=0.265263` vs `brier_base=0.221521`，`edge_vs_base=-0.362988`。

**核心事实**：40 个特征只把 Brier 从 0.2463（基准率）拉到 0.2445，改善 0.002 —— 特征几乎未提供超出「事件基础发生率」的信息。

### 准入拦截是正确的

| 拦截来源 | n | 命中率 | 误拦率 | 扣费后净收益 |
|---|---|---|---|---|
| 模型拦截 | 843 | **0.4223** | 0.5777 | **-5.53999** |
| 规则拦截 | 873 | 0.5006 | 0.4994 | **+4.49816** |

模型拦截命中率比规则低 7.8pp，净收益由正转负。准入输出 `live_allowed=false` /
`shadow_allowed=false` / `brier_gate_test=false` / `veto_gate.passed=false`，
`model_block_hit_ge_0.55` 与 `model_block_net_positive` 均未通过。**护栏有效，未污染生产。**

## 3. 特征工程的四个具体缺陷

40 个特征按来源分三组：事件/矩阵统计（约 19 个，`matrix_score`/`stat_score`/`ev_*`）、
量价（约 13 个，`vol20`/`mv_*`）、类别编码（3 个）。

### 3.1 市场特征压过事件特征

增益 top12（LightGBM `feature_importances`）：

```
mv_funding_z 42 | mv_atr_compress 30 | matrix_score 18 | stat_score 17 | stat_usable 13
zscore 13 | event_type_code 11 | asset_class_code 10 | mv_available_n 10 | sub_type_code 9
vol20 7 | mom20 7
```

两个纯市场微结构特征（资金费率 42 + 波动率压缩 30 = 72）**超过**全部事件相关特征之和
（matrix 18 + stat 17 + type 11 + sub_type 9 = 55）。模型在学「市场何时会涨」，
而非「该事件对某桶的方向影响」，与建模范式（证据包 → 方向/强度）背离。

### 3.2 同源冗余

`matrix_score` / `stat_score` / `zscore` / `ev_zscore` / `ev_percentile` /
`ev_x_matrix_corr` / `ev_x_dir_score` 七路均来自「历史同类事件统计」，彼此高度共线，
等于同一信号重复喂入七次，稀释了其他特征的学习空间。

### 3.3 关键信号缺失（40 个特征中不存在）

- **来源门四维**：`importance` / `credibility` / `source_count` / `actor` —— 29 域可信度体系完全未进模型；
- **即时冲击**：事件后首根 bar 的跳空、成交量异常、首 1h 收益；
- **事件密度**：近 30 天同类事件计数、同日多事件共现；
- **时间特征**：事件距今天数（`mv_event_decay` 只覆盖衰减，不含绝对时序）、时段/星期。

### 3.4 零增益与校准伤害

- 零增益特征 4 个：`mv_cycle_pos`、`mv_oi_change`、`mv_long_short`、`mv_vol_regime`；
- `micro` 变体校准严重恶化：`brier_m1_raw=0.257918` → `brier_m1_cal=0.327369`（**+26.9%**），
  疑似小样本等渗回归过拟合；24h 主变体同样为负向（0.2445 → 0.2536）。

## 4. 更根本的根因：标签口径把市场漂移当信号

| 指标 | train | valid | test |
|---|---|---|---|
| `up_rate` | 0.5061 | 0.5460 | **0.4391** |

测试期市场整体下跌（上涨率 43.9%），模型在训练期学到的「偏涨」先验在测试期全部反向。
这与 2026-12-22 在 `geopolitical_conflict` 上验证的结论同源：
**绝对收益标签混入了样本期单边行情**。

4h 通道更明显（`edge_vs_base=-0.363`）：窗口越短，行情漂移在收益中的占比越高。

因此修正顺序必须是「先标签、后特征」：标签含漂移时，堆特征只会让模型更准确地拟合漂移。

## 5. 改进优先级

| 优先 | 动作 | 依据 |
|---|---|---|
| **P0** | 训练标签改用**超额收益**（复用 `scripts/recompute_excess_labels.py`），并保留 4h/24h/72h 多窗口 | 绝对标签下 energy「55% 命中」实为漂移假象（超额 41%） |
| **P1** | 补来源门四维（`importance`/`credibility`/`source_count`）+ 即时冲击 + 事件密度 | 可信度体系未进模型，属最大信息缺口 |
| **P2** | 删 4 个零增益特征，合并 7 路同源统计特征 | 降噪，提升有效特征权重 |
| **P3** | 复核校准器：小样本等渗回归过拟合（`micro` 变体 +26.9%），评估样本门槛或改 Platt | 校准持续伤害 Brier |

**P0 完成判据**：`edge_vs_base > 0` 且 `hit_rate(test) ≥ 0.52`；
未达标则维持 `live_allowed=false`，不进入 shadow。

**执行状态（2026-12-23）**：P0、P3 已完成并生产生效；**P1 已实测关闭**（两组特征在本地与
云端 24h 通道 Δimprovement 均 ≤0，4h/entry 通道样本不足，详见 §8）；**P2 已落地 drop4**
（43 → 39 维，零损失，详见 §9）。

## 6. P0 实验结果（2026-12-22，raw vs excess 对照）

同批 8738 行样本、`horizon=24h`、`scripts/compare_label_modes.py` 实测：

| 指标 | raw（绝对收益） | excess（超额收益） | 变化 |
|---|---|---|---|
| `brier_m1_raw` | 0.257918 | 0.250667 | -0.0073 ↓好 |
| `brier_m1_cal` | 0.327369 | **0.199816** | **-0.1276 ↓好** |
| `brier_base` | 0.236807 | 0.195296 | -0.0415 |
| `edge_vs_base` | -0.382427 | **-0.023144** | **+0.3593 ↑好** |
| `hit_rate` | 0.520849 | **0.678544** | **+0.1577 ↑好** |
| `balanced_accuracy` | 0.552256 | 0.603937 | +0.0517 |

`edge_vs_base = (brier_base - brier_cal) / brier_base`，`brier_base = p(1-p)`（p 为测试集上涨率）。

**结论**：

1. **标签口径是主因，已确认**。方向命中率 52.1% → 67.9%，校准 Brier 0.3274 → 0.1998；
   校准器从「伤害模型」转为「有效校正」（raw 下校准恶化，excess 下改善 20%）。
2. **仍未通过 P0 判据**：`edge_vs_base=-0.0231`（需 >0），即 `brier_cal` 0.1998 仍略差于
   常数基准率 0.1953，差 0.0045。`shadow_allowed=false` 保持不变。
3. **瓶颈已从「特征」转移到「概率校准」**：命中率已达 67.9%，但概率质量不足以赢过常数基线。
   下一步优先级应调整——**P3 校准复核优先于 P1 补特征**。
4. **需警惕命中率的性质**：超额标签把目标从「绝对涨跌」变成「同期组内相对强弱」，
   67.9% 反映的是**横截面排序能力**，不等于「预测某桶会涨」。若模型转正，用途应定位为
   「同事件下选强/弱桶」，而非单桶多空择时。

**修正后的优先级**：P3 校准（Platt / 等渗样本门槛 / 正则）→ P1 补来源门特征 → P2 降冗余。

## 7. P3 校准复核结果（2026-12-22）

同一批 8738 行、`label_mode=excess`、`scripts/compare_calibrators.py` 实测。

### 24h 通道

| 校准器 | `brier_cal` | `brier_base` | `edge_vs_base` | `hit_rate` | shadow |
|---|---|---|---|---|---|
| isotonic（原） | 0.199816 | 0.195296 | -0.023144 | 0.6785 | False |
| **platt** | **0.190267** | 0.195296 | **+0.025747** | 0.6778 | **True** |
| shrink@0.5 | 0.191541 | 0.195296 | +0.019226 | 0.6785 | True |
| shrink@0.3 / 0.7 | ≈0.1928 | 0.195296 | +0.0126 | 0.6785 | True |
| shrink@0.9 | 0.196847 | 0.195296 | -0.007943 | 0.6785 | False |
| none | 0.250667 | 0.195296 | -0.283526 | 0.6452 | False |

### 4h 通道

| 校准器 | `brier_cal` | `edge_vs_base` | `hit_rate` | shadow |
|---|---|---|---|---|
| isotonic（原） | 0.240119 | -0.018997 | 0.5056 | False |
| **platt** | **0.227723** | **+0.033608** | 0.5056 | False（hit 未达 0.55） |
| shrink@0.5 | 0.230147 | +0.023320 | 0.5056 | False |

**结论**：

1. **等渗的阶梯过拟合被确认**：换用 2 参数的 Platt，24h `brier_cal` 0.1998 → 0.1903，
   `edge_vs_base` 由 -0.023 转为 **+0.026**，`shadow_allowed=True`；命中率几乎不变
   （0.6785 → 0.6778），说明改善来自概率质量而非阈值偏移。
2. **4h 通道校准同样改善**（edge -0.019 → +0.034），但 `hit_rate=0.5056 < 0.55`，
   shadow 仍为 False —— 短窗口方向不可预测，不因 brier 达标而放宽。
3. **shrink 效果随权重单调**：@0.9 已失效（-0.0079），说明需要比等渗更强的收缩但
   不如 Platt 直接。**最终选择 Platt**（参数最少、两通道一致最优）。
4. 生产默认已切换：`train_m1.py` 与 `retrain_m1_monthly.py` 的 `--calibrator` 默认 `platt`，
   `--label-mode` 默认 `excess`；4h/24h 两条 timer 无需改配置即生效。

### 生产重训落地（2026-12-22 实测）

两通道强制重训后 manifest 确认 `label_mode=excess`、`calibrator_kind=platt`：

| 通道 | `test_brier_cal` | `brier_base` | `edge_vs_base` | `hit_rate` | 准入 |
|---|---|---|---|---|---|
| 24h | 0.190267 | 0.195296 | **+0.025747** | 0.6778 | `shadow=false live=false` |
| 4h | 0.227723 | 0.235642 | **+0.033608** | 0.5056 | `shadow=false live=false` |

**否决点在 `veto_gate`，不在 brier**：

| 检查项 | 24h | 4h |
|---|---|---|
| `model_block_n_ge_30` | ✅ | ✅ |
| `model_block_net_positive` | ✅ | ✅ |
| `model_block_beats_rule_net` | ✅ **（质变）** | ❌ |
| `model_block_hit_ge_0.55` | ❌ | ❌ |
| `model_block_false_le_0.45` | ❌ | ❌ |

`veto_block_reason=opening_veto_gate_failed`，`opening_gate=fail`、`closing_gate=shadow_only`。

**这是本诊断最重要的分层结论**：概率校准已达标（brier 赢过常数基准率），
24h 的模型拦截净收益**已超过规则拦截**（`beats_rule_net=true`），
但**拦截动作的命中率（<55%）与误拦率（>45%）仍不达标**。
即「预测得准」不等于「拦得准」，后者才是开仓侧准入的真正门槛。
不应为过线而下调 0.55/0.45 门槛。

生产行为未变：`live_allowed=false`，交易仍走 M0/规则层，无风险暴露。

## 8. P1 实验结果（2026-12-22，来源门四维 + 即时冲击）

消融脚本：`scripts/experiments/exp_gain_p1_features.py`（4 个扩张窗口 55/70/85/100%，
embargo 5 天，`label_mode=excess`，`calibrator=platt`，逐窗口对比 base/source/shock/both）。
产物：`ml_data/experiments/gain_p1_{24h,4h}_excess.json`。

### 8.1 24h 通道（云端重建 365d 样本，4568 行，1126 个有标签事件）

| 组 | Δimprovement 均值 | Δedge_vs_base 均值 | 更优窗口 | 纳入 |
|---|---|---|---|---|
| `source`（四维） | -0.000363 | -0.002930 | 1/4 | ❌ |
| `shock`（即时冲击） | -0.000148 | -0.000562 | 1/4 | ❌ |
| `both` | -0.000252 | -0.001858 | 2/4 | ❌ |

本地同口径（5161 行、日线序列）复现一致：`source` +0.000248(2/4)、`shock` -0.001705(2/4)。
两组特征在两个数据集上都不为正，结论不依赖数据版本。

### 8.2 4h 通道：云端样本不足，无法评估

云端 365d 重建样本里 24h 标签 4568 行，但 4h 标签只有 **425 行**、entry 起算标签只有
**113 行**，都低于 `MIN_EVENTS=500` → `train_m1` 直接拒绝，Δ 全部 `n/a`。

本地（5161 行、日线序列，4h 标签 2428 行）曾得到 `source` +0.002041 / 3 窗口更优、
`shock` -0.000658，但幅度仅 0.2% 且与 24h 结论相反，属不稳定信号，**不作为纳入依据**。
要评估 4h 与即时冲击，必须先解决 8.4 的数据层缺口。

### 8.3 为什么来源门四维没有增量（测出来的原因）

| 候选列 | 取值分布 | 与现有特征最大 \|r\| | 判断 |
|---|---|---|---|
| `src_importance` | 仅 40/80 两档 | **1.000 vs `event_importance`** | **完全重复**，已在 43 维内 |
| `src_source_count_log` | 5139/5161 都是 1（std=0.031） | 0.054 | 近常量，无信息 |
| `src_credibility` | 4 档，61.9% 覆盖 | 0.570 vs `event_type_code` | 与事件类型共线 |
| `src_actor_known` | 61.9% 覆盖 | 0.595 vs `event_type_code` | 与事件类型共线 |

与 2026-12-01 的 `exp_gain_event_tag` 结论一致：**actor 系字段本质是 event_type 的影子**。
来源门真正的新信息（importance）早已以 `event_importance` 入模，重复喂入只会稀释特征空间。

### 8.4 即时冲击：方向性信号强，但数据层不支持评估，更不支持部署

* **单变量预检**（2008 行）：事件后首根 bar 收盘涨跌 ≥+0.5% 的样本续涨率 67.2%，
  ≤-0.5% 仅 39.3%，横盘 53.5%（28pp 分离）。⚠️ 该口径下首根 bar 落在 24h 标签窗口内，
  含自我实现成分，**不能作为结论**，只说明值得在干净口径下复测。
* **本地与云端覆盖率都只有 6%-7%**：`load_price_series` 取「结束最晚」的源，日线 DB
  常赢过小时线 klines。云端 83 个 `_1H.csv` 里只有 BTC（2025-10 起）、XAU（2025-12 起）、
  NVDA（2026-03 起）、DOGE（1 个月）覆盖到回放窗口，其余桶（us_index / us_etf / fx /
  energy / industrial_metal / rates_credit / apac_index）没有任何小时线。
* **entry 标签只有 113 行**：`forward_return_confirm_*` 要求事件后首根 bar 落在前瞻窗口内，
  日线桶常直接越界 → 无法凑够 `MIN_EVENTS=500`，`excess_confirm` 通道**训练不起来**。
  也就是说：即时冲击特征当前既没有足够样本评估，也没有可用的标签口径。
* **三个前置条件（缺一不可）**：
  1. **数据层**：19 DAL / klines 需提供覆盖全桶的小时线（当前最大缺口）；
  2. **决策时点**：必须改到 entry bar 收盘。现网 `run.py --interval 60` 每 60s 轮询，
     新闻到达时首根 1H bar 尚未收盘，线上拿不到 `shk_*` → 训练/服务偏斜；
  3. **标签口径**：必须切 entry 起算（`label_mode=excess_confirm`，已实现）。
* **量比未接入**：样本管线只携带收盘序列；有成交量的桶（BTC/DOGE/NVDA/SPY/XAU）
  为日线口径，且与已有 `mv_volume_ratio` 语义重复。
* 另注：`shk_above_ma` 与已有 `zscore` 的 |r|=0.767，即便数据补齐也属半冗余，
  复评时应只保留 `shk_bar_return` 与 `shk_entry_lag_h`。

### 8.5 已落地的代码（未入模）

* `event_driven/source_features.py`：四维抽取 + 桶内聚合（线上 `track.event_meta` 侧可复用）；
* `event_driven/shock_features.py`：`shk_bar_return` / `shk_above_ma` / `shk_entry_lag_h`，
  超出 `max_lag_h` 即整组中性；
* `abc_sample_builder.build_samples` 已把 `source_features` / `shock_features` 写进样本行；
* `m1_model.build_feature_rows` 会产出这两组列，但**未进 `FEATURE_NAMES`**，
  即当前模型口径不变（消融通过后再并入）。

## 9. P2 降冗余结果（2026-12-23，已落地 drop4）

脚本：`scripts/experiments/exp_p2_prune_features.py`；云端 365d 4568 行 / 1126 事件，
24h excess + platt，4 窗口。基准 `base`：improvement=0.8542、Brier(cal)=0.09162。

| 变体 | 维数 | Δimprovement | 更优窗口 | 判断 |
|---|---|---|---|---|
| `drop4`（删 4 个零增益） | 39 | +0.000027 | 2/4 | **落地**（零损失） |
| `drop_pct`（删 ev_percentile） | 42 | -0.000002 | 2/4 | 不落地 |
| `merge_z`（z 双口径→z_consensus） | 42 | +0.000076 | 3/4 | 不落地（幅度仅 0.009%） |
| `merge`（pct+z 全并） | 41 | -0.000531 | 2/4 | 不落地 |
| `both`（全叠加） | 37 | -0.000414 | 2/4 | 不落地 |

**判据口径**：新增特征要求 Δ>0（P1 口径）；**降维**要求「不显著变差」，因此 `drop4`
的 +0.003%（相对）视为零损失并落地，其余变体均为负或收益不足以抵消风险，不落地。

### 9.1 7 路「同源」实际只有一对真重复

| 关系 | \|r\| | 结论 |
|---|---|---|
| `ev_zscore` ↔ `ev_percentile` | 0.974 | 同一变量两种刻度（z / 0-100 分位） |
| `zscore` ↔ `ev_zscore` | 0.551 | 弱共线，不足以合并 |
| `ev_x_matrix_corr` ↔ 其他 | ≤0.21 | 它是**相关性聚合**，不是方向量，与本组不同源 |

因此「合并 7 路」在数据上不成立；`merge` 组的负增益就来自强行合并了本该独立的 z 双口径。

### 9.2 单变量信号（云端 4568 行，24h excess）

`ev_x_matrix_corr` +0.113 > `mv_vol_regime` +0.109 > `ev_x_dir_score` -0.086 >
`ev_percentile` -0.081 > `ev_zscore` -0.077 > `matrix_score` -0.000 > `stat_score` -0.005。

注意：被列为「零增益」的 `mv_vol_regime` 单变量 r 并不弱（+0.109），它的特征重要度为 0
是被 `mv_atr_compress` 遮蔽；但删除后整体指标不降，说明这份信息已被覆盖，可以删。

### 9.3 已落地改动

* `micro_features.MICRO_FEATURE_NAMES` 13 → 9 维（删 `mv_cycle_pos` / `mv_oi_change` /
  `mv_long_short` / `mv_vol_regime`），`FEATURE_NAMES` 43 → 39；
* 同步删除持仓量 / 多空比序列加载（`CryptoAuxSeries` 只留资金费率，减少 2 次 DB 查询）
  与 `REGIME_WINDOW` 常量；
* `mv_available_n` 上限随之 13 → 9（按 `provided` 实际计数，语义不变）；
* 单测：`test_micro_features` 更新为「P2 删除项不得回流」；
* **生产模型需重训后才生效**（旧 booster 特征数与新 FEATURE_NAMES 不一致会维度报错），
  因此按「pull → 重训 → 重启」顺序发布。

### 9.4 云端发布结果（2026-12-23，已修正目录口径）

**目录约定**（由两个 systemd unit 的 `--out` 决定，别混）：
24h → `models/`，4h → `models_4h/`；gate 通过 `EVENT_GATE_M1_HORIZON=24h` 读 `models/`。
首次手动 `--force` 未带 `--out`，4h 结果误写进 `models/`（覆盖 24h 槽），已按正确目录
重跑并校验 `label_horizon` 与目录一致。

**最终状态：两通道均 39 维 / excess / platt，`opening=fail`、`live_allowed=false`。**

| 通道 | test brier_cal | base | edge_vs_base | hit | improvement | 拦截 n | 拦对率 | 误拦率 | 净收益 |
|---|---|---|---|---|---|---|---|---|---|
| 24h | 0.1987 | 0.1953 | **-0.0175** | 0.628 | 0.3557 | 1238 | **0.4822** | **0.5178** | +8.10 |
| 4h | 0.2273 | 0.2356 | **+0.0355** | 0.465 | 0.4222 | 612 | **0.3954** | **0.6046** | +0.96 |

准入失败项（两通道相同）：`model_block_hit_ge_0.55=False`、`model_block_false_le_0.45=False`；
已过项：`n_ge_30=True`、`net_positive=True`、`beats_rule_net=True`。

**结论**：预测层确有改善（24h 命中 62.8%、相对 M0 提升 35.6%），但**拦截层不达标**——
模型判「该拦」的样本里只有 48% 真该拦，近一半是误拦；4h 更差（拦对率 39.5%）。
另外 24h 的 `edge_vs_base` 在本轮变成 -0.0175（P3 实验时为 +0.0257），说明该 edge 不稳定，
需在准入层而不是继续加特征上找出路。

## 10. 复现方式

```bash
# 训练指标（云端）
cat 29-事件驱动策略系统/runtime/m1_retrain_24h.json
cat 29-事件驱动策略系统/models/model_manifest.json

# 超额收益标签重算（本地/云端均可）
python3 29-事件驱动策略系统/scripts/recompute_excess_labels.py \
  --samples 29-事件驱动策略系统/ml_data/event_samples_365d_ev_micro.jsonl \
  --out /tmp/excess.jsonl

# 特征重要度
python3 -c "import re,json; t=open('models/event_model_v1.txt').read(); print(t.split('feature_importances:')[-1][:1200])"

# P1 特征消融（来源门四维 + 即时冲击）
cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_gain_p1_features.py \
  --label-horizon 24h --label-mode excess

# P2 降冗余消融（删零增益 + 合并同源）
python3 scripts/experiments/exp_p2_prune_features.py \
  --samples /tmp/p1_samples_365d.jsonl --label-horizon 24h

# 云端口径（须用 venv-trading，系统 python3 无 lightgbm）
ssh ubuntu@43.160.201.117 'cd /home/luke/dreambuddy/29-事件驱动策略系统 && \
  sudo -n -u luke -H nohup /home/luke/venv-trading/bin/python scripts/build_event_samples.py \
  --days 365 --with-evidence --with-micro --with-dal --structured --derive-sources \
  --out /tmp/p1_samples_365d.jsonl > /tmp/p1_build.log 2>&1 &'
sudo -n -u luke -H /home/luke/venv-trading/bin/python scripts/experiments/exp_gain_p1_features.py \
  --samples /tmp/p1_samples_365d.jsonl --label-horizon 24h --label-mode excess \
  --out /tmp/p1_gain_24h_excess.json
```

## 11. 24h 预测能力的当前出口：前端只读展示（2026-12-23）

用户决策：**「既然预测准，24h 的预测能力可以先在前端先展示；拦得准这个能力我们后面再继续优化」**。

据此把「预测」与「拦截」两条能力拆开处置：

| 能力 | 现状 | 出口 |
|---|---|---|
| 24h 概率预测（排序/校准） | 已过校准门槛（`edge_vs_base` 曾 +0.026，本轮 -0.018 波动） | **前端只读展示**，`EventReasoningPanel` 新增 `M1PredictionCard` |
| 拦截动作（veto） | 未达标（拦对率 48.2% / 误拦 51.8%） | 维持 `live_allowed=false`，交易仍走 M0/规则层，**不因展示而放开** |

展示口径（见 SPEC/DESIGN/REVIEW/PLAN `*-M1影子预测前端只读展示-v0.1` 与 `DESIGN-29-M1-display-{arch,data}.md`、`-frontend.html`）：

- 快照 `event-reasoning.current.m1` 白名单透传 12 字段 + `probabilities`，不新增 API 路由、不新增 Tab；
- 前端固定标注「影子 / 未准入 / 仅供参考」+ 免责块，**不提供任何开平仓入口**；
- `current.m1` 缺失或 `available=false` 时按空态降级，不影响宏观推理与资产影响板；
- 4h 通道不展示（`hit_rate=0.5056` 未过方向门槛）。

后续「拦得准」的优化路径不变：`model_block_hit_ge_0.55` / `model_block_false_le_0.45` 两条门槛
在预测质量稳定（`edge_vs_base` 连续多轮 >0）后再评估，**不得为过线而下调阈值**。

## 12. 「拦得准」两条改法的实测量化（2026-12-23）

针对「训练用预测胜率、验收用拦截精确率」的目标错位，测了两条改法
（脚本 `scripts/experiments/exp_veto_objective.py`，云端生产样本 8738 行 →
valid 1191 / test 1319 条 veto 记录，24h 通道，口径与 `veto_shadow.compare` 一致）。
基线复现了生产 manifest：model `n=1238 / hit=0.4822 / false=0.5178`，**口径对齐**。

| 方案 | valid 选中 margin | test n | test hit | test false | net_after_cost | 过线 |
|---|---|---|---|---|---|---|
| 现状（model，固定 0.05） | 0.05 | 1238 | 0.4822 | 0.5178 | 8.1010 | ✗ |
| 规则基线（only rule） | — | 873 | 0.5006 | 0.4994 | 4.4982 | 参考 |
| **A｜精确率选阈**（valid 上取精确率最高且 n≥30） | 0.15 | 1087 | 0.4545 | 0.5455 | 6.3967 | ✗ |
| **A2｜按验收口径选阈**（valid 上 n≥30 且 hit≥0.55 且 false≤0.45） | 无可行解 | — | — | — | — | ✗ |
| **B｜模型×规则交集**（policy=both，同法选阈） | 0.15 | 526 | 0.5171 | 0.4829 | 3.8668 | ✗ |
| **B2｜交集 + 验收口径选阈** | 无可行解 | — | — | — | — | ✗ |
| B 事后最优点（margin=0.02，**test 上看的，不可用于选阈**） | 0.02 | 646 | 0.5402 | 0.4598 | — | 接近 |
| X｜判对口径改超额收益（margin=0.05） | — | 1238 | 0.3134 | 0.6866 | — | ✗ |

### 结论

1. **两条改法都过不了线，但失败原因不同**。
   - A/A2：**valid 上根本不存在** 满足「n≥30 且 hit≥0.55」的 margin（A2 无可行解），
     A 只能退化成「valid 上相对最好」→ test 反降到 0.4545（比现状还差 2.8pp）。
     即「把目标换成精确率」这一层改不动结果，因为**问题不在目标函数，在信号本身**。
   - B：交集方向**确实有效**——test hit 从 0.4822 升到 0.5171（最佳点 0.5402），
     且优于规则单独 0.5006，是唯一朝正确方向单调移动的方案；但距 0.55 仍差 1~2pp，
     false 也仍高于 0.45。**方向对、幅度不够**。
2. **收紧阈值会让精确率下降**（test 前沿：margin 0.02→0.15，model hit 0.4869→0.4545）。
   即「模型越自信 → 越可能拦错」，置信度与「拦对」不相关甚至反向。
   因此继续调 margin / 调阈值这条路是死路，**不得为过线下调 0.55/0.45**。
3. **口径错位不是唯一原因**：把判对标准从绝对收益换成超额收益（X），hit 反而降到 0.3134，
   说明该模型在「同组相对强弱」上同样没有可用的拦截信号，而不是「训超额、验绝对」这一处错配所致。
4. **valid→test 漂移是硬伤**：A/B 在 valid 上选出的 margin 到 test 上全部失效
   （本地同口径复现同样现象：valid 选 0.35 → test n=23、hit 0.17）。
   任何「valid 上选阈值」的做法在当前样本规模（valid 1191 条）下都不可靠。

### 下一步（不在本轮落地）

- 走「换个信号源」而不是「换个阈值」：拦截侧需要**独立的否决信号**（如规则方向 × 波动/流动性状态），
  而不是复用同一个方向模型的置信度；
- 若要继续用 M1 做拦截，需先解决 valid→test 漂移（扩样本、按 regime 分层选阈、或以 rolling 窗口
  做 walk-forward 选阈），并留出至少一个独立留出期验证；
- 当前生产保持 `live_allowed=false`，展示层（§11）不受影响。

## 13. 独立否决信号实测（规则方向 × 波动/流动性 regime，2026-12-23）

脚本 `scripts/experiments/exp_independent_veto.py`，样本 `ml_data/event_samples_365d_ev_micro.jsonl`
（8738 行，含 `micro_features`/`features` 嵌套），规则 `on=0.75`，5 个时间块做
**walk-forward 选过滤**（每块只用之前的数据按「n≥30 且精确率最高」选条件）。

| 方案 | n | hit | false | net | 过线 |
|---|---|---|---|---|---|
| rule-only（全样本） | 6862 | 0.4843 | 0.5157 | -0.377 | ✗ |
| M1 model（§12 基线，参考） | 1238 | 0.4822 | 0.5178 | +8.10 | ✗ |
| **独立信号 walk-forward 汇总** | 337 | **0.5371** | 0.4629 | +0.384 | ✗（差 1.3pp / 1.3pp） |
| ↑ 同上，逐块 | b1 47 / 0.617 · b2 119 / 0.5546 · **b3 37 / 0.1622** · b4 134 / 0.5970 | | | | 3/4 块达标 |

**被反复选中的条件**：4/4 块都选 `mv_oi_change < 中位数`（持仓量变化低），
全样本口径下它是唯一 hit>0.55 的过滤（n=444，hit 0.5518）。

### 结论

1. **独立信号优于模型置信度**：同一数据上 0.5371 vs 0.4822（+5.5pp），
   且选中条件在 4 个块上完全一致（不是随机挑中），机制可解释：
   OI 变化低＝无仓位拥挤，事件冲击更易按基本面方向兑现；
   OI 大幅变化时多为资金博弈对冲，方向被吃掉。
2. **仍差 1.3pp 未过线**，且 block3 崩塌（hit 0.162）——**漂移问题没有被 walk-forward 解决**，
   只是把「选条件」这一步稳住了；真正的风险是 regime 本身会反转。
3. **覆盖率代价大**：`mv_oi_change<中位数` 只覆盖规则拦截样本的 6.5%（444/6862），
   拦截动作会从「高频」变成「极稀疏」，需按月度粒度核对是否还能满足 `n≥30`。
4. 因此「独立否决信号」方向成立但**不足以单独上线**；下一步应做
   （a）条件组合/连续权重以提覆盖，或（b）按块稳定性门槛（连续 3 块 hit≥0.55）替代单点过线。

## 14. 条件组合提覆盖实测：精确率-覆盖率是纯权衡（2026-12-23）

脚本 `scripts/experiments/exp_independent_veto_combo.py`（同批 8738 行、5 块 walk-forward，
每块只用训练块筛出「n≥20 且 hit≥0.53」的精确条件，再做 OR/AND 组合）。

| 策略 | n | 覆盖率 | hit | false | net | 过线 |
|---|---|---|---|---|---|---|
| rule_only | 5215 | 100% | 0.4786 | 0.5214 | -0.083 | ✗ |
| **or1**（仅 OI 条件） | 337 | 6.5% | **0.5371** | 0.4629 | +0.384 | ✗ |
| or2（OI + funding_z） | 1538 | 29.5% | 0.4902 | 0.5098 | +2.842 | ✗ |
| or3（OI + funding + atr） | 4004 | 76.8% | 0.4713 | 0.5287 | -0.599 | ✗ |
| and2（OI ∩ funding_z） | 1325 | 25.4% | 0.4996 | 0.5004 | +3.224 | ✗ |

> 覆盖率口径：**该过滤下仍被拦的笔数 ÷ 同期规则层原本会拦的笔数**（walk-forward 4 个测试块，
> 规则拦截 5215 笔）。不是事件覆盖率，分母与总事件行数 8738 无关。

**结论：提覆盖必然稀释精确率，且是单调的**（覆盖率 6.5%→29.5%→76.8% 对应 0.5371→0.4902→0.4713）。
第二个条件 `mv_funding_z>=med`、第三个 `mv_atr_compress<med` 自身的精确率低于 OI 条件，
OR 进来只会把整体拉回规则水平；AND 也不占优（0.4996，且覆盖仅 19.3%）。

即：**「覆盖 n≥1000（≈同期规则拦截的 19%）且 hit≥0.55」在当前可用的 regime 特征上不存在**
（精度-覆盖前沿整段压在 0.55 之下）。继续在这条线上调条件/调组合属于无效搜索。

### 由此确定的路线判断

1. 若坚持「二元拦截」，只能接受 4.9% 覆盖的极稀疏否决（or1），
   其价值定位是「少量高置信否决」而非「全面拦截」，且仍需解决 block 级翻转（§13 block3）。
2. 更匹配数据现状的做法是**把该信号用于连续动作**（减仓比例/仓位缩放/target 调整），
   连续动作只要求「相关性/排序」而非「子集精确率≥55%」，天然规避精度-覆盖权衡。
3. 无论走 1 还是 2，`live_allowed` 保持 false，直到有独立留出期验证。

## 15. 口径统一测试：raw（绝对收益）标签反而更危险（2026-12-23）

起因：M1 训练标签是 excess（同批桶内相对强弱），而 veto 判对用的是绝对前瞻收益，
需确认「统一改绝对收益」是否更好。做法：`exp_veto_objective.py` 新增 `--label-mode`，
判对逻辑**恒用绝对前瞻收益**（拦空单须价格上涨才算对），两口径同批 8738 行、同 split、同 Platt。

| 口径 | valid@margin0.05 | test@margin0.05 | 结论 |
|---|---|---|---|
| excess（现网） | n=1123 · hit 0.4328 · false 0.5672 · **未过** | n=1238 · hit 0.4822 · false 0.5178 · 未过 | 两段一致地不过 |
| **raw（绝对）** | n=1178 · hit **0.5756** · false 0.4244 · **四条 gate 全过** | n=1262 · hit **0.3970** · false **0.6030** · 崩 | **假过线** |

规则基线（同批 test）：n=873 · hit 0.5006 · false 0.4994。

组合策略（模型×规则交集）test：excess n=526/hit 0.5171；raw n=96/hit 0.5417（样本过小）。

### 结论：raw 不是「更统一」，而是把单边行情放大

1. **raw 在 valid 上一次性通过 n≥30 / hit≥0.55 / false≤0.45 / net>0 四条门槛**，
   而 test hit 只有 0.3970、误拦 60.3%。这是最危险的形态——
   若按 valid 决策，模型会被放行，线上每 5 笔拦截就有 3 笔拦错。
2. 机制即 §4 的根因：训练/valid 期上涨率 0.506 / 0.546，test 期 0.439。
   绝对收益标签把这段单边行情写进模型，valid 因此「看起来」很准，test 立刻反噬。
   excess 去掉组内共同涨跌后，valid/test 方向一致（0.4328 → 0.4822，都不过但不反转）。
3. 因此**不应把训练标签从 excess 改成 raw**。真正需要统一的不是标签口径，而是
   **评估切分**：单次 valid 选出的 margin 不可信（raw 已证伪），必须改成按时间块
   walk-forward + 独立留出期，并要求「连续 ≥3 块达标」才允许过线。
4. 判对逻辑本身无需改动（已是绝对前瞻收益口径），本次未改任何阈值与准入，
   `live_allowed` 保持 false。

## 16. 落实：准入改为「尾部连续 3 个时间块达标」（2026-12-23）

§15 证明单点区间（valid 或 test 整体）会被样本期单边行情骗过，故把开仓准入从
「单区间达标」升级为「分块稳定性达标」。

### 口径

| 项 | 值 |
|---|---|
| 分块方式 | 评估窗口（test 段）按 `ts` 升序等分为 `BLOCK_COUNT=6` 块 |
| 单块达标 | `n≥30` 且 `hit≥0.55` 且 `false≤0.45` |
| 整体达标 | **尾部连续** `BLOCK_REQUIRED_RUN=3` 块全部达标 |
| 缺字段处理 | fail-closed（无 `block_stability` 视为不达标，继续关闸） |

### 落地位置

- `event_driven/veto_shadow.py::block_stability`：分块统计 + 尾部连跑计数，返回
  `passed / consecutive_passed / per_block`；
- `scripts/retrain_m1_monthly.py::_evaluate_variants`：按 `ts` 同步重排 rows 与 probs
  后生成记录，产出 `veto.block_stability`；
- `scripts/retrain_m1_monthly.py::_veto_gate`：新增检查
  `model_block_consecutive_blocks_ge_3`，与既有`n/hit/false/net/beats_rule` 同为必要条件；
  manifest `gate.veto_gate.block_stability` 留全量分块明细，便于审计。

### 现状影响

生产的 24h 通道在首块即不达标（`hit 0.4822 < 0.55`），故 `opening_gate` 继续为 `fail`、
`shadow_allowed=false`、`live_allowed=false`，**生产行为无变化**。新增门槛只会在未来
模型真正达标时，额外要求它「连续稳 3 块」，避免再次出现 §15 那种 valid 假过线。

回归：`tests/test_veto_shadow.py`（4 个分块用例）、`tests/test_retrain_veto_gate.py`
（新增「连续块不足」「缺字段 fail-closed」两例）与全量 veto/retrain/light_model 相关
用例 112 项全部通过。

### 16.1 云端 dry-run 实测（2026-12-23，24h，selected=micro）

```
gate: shadow_allowed=False live_allowed=False g2_mode=valid opening=fail closing=shadow_only
veto_checks: n_ge_30=True hit_ge_0.55=False false_le_0.45=False net_positive=True
             beats_rule_net=True consecutive_blocks_ge_3=False
block_stability: passed=False consecutive=0/3 blocks=6
  block0 n=185 hit=0.6000 false=0.4000 passed=True
  block1 n=189 hit=0.5238 false=0.4762 passed=False
  block2 n=219 hit=0.5936 false=0.4064 passed=True
  block3 n=219 hit=0.3607 false=0.6393 passed=False
  block4 n=218 hit=0.5183 false=0.4817 passed=False
  block5 n=208 hit=0.3125 false=0.6875 passed=False
```

两个关键读数：

1. **新门槛已生效且 fail-closed**：`model_block_consecutive_blocks_ge_3=False`，
   尾部连续 0 块达标（block5 只有 hit 0.3125），开仓继续 `fail`。
2. **拦截能力随时间单调衰减并被反转**：block0 0.60 → block5 0.31。
   与 `valid hit=0.7464` 形成极端反差（valid 比 test 尾块高 43pp），
   再次印证 §15：**valid 上的漂亮指标完全不具外推性**，分块稳定性是必要门槛。
3. 净收益两项仍为 True（`net_positive`/`beats_rule_net`），说明「经济上偶尔占优」
   与「逐块稳定拦得对」是两件事，前者不足以证明后者——这正是新增门槛要分开看的原因。

## 17. 门槛下调：尾部连续 2 块（2026-12-23，用户确认）

§16 落地时门槛为「连续 3 块」，同日按用户要求下调为 **2 块**：
`BLOCK_REQUIRED_RUN=3 → 2`，gate 检查项同步更名
`model_block_consecutive_blocks_ge_3 → model_block_consecutive_blocks_ge_2`。
单块达标线不变（`n≥30`、`hit≥0.55`、`false≤0.45`），分块数仍为 6，缺字段仍 fail-closed。

### 重新评估结果（云端 dry-run，24h，selected=micro）

| 检查项 | 结论 |
|---|---|
| `model_block_n_ge_30` | ✅ |
| `model_block_hit_ge_0.55` | ❌（整体 test hit 0.4822） |
| `model_block_false_le_0.45` | ❌（0.5178） |
| `model_block_net_positive` | ✅ |
| `model_block_beats_rule_net` | ✅ |
| `model_block_consecutive_blocks_ge_2` | ❌ |

分块命中率：0.6000 / 0.5238 / 0.5936 / 0.3607 / 0.5183 / 0.3125，
尾部连续达标块数为 **0**（最后两块 0.5183 与 0.3125 均不达标）。

**结论：门槛降到 2 块不改变准入结果**，`opening_gate=fail`、`shadow_allowed=false`、
`live_allowed=false` 全部保持。原因是尾部两块本身就不达标，而非「连续块数要求过严」——
降门槛只在「最后 2 块达标但倒数第 3 块不达标」这种情形下才会改变判定，当前模型并未落到该情形。

同时说明：整体 `hit 0.4822` 与 `false 0.5178` 两条主门槛本来就未过，
即使把连续块要求完全去掉（`required_run=0`）也依旧不能开闸。
