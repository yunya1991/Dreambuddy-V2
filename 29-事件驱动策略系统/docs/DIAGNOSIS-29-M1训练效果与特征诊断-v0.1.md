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

## 8. 复现方式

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
```
