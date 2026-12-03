# RESULT-20261204 — C6 halving_cos 组合层 overlay 回测

## 0. 一句话结论（go / no-go）

**NO-GO（在当前可用 OOS 窗口不可验证）。** 本地 1h 数据仅覆盖 **252 天**（phase 0.48–0.66），
全部 60 个 OOS origins 的 `cos ∈ [-0.796, -0.713]`（**全为负、跨度仅 0.083**）。halving_cos
在这段窗口里近似常数，周期相位**没有符号变化**，因此：
- 仓位缩放只等价于"整体降杠杆"：Sharpe 变化 +0.0004~+0.0013（远小于噪声 ~±0.13），
  MDD 改善 0.12~0.36pp，但累计收益下降 0.59~1.77pp —— 是**去风险**而非 alpha。
- 过滤门 `cos < τ` 在 τ∈{-0.5, 0, 0.5} 上**完全退化**：所有 origin 的 cos 都小于每个 τ，
  于是"清仓"把全部仓位清零（Sharpe=0），"降仓"把全部仓位×0.5（Sharpe 不变），无法区分方向。

要真正检验 overlay，需**跨至少一个完整减半周期（≥4 年）**的 OOS 数据；当前快照太短。

---

## 1. 复现方式

```bash
cd 23-四层闭环自进化交易架构
PYTHONPATH=".:.." python3 -m dreambuddy_evolution.scripts.overlay_backtest_c6 \
    --max-origins 60 --horizon 20 --step 12 --n-paths 200 \
    --out /tmp/overlay_backtest_c6/report.json
```

- 模型：生产 ckpt `dreambuddy_evolution/data/neural_sde_v1.pt`（**只读，未改、未 promote**）。
- 评测口径：复用 `oos_router_ab` 的 `_prepare_context` / `_configure_routing` /
  `_set_forecast_seed` / `_arm_metrics`，仅新增"返回逐 origin 记录"的采集循环（`_collect_records`）。
- 特征：`core/cycle_price_features.halving_phase(timestamps)["cos"]`，取 origin 时点值（PIT）。
- 数据：`data/btc_closes_1h.json` 6072 根；test_frac=0.3，step=12，H20，seed=20261203。

### baseline 接线校验
| 指标 | 本次复现 | 参考（FIXLIST 20261202 benchmark-soft） | 判定 |
|---|---|---|---|
| turnover | **0.305085** | 0.3051 | 完全一致 |
| MAE | 218.53 | 224.57 | 差 ~2.7%（数据快照漂移） |
| Sharpe | 1.998 | 2.040 | 差 ~2%（同上） |

turnover 精确吻合、MAE/Sharpe 仅因数据快照（btc_closes 11-22 / DB max-ts）漂移，
且 overlay 前后**共用同一批记录、仅差 cos 调制**，接线正确。

---

## 2. baseline 指标（soft 等权，60 origins × H20）

| n | MAE(mean) | MAE(median) | Sharpe/step | 累计收益 | MDD | 换手 | 命中率 |
|---|---|---|---|---|---|---|---|
| 60 | 218.5316 | 187.6229 | 1.9981 | +7.672% | -1.566% | 0.3051 | 0.500 |

---

## 3. overlay 结果表（相对 baseline）

| 方案 | Sharpe | ΔSharpe | MDD | ΔMDD | 换手 | Δ换手 | 累计收益 | Δ累计 |
|---|---|---|---|---|---|---|---|---|
| **baseline** | 1.9981 | — | -1.566% | — | 0.3051 | — | 7.672% | — |
| scale w=0.1 | 1.9985 | +0.0004 | -1.447% | +0.120pp | 0.2828 | -0.0223 | 7.079% | -0.593pp |
| scale w=0.2 | 1.9989 | +0.0008 | -1.327% | +0.239pp | 0.2605 | -0.0446 | 6.488% | -1.184pp |
| scale w=0.3 | 1.9994 | +0.0013 | -1.207% | +0.359pp | 0.2382 | -0.0669 | 5.900% | -1.773pp |
| gate_flat τ=-0.5 | 0.0000 | -1.998 | 0.000% | +1.566pp | 0.0000 | -0.3051 | 0.000% | -7.672pp |
| gate_flat τ=0.0 | 0.0000 | -1.998 | 0.000% | +1.566pp | 0.0000 | -0.3051 | 0.000% | -7.672pp |
| gate_flat τ=0.5 | 0.0000 | -1.998 | 0.000% | +1.566pp | 0.0000 | -0.3051 | 0.000% | -7.672pp |
| gate_halve τ=-0.5 | 1.9981 | +0.0000 | -0.784% | +0.782pp | 0.1525 | -0.1525 | 3.784% | -3.888pp |
| gate_halve τ=0.0 | 1.9981 | +0.0000 | -0.784% | +0.782pp | 0.1525 | -0.1525 | 3.784% | -3.888pp |
| gate_halve τ=0.5 | 1.9981 | +0.0000 | -0.784% | +0.782pp | 0.1525 | -0.1525 | 3.784% | -3.888pp |

注：ΔMDD 为正 = 回撤更浅（更好）；Δ换手为负 = 换手下降。

