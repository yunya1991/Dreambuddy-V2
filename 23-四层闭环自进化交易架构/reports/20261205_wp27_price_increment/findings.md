# WP2.7 价格趋势之上的八维增量只读实验

- 协议：outer WF 250/60/60，4 folds；拟合与最后 60 日校准段分离；K=4。
- 对照：K0 仅价格趋势；K1 价格+七维；K2 价格+C1/C7；K3 价格+七维跨 horizon 共享。
- PASS 需同时满足：候选20bp净Sharpe>0且>K0、SPA p<0.05、cov95∈[0.90,0.98]、IC>0、至少2折改善。

| 标的 | 候选 | n | IC(1d) | 命中 | cov95 | 净Sharpe20bp | ΔSharpe vs K0 | SPA p | DSR | 判定 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| BTC | K0_price | 240 | 0.0141 | 0.4667 | 0.9292 | -0.6422 | 0.0 | None | 0.0 | BASELINE |
| BTC | K1_price_all | 240 | -0.1775 | 0.4125 | 0.9 | -3.0319 | -2.3897 | 1.0 | 0.0 | NO_INCREMENT |
| BTC | K2_price_c1c7 | 240 | -0.0848 | 0.4208 | 0.9208 | -2.467 | -1.8248 | 1.0 | 0.0 | NO_INCREMENT |
| BTC | K3_price_pool | 240 | 0.0175 | 0.4875 | 0.9417 | -0.41 | 0.2322 | 1.0 | 0.0 | NO_INCREMENT |
| ETH | K0_price | 240 | 0.1022 | 0.5 | 0.9042 | 0.4336 | 0.0 | None | 0.0 | BASELINE |
| ETH | K1_price_all | 240 | -0.1506 | 0.4958 | 0.875 | -0.9228 | -1.3564 | 1.0 | 0.0 | NO_INCREMENT |
| ETH | K2_price_c1c7 | 240 | 0.0796 | 0.4917 | 0.9125 | 0.1863 | -0.2473 | 0.675 | 0.0 | NO_INCREMENT |
| ETH | K3_price_pool | 240 | -0.0022 | 0.4708 | 0.9667 | -0.5172 | -0.9508 | 1.0 | 0.0 | NO_INCREMENT |
| SOL | K0_price | 240 | -0.0085 | 0.45 | 0.8958 | -0.1389 | 0.0 | None | 0.0 | BASELINE |
| SOL | K1_price_all | 240 | -0.1589 | 0.45 | 0.875 | -1.2173 | -1.0784 | 1.0 | 0.0 | NO_INCREMENT |
| SOL | K2_price_c1c7 | 240 | 0.0302 | 0.4708 | 0.9 | -0.0617 | 0.0772 | 1.0 | 0.0 | NO_INCREMENT |
| SOL | K3_price_pool | 240 | 0.0163 | 0.4708 | 0.9417 | -0.3109 | -0.172 | 1.0 | 0.0 | NO_INCREMENT |

## 总体判定

- BTC: **NO_INCREMENT**
- ETH: **NO_INCREMENT**
- SOL: **NO_INCREMENT**
