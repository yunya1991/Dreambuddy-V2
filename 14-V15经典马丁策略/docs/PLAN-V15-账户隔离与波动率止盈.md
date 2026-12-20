# PLAN：V15 账户隔离 + 波动率止盈（含时间衰减）

> 状态：待评审
> 日期：2026-12-20
> 依据：2026-12-20 实盘亏损离场调查（本文件 §1 证据链）
>
> **硬约束（2026-12-20 用户确认）：禁止本地实盘下单，只允许云端下单。**
> 本地仅允许回测、影子、调试（`dry_run=true`），不得使用实盘 API Key；
> 实盘凭据与进程只在云端，本地 launchd V15 任务保持禁用。
> 认知库：`VM-1797769153388-e2411e29`
>
> **执行记录（2026-12-20 20:35）**：已 kill 本地 `poll_light`(pid 3718) 与 `orchestrator`(pid 3689) 两个实盘循环，
> `pgrep "run.py poll_light|orchestrator"` 为空；本地 `config/.env.local` 已注释 3 个 OKX 实盘 key 并加 `V15_EXECUTION=paper`；
> 现有 5 仓保留，依赖交易所已挂止盈单（无本地管理）。
> 待办：确认云端 V15 是否在跑（SSH 核实被用户中止，未完成）。
>
> **执行记录（2026-12-20 20:42）**：11 域本地实盘进程 pid 3427（`polling_trader`，同 OKX 账户、币池重叠）
> SIGTERM 无效后已 `kill -9` 停止；本地已无 11/14 域实盘下单进程。
> 云端核实受阻：`43.160.201.117` 强制腾讯云微信扫码二次登录，`~/.ssh/dreambuddy_remote` 公钥被拒
> （`Permission denied (publickey,keyboard-interactive)`）→ 云端 V15 运行状态**未确认**。
> 关联设计图：[arch](./DESIGN-V15-账户隔离-arch.md) / [data](./DESIGN-V15-账户隔离-data.md) / [frontend](./DESIGN-V15-账户隔离-frontend.html)

---

## 1. 背景与证据（调查结论摘要）

### 1.1 实盘运行确认
- pid 3718：`while true; do python3 run.py poll_light; sleep 300; done`，cwd = 本目录
- 日志：`OKX实盘客户端已连接 | simulated=False dry_run=False`，当前 5 仓（ETH/SOL/LINK/BTC/ZEC）
- `launchctl list` 无 `com.dreambuddy.v15_*` → plist 未加载，靠手工循环，重启不自动恢复

### 1.2 亏损离场构成（trade_history 298 笔）
| 离场类型 | 笔数 | 胜率 | 均值 | 判读 |
|---|---|---|---|---|
| external_close | 168 | 20.8% | -0.56% | 133 笔亏损 = 全部亏损的 82%，97 笔仅 -1%~0%，中位持仓 3.1h |
| tp | 56 | 100% | +5.15% | 策略正常止盈 |
| timeout_* | 35 | 100% | +1.9% | 策略正常离场 |
| sl_日MA200 -10% | 28 | — | — | 测试夹具（`pnl_usdt=-60000`、`hold=0`、SHORT），非真实成交 |

剔除夹具后真实 270 笔：胜率 50.4%、均值 +1.07%、中位 +0.01%。

### 1.3 根因 1：账户与标的被多套系统共用（第一优先级）
- 交易所成交证据：亏损平仓单 `tag=CLI`、`ordType=market`、`reduceOnly=true`，来自 `okx-trade-cli`
- `~/.okx/config.toml` 中 profile `screen_trade` 的 `api_key` 前缀 `5af406…` 与
  [config/.env.local](../config/.env.local) 的 `OKX_API_KEY` **完全相同** → 同账户、同 key
- 同账户并存的使用方：
  - 11 域 `scripts/memory_l4/polling_trader.py`（pid 3427），币池含 BTC/ETH/SOL/UNI/HYPE，`tag=yijingsim` 与 V15 默认 tag 完全相同，无法区分
  - `experiments/ab-trading/screen_executor.py`（pid 89514，`okx --profile screen_trade`）
  - 12 域 `data/market_data.py:49`（同一 profile）
  - 6 域 `scripts/okx_cli.py`（`okx swap close` 封装）