### 解读
- **仓位缩放**：所有 origin 的 `cos≈-0.75`，`f = clip(1+w·cos,0,1.5) ≈ 1-0.75w < 1`，即**统一降杠杆**
  （mean_factor：w=0.1→0.924，w=0.2→0.849，w=0.3→0.773）。因为乘子近似常数，Sharpe 近乎不变
  （恒乘常数时 Sharpe 数学上严格不变；这里仅因 cos 微变 ±0.04 而漂移 0.0004~0.0013）。
  累计收益按比例缩水、MDD 与换手同比例缩小 —— **纯去风险，无择时 alpha**。
- **过滤门**：cos 全为负，τ∈{-0.5,0,0.5} 三个阈值**无一能切分样本**（所有 origin 均 `cos<τ`），
  因此三档结果完全相同、退化。gate_flat 全清仓、gate_halve 全减半，均无区分度。

---

## 4. 方向说明（数据实际方向）

- 全部 60 个 origin 均 `cos<0`（`n_low=60, n_high=0`），无法比较 cos 正负两区间。
- `realized_mean`（实现区间收益）：cos<0 区间 = **-0.000252**（略负）。
- `strat_mean`（基线策略逐 step 收益）：cos<0 区间 = **+0.001244**。
- `corr(cos, realized) = +0.083`，`corr(cos, strat) = +0.007` —— 相关极弱。
- **"低位(cos<0)是否更该持有"在本窗口无法判定**：样本全落在同一相位带，缺少反向对照。

---

## 5. 为何退化（根因，非接线错误）

- 数据时间跨度：`2026-03-25 → 2026-12-03`，共 **252 天**，phase 仅 **0.4824 → 0.6555**。
- 全数据集 `cos ∈ [-1.000, -0.559]`；150 个 origins 全为负（最负 -0.796，最不负 -0.563）。
- 减半周期约 1461 天；252 天只走完约 17% 相位 → cos 在时间上近似常数。
- 之前"h5/h20 对前向收益 IC 经 FDR 显著"的结论建立在 **2017+ 多年日线**上，跨越多个相位；
  本地这段 1h OOS 不具备该变化，故组合层无法体现周期择时价值。

---

## 6. 建议（后续，不在本任务范围）

1. **数据前提**：接入 ≥4 年（跨一个完整减半周期）的 OOS 序列后重跑本脚本；届时 cos 才有符号变化，
   τ 过滤门与 w 缩放才有区分度。
2. 在长数据上再区分：低位（cos<0）加仓 vs 高位（cos→+1）减仓的组合层 boost/cut 曲线。
3. 当前**不建议**在生产组合层启用 halving_cos overlay：无正 alpha 证据，仅等价降杠杆。

---

## 7. 复现产物

- 脚本：`dreambuddy_evolution/scripts/overlay_backtest_c6.py`（`ruff check` 通过）
- 机读结果：`/tmp/overlay_backtest_c6/report.json`
- 未修改模型 ckpt、未 promote、未重启服务、未写生产库、未 commit。

---

## 8. 云端长历史复验（2026-12-04）

**结论仍为 NO-GO。** 云端使用 40,246 根连续 1h 收盘价（2022-05-01 19:00 →
2026-12-03 16:00 UTC），显式设置 `EVO_BTC_CLOSES_PATH` 与
`EVO_BTC_CLOSES_END_TS`，避免未来指标时间戳平移价格轴。生产 ckpt 全程只读。

复现命令：

```bash
EVO_BTC_CLOSES_PATH=.../btc_closes_1h_long.json \
EVO_BTC_CLOSES_END_TS=2026-12-03T16:00:00+00:00 \
PYTHONPATH=. python3 -m dreambuddy_evolution.scripts.overlay_backtest_c6 \
  --step 168 --max-origins 72 --routing soft \
  --out /tmp/overlay_backtest_c6_long_weekly/report.json
```

- 首次 `step=12/max-origins=60` 仅覆盖 OOS 起点后的 30 天，60/60 原点 `cos<0`，
  不足以代表完整 OOS，因此改为每 168 小时抽样一次。
- 周抽样 72 个原点覆盖完整 OOS 时段，但 `cos∈[-0.9999,-0.3750]`，仍 **72/72 全为负**；
  总长 4.6 年的数据不等于 4.6 年 OOS，当前训练/OOS 切分仍未形成完整相位对照。
- baseline：Sharpe **0.8116**、MDD **-5.840%**、换手 **0.1408**、累计收益 **+8.274%**。
- scale w=0.1/0.2/0.3：Sharpe 分别降至 **0.7792/0.7404/0.6934**，累计收益分别减少
  **0.964/1.928/2.890pp**；MDD 改善 0.349/0.699/1.049pp、换手下降，仍属去风险而非 alpha。
- 过滤门未产生正增益：`gate_flat_tau0.0/0.5` 全清仓，`gate_halve_tau0.0/0.5`
  Sharpe 不变但累计收益减少 4.077pp；`tau=-0.5` 的两种门均显著变差。

因此不启用生产组合层 overlay，也不以调阈值方式绕过结论。机读结果保留在云端
`/tmp/overlay_backtest_c6_long_weekly/report.json`。
