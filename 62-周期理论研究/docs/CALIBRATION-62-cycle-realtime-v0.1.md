# CALIBRATION：弱带阈值（IAAFT）v0.1

> 生成：2026-12-21T13:51:15+08:00　脚本哈希：`1532f9ae42b52bbd…`
> 口径：`band_share = var(D_j) / Σ var(D_k)`；null = 同长度同方差高斯白噪声（1000 次），取 95% 分位为阈值；`band_share < 阈值` → `weak_band=true`。`amp_z` 仅作包络展示，不作弱带判据。

| 层 | 序列 | in_sample | n | ppy | j | 分析带 | overlap | 实际 amp_z | 阈值(p05) | 判断 |
|---|---|---|---|---|---|---|---|---|---|---|
| kitchin | BUSINV | 2000-01:2014-12 | 180 | 12 | 5 | 32–64 | 1.0 | 1.1447 | 0.0587 | 非弱带 |
| juglar | GPDI | 1947-01:2014-12 | 272 | 4 | 5 | 32–64 | 0.75 | 0.3772 | 0.0523 | 非弱带 |

## 判读纪律

- 阈值只由代理分布决定；**不得**在观察到 holdout 结果后回头调阈值（调 = 升 `params_version` + 重跑 + 用户签署）。
- `display_only` / `literature` 层不参与标定（`calibration.status=not_applicable`）。
- 实际 `amp_z` 低于阈值时如实记为弱带并让 `state ≤ provisional`，不得反向调阈值凑结论。