- 后果：V15 的小仓被 reduceOnly 整仓扫平；V15 用 state 最后快照价估算盈亏
  （[core/v15_trader.py:4056](../core/v15_trader.py#L4056)），记成 external_close，统计不可信
- 伴随症状：11 域日志每日 45 次 `OKX 持仓查询失败（可能限流）`（同 key 抢配额）

### 1.4 根因 2：深度马丁仓无硬止损
- 非 BTC 加密资产 MA200 止损已移除，改为 BTC 风向标 regime 止损
  （[core/v15_trader.py:2204](../core/v15_trader.py#L2204)、[L3260](../core/v15_trader.py#L3260)）
- SL 价无效时**只挂止盈**（[L3094](../core/v15_trader.py#L3094)），交易所侧无保护
- 超时亏损明确"继续持有等反弹"，FIX-B 硬闸亏损默认不强平（[L3686](../core/v15_trader.py#L3686)）
- 13 域 ExitEngine 的 4% 止损屏障只做影子（[L861](../core/v15_trader.py#L861) "只观察，不驱动平仓"）
- 实盘证据（[logs/v15](../logs/v15)）：
  - `[UNI] 持仓超时 372h (阈值=30h) 盈亏=-18.84%` → `维持持仓(依赖SL触发)` → `继续持有等反弹`
  - `[UNI] 持仓超时 491.9h 盈亏=-17.04%` 同上
  - `[离场-影子][UNI] 止损屏障触发: 价格 4.007 <= 止损价 4.64`（判了但不执行）

### 1.5 止盈现状
- `BASE_TP_PCT=0.04`（[config/.env.common:31](../config/.env.common#L31)）× 波动率 × 子形态
- 实盘实际 TP：ETH 6.49%、SOL 5.31%；TP 命中 56 笔全赢、均值 +5.15% → "常规 8%" 不成立
- ATR 移动止盈参数存在（`trailing_*`），历史仅 2 笔触发

---

## 2. 目标与非目标

### 目标
1. **P0** 让 V15 的仓位只被 V15 自己管理：账户级隔离 + 订单 tag 唯一化 + 进程托管
2. **P1** 止盈按波动率动态设定，并叠加时间衰减（8% → 4% 地板）
3. **P1** 统计口径修正：外部平仓按交易所 fills 记账，剔除测试夹具

### 非目标（本次不做）
- **不做止损接线**（用户决策 2026-12-20）：马丁策略后续通过「按周期资产配比」解决逆势问题，
  且加仓档距较远（ADDON_PCT=8% 起、档位 5%/10%/20%/35%），不需要在交易所挂强制 OCO 止损
- 不改马丁加仓金字塔结构（ADDON1~4、MAX_ADDONS）
- 不改入场信号（fib/波浪/时机评分）
- 不改 11/12/实验/6 域的策略逻辑（只要求它们换 key/不做 V15 标的的平仓）
- 不新开 UI Tab、不新增 API 路由

---

## 3. 方案 A：云端唯一下单 + 账户与标的隔离（P0）

### A0 部署边界：本地停实盘，云端唯一下单（硬约束）
- 立即停止本地实盘循环（pid 3718 `while true → poll_light`），本地只保留回测/影子
- 本地 `config/.env.local` 改为 `OKX_SIMULATED=true` / `OKX_DRY_RUN=true`（或移除实盘 key）
- 云端 `/home/luke/dreambuddy/14-V15经典马丁策略` 配置实盘 key + `V15_EXECUTION` 显式设实盘
- 云端进程由 systemd（service/timer）托管，替代本地 launchd
- 本地 `com.dreambuddy.v15_light_poll.plist` / `v15_orchestrator.plist` 全部卸载禁用

### A1 账户层（云端，OKX 侧）
1. 在 OKX 主账户下新建**子账户**（acctLv 已支持子账户），V15 专用
2. 子账户创建独立 API Key（读+交易权限，禁止提币），绑定 IP 白名单（如可）
3. 资金：从主账户划转 V15 预算到子账户（建议最小可用额度起步）
4. 切换窗口：**空仓切换**（先让 V15 平掉现有 5 仓，避免跨账户迁移）

> 若用户暂不接受子账户，退化方案：新开独立 API Key + `V15_ORDER_TAG` 唯一化，
> 但**持仓仍在同一账户**，仍会被其他系统 reduceOnly 扫单 → 只能算临时缓解，不作为验收口径。

### A2 代码层：订单 tag 唯一化（本仓库改动）
- `lib/okx_client.py`
  - `place_order(tag="yijingsim")` 默认值改为 `os.environ.get("V15_ORDER_TAG", "v15martin")`
  - OCO 硬编码 `tag="yijingsltp"` 同步改为 `f"{V15_ORDER_TAG}tp"`
  - 加仓网格保持 `v15addongrid`
- `core/v15_trader.py`
  - 现有 `tag=f"V15|{source_coin}"` 分支统一走同一常量，避免多套 tag
- 新增配置：`config/.env.v15` → `V15_ORDER_TAG=v15martin`（入场值，非凭据）

### A3 凭据层
- `config/.env.local` 换成子账户 key（该文件已在 .gitignore，禁止提交）
- 同步更新 `~/.okx/config.toml` 中 `screen_trade` profile 的归属说明：
  改为 12 域/实验专用子账户，**不再与 V15 共用**
- 校验：`okx --profile <v15专用> account balance` 只看到 V15 子账户余额

### A4 进程托管（云端）
- 云端以 systemd service + timer 托管 `run.py poll_light`（300s）与 `run.py orchestrator`（900s）
- 本地不加载任何 V15 launchd 任务（plist 移入 `_archived_disabled`）
- `com.dreambuddy.v15_trader.plist.disabled` 保持禁用（旧 poll_once 入口）

### A5 其它系统边界（不改其策略，只改账户/标的）
| 系统 | 现状 | 要求 |
|---|---|---|
| 11 域 polling_trader | 同账户，币池含 BTC/ETH/SOL/UNI/HYPE | 换回自己子账户 key；或币池剔除 V15 币种 |
| 12 域 market_data / 三屏 | `okx --profile screen_trade` | 改用 12 域专属 profile |
| experiments/ab-trading | 同 profile，实盘标的 BTC/ETH/SOL/HYPE/ZEC | 改用实验专用子账户或 `--demo` |
| 6 域 dream-tactical-executor | `okx swap close` | profile 不得指向 V15 子账户 |

---

## 4. 方案 B：止盈波动率化 + 时间衰减（P1）

### B1 止损：不接线（用户决策，2026-12-20）
- 维持现状：BTC 风向标 regime 止损 + 分层超时机制 + FIX-B 硬闸（亏损默认不强平）
- 理由：马丁策略靠加仓档距（第 1 档 -8% 起，逐档 5%/10%/20%/35%）与后续「周期资产配比」解决逆势问题；
  交易所强制 OCO 止损会与加仓逻辑冲突，且高波动下易被扫损
- 影响：深度亏损仓仍可能长持（历史 UNI 372h/-18.8% 已发生），该风险由周期资产配比方案后续承接，
  本次只保证记录真实（统计口径修正）与账户干净（P0 隔离）

### B2 止盈（P1）
```
TP_pct = clamp(TP_K × atr_pct, 4%, 8%) × subregime_tp_mult
```
- `atr_pct = ATR(4H) / price`
- 保留现有子形态系数（0.85 / 1.00 / 1.10）
- 与 `custom_tp_pct` 的关系：回测用 `custom_tp_pct` 覆盖，实盘走动态

### B3 时间衰减（P1）
- 0–24h：保持初值 `TP_pct`
- 24–72h：线性衰减至 4%
- >72h：固定 4%（地板），与超时离场机制叠加（不替代）
- 衰减只下调、不上调；已挂 TP 单按新价重挂（变化 > 0.5% 才重挂，沿用现有阈值）

### B4 代码落点
| 文件 | 改动 |
|---|---|
| `lib/okx_client.py` | 仅 tag 可配置（`V15_ORDER_TAG`），不动 OCO/SL 行为 |
| `core/v15_trader.py` | 动态 TP（ATR 制）+ 时间衰减；不改止损判定路径 |
| `core/v15_backtest.py` | 新增 `tp_k`、`tp_decay_enabled`；不改 SL 逻辑 |

---

## 5. 三组回测对照（落地前置门禁）

| 组 | TP | 衰减 |
|---|---|---|
| A 基线 | 4% × 波动率 × 子形态（现状） | 无 |
| B 波动率 TP | clamp(TP_K×ATR%, 4%, 8%) × 子形态 | 无 |
| C B + 时间衰减 | 8% → 4%（24–72h 线性） | 有 |

- 数据：7 币（BTC/ETH/SOL/UNI/LINK/ZEC/HYPE）4H × 1500 根（≈250 天），同一份缓存
- 参数：`--multi`，`golden_window_hours=11.1`、`max_base_holding_hours=29.9`、`max_post_addon_hours=37.7`
- 输出：`data/backtest_tp_{A,B,C}.json` + 对比表
- 指标：年化、最大回撤、胜率、盈亏比、单笔最大亏损、加仓深度分布、权益曲线
- 准入线（全部满足才落地 B 或 C）：
  1. 最大回撤不劣于基线 × 1.10
  2. 年化收益 ≥ 基线 × 0.95
  3. TP 命中率与平均持仓时长不出现"抢跑式"恶化（平均 TP 幅度不低于 4% 地板）
  4. 加仓 3 档以上的样本，收益不劣于基线

---

## 6. 验收标准（落地后）

1. 交易所订单历史里 V15 订单 tag 100% 为 `v15martin*`，`external_close` 72h 计数 = 0
2. 子账户余额/持仓与主账户完全隔离（主账户查询不到 V15 仓位）
3. **本地无实盘进程**（`pgrep -af "run.py poll_light"` 为空），云端 systemd 自动拉起并持续下单
4. 回测三组报告落盘 + 准入线判定结论
5. TP 衰减生效证据：同一持仓在 24h/48h/72h 的 `take_profit_pct` 单调下降且不低于 4%
6. 影子观察 24h：新 TP 触发记录与回测同向

---

## 7. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 换 key 期间持仓无人管理 | 空仓切换；切换前停止循环，切换后先 `account positions` 核对 |
| 子账户资金不足导致开仓失败 | A3 中保留 `V15_MIN_MARGIN_FLOOR`，失败只跳过不报错 |
| 深度亏损仓无止损（已知接受） | 本次不做止损；由后续「周期资产配比」承接，其间靠仓位预算上限 + 15 域监控告警兜底 |
| 时间衰减过早落袋削弱收益 | C 组必须通过年化 ≥ 基线 95% 才启用 |
| 其它系统继续触碰 V15 标的 | A5 表格逐项改造 + 72h external_close = 0 验收 |

回滚：`git revert <commit>` → 恢复 `.env.local` 旧 key → `launchctl kickstart -k` 两个 label。

---

## 8. 任务分解

| # | 任务 | 依赖 | 产出 |
|---|---|---|---|
| T0 | 停本地实盘循环（pid 3718），本地改 dry_run；核对云端是否已在跑 | — | 进程/配置证据 |
| T1 | 云端建 OKX 子账户 + API Key，划转资金 | T0 | 云端凭据（不入库） |
| T2 | 云端 tag 唯一化 + 凭据切换（A2/A3） | T1 | 云端代码 diff + 配置 |
| T3 | 云端 systemd 托管（A4），本地 plist 卸载 | T2 | `systemctl status` 证据 |
| T4 | 其它系统改 profile/币池（A5） | T1 | 各域配置 diff |
| T5 | 回测新增 TP_K/时间衰减参数（B4） | — | v15_backtest 改动 + 单测 |
| T6 | 三组回测跑批与准入判定（§5） | T5 | 对比报告 + JSON |
| T7 | 云端接线动态 TP + 时间衰减（B2/B3） | T2、T6 | 代码 + 实盘日志 |
| T8 | 统计口径修正（fills 记账、剔除夹具） | T7 | trade_history 回填脚本（幂等） |

> T5/T6 可与 T1~T4 并行；T7 必须在 T6 通过准入线后执行。

---

## 9. 待确认事项

1. 子账户方案是否可接受（还是先用独立 key 过渡）？
2. 云端当前是否已在跑 V15？由谁部署/重启？本地 5 仓在停本地循环后由云端接管，还是先平仓？
3. TP_K 初值：建议 `TP_K=2.0`（`TP=clamp(2×ATR%, 4%, 8%)`），是否按你经验调整？
4. 时间衰减窗口是否按 24h/72h 定（还是与 `max_base_holding_hours=29.9` 对齐）？
