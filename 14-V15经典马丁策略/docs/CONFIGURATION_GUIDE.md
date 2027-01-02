# 配置管理规范

> **版本**: v6.0 | **更新日期**: 2026-08-06
> **适用范围**: V15 经典马丁策略及相关子系统
> **状态**: 生效中
> **v15-final 最终形态**: Phase B+（A+基线 + 子形态微调），Phase C（易经）默认关闭

---

## 1. 配置文件优先级

### 1.1 优先级顺序（从高到低）

| 优先级 | 来源 | 说明 | 覆盖范围 |
|--------|------|------|----------|
| 1 | **环境变量** | 运行时通过 `export` 或命令行传入 | 全局覆盖所有配置文件 |
| 2 | **策略专属配置** | `.env.v15` / `.env.v15ct` 等 | 策略级覆盖公共配置 |
| 3 | **公共配置** | `.env.common` | 多策略共享的基础配置 |
| 4 | **代码默认值** | `get_config_*(key, default=xxx)` | 硬编码兜底值 |

### 1.2 加载流程

```
启动时
  ↓
加载 .env.common（基础配置）
  ↓
加载 .env.v15（策略配置，覆盖 common 中同名项）
  ↓
检查系统环境变量（已存在的不覆盖）
  ↓
写入 os.environ
  ↓
业务代码通过 get_config_*() 读取
```

### 1.3 关键规则

- **策略配置优先**: `.env.v15` 中的同名配置会覆盖 `.env.common`
- **环境变量最高**: 系统已存在的环境变量不会被配置文件覆盖
- **include 机制**: 配置文件支持 `include <file>` 语法，按 include 顺序合并
- **类型解析**: 自动解析 bool/int/float/none，其余保持字符串

---

## 2. V15 配置文件说明

### 2.1 文件清单

| 文件 | 位置 | 作用 |
|------|------|------|
| `.env.common` | `14-V15经典马丁策略/config/` | 公共配置（账户、资金、基础参数） |
| `.env.v15` | `14-V15经典马丁策略/config/` | V15 策略专属配置 |

### 2.2 配置分类

#### 账户与环境类

| 配置项 | 默认值 | 说明 | 位置 |
|--------|--------|------|------|
| `OKX_API_KEY` | - | OKX API Key | common |
| `OKX_SECRET_KEY` | - | OKX Secret Key | common |
| `OKX_PASSPHRASE` | - | OKX 交易密码 | common |
| `OKX_BASE_URL` | `https://www.okx.com` | OKX API 地址 | common |
| `OKX_SIMULATED` | `false` | 是否模拟盘 | common |
| `OKX_DRY_RUN` | `false` | 是否空跑模式 | common |

#### 资金管理类

| 配置项 | 默认值 | 说明 | 位置 |
|--------|--------|------|------|
| `TOTAL_BUDGET` | `260` | 总预算（USD） | common |
| `LEVERAGE` | `5.0` | 杠杆倍数 | common / v15 双定义 |
| `MIN_MARGIN_USD` | `5` | 最小保证金 | common / v15 双定义 |
| `BASE_POSITION_PCT` | `0.05` | 底仓比例 | common |
| `MAX_POSITION_PCT` | `0.25` | 最大仓位比例 | common |

> **注意**: `LEVERAGE` 在 `.env.common` 和 `.env.v15` 中都有定义，v15 的值（5.0）优先生效。两处值已对齐，均为 5.0。

#### 规模上限类（T9，默认关闭=不钳制）

| 配置项 | 默认值 | 说明 | 位置 |
|--------|--------|------|------|
| `V15_POOL_SIZE_USDT` | `200` | 动态预算池**下限保障（floor）**：`gross=max(POOL, avail)×UTIL`。**不是上限**——余额 4065 时预算仍是千级 | v15 |
| `V15_MAX_POSITION_USD` | `0` | **单笔名义上限**（USDT，`0`=不钳制）。名义=保证金×杠杆；设 40 时底仓保证金 ≤ 40/5=8。触发记 `capped_by_max_position` | v15 / env |
| `V15_MAX_TOTAL_NOTIONAL_USD` | `0` | **V15 全部持仓名义合计上限**（USDT，`0`=不钳制）。已用名义按 `v15_used_deducted×LEVERAGE` 近似；占满则本轮 skip 并记 `capped_by_total_notional` | v15 / env |

> 两个 `V15_MAX_*` 未设时行为与历史逐字段等价。加仓网格档间节流由 `V15_ADDON_GRID_INTERVAL_MS`（默认 350ms）控制，仅对 OKX `50011`/429 退避重试 2 次。
> 钳制后低于交易所最小下单量时**跳过**（日志 `below_min_notional`），不会放大到最小量。

#### 马丁策略参数类

| 配置项 | 默认值 | 说明 | 位置 |
|--------|--------|------|------|
| `MAX_ADDONS_PER_POSITION` | `3` | 最大加仓次数 | common |
| `ADDON_PCT` | `0.08` | 加仓间距 | common |
| `BASE_TP_PCT` | `0.04` | 基础止盈比例 | common |
| `MAX_CONCURRENT_POSITIONS` | `5` | V15 state 口径的全局并发持仓硬上限；trader 与 capital manager 默认值已统一为 5，云端以 `/home/luke/.v15-trader.env` 显式值为准 | v15 / env |
| `V15_COINS` | - | 监控币种列表 | v15 |
| `V15_COIN_ALLOWLIST` | - | 显式代币白名单（逗号分隔）。非空时**取代**季度池/env/公共池成为唯一候选集合，仍继续过 OKX 支持性与马丁风控（白名单只是交易上限） | v15 |
| `V15_MARGIN_TARGET_PCT` | `0.80` | 账户保证金总目标；`>0` 时进入 `margin_envelope_v2`，单币预算表示「首单 + 全部启用加仓层」的真实保证金 envelope；标准额=`权益×PCT/MAX_CONCURRENT_POSITIONS`，并受 `V15_COIN_BUDGET_MIN/MAX_RATIO` 与 `V15_COIN_MARGIN_CAP_PCT` 约束；测试旧公式时可显式设 `0` | v15 / env |
| `V15_ENVELOPE_CENTER_MULT` | `1.60` | v2 信号乘数中枢校准：原始 `combined_mult` 先除以该值，再乘周期/估值 `budget_multiplier`；`1.0`=不校准。`2.0 / 1.25 = 1.60` 可使乘数上限对应 20% 单币上限 | v15 / env |
| `V15_COIN_MARGIN_CAP_PCT` | `0.20` | 单币「首单 + 全部加仓层」保证金 envelope 占总权益硬上限；标准档为 `V15_MARGIN_TARGET_PCT / MAX_CONCURRENT_POSITIONS`（当前线上 80%/5=16%） | v15 / env |
| `V15_BASE_ENVELOPE_RATIO` | `0.22` | v2 envelope 内首单保证金占比；剩余 `1-该值` 按 `ADDON1..N` 的 `5:10:20(:35)` 比例分配给启用的加仓层 | v15 / env |
| `V15_GRID_NOTIONAL_FACTOR` | `2.4` | 已废弃：仅保留配置解析兼容旧 env；v2 直接分配分层保证金，不再用该经验系数反推名义池 | v15 |
| `V15_SIGNAL_PRIORITY_ENABLED` | `false` | 信号强度优先排序：开仓前预扫描未持仓币，按「优先币组 → 是否有合格信号 → conf 降序 → 白名单原序」决定遍历顺序，持仓币排最后仅管理 | v15 |
| `V15_PRIORITY_COINS` | `ZEC,ANTHROPIC` | 信号优先模式下的第一优先币组（逗号分隔），组内仍按 conf 降序；**显式置空 `V15_PRIORITY_COINS=` 表示不设优先组，全部标的纯按技评/conf 排序** | v15 |
| `V15_TECH_RATING_ENABLED` | `false` | 技术指标评级（复用 `yijing_bridge` 8 维评分：technical 0.35/trend 0.25/flow 0.2/supply_demand 0.2 → 0-100 分）作为排序第二键（评级降序优先于 conf）；K线复用 `v15_signal.fetch_candles` 缓存，失败降级为按 conf | v15 |
| `V15_YIJING_ENABLED` | `false` | Phase C 易经推理开关（默认关闭，v15-final最终形态不启用） | v15 |

#### 类别槽位组、预算线与周期参数 Provider

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `V15_SLOT_GROUP_MAP` | `crypto:crypto,us_stock:tradfi,commodity:tradfi` | 一级资产类 → 槽位组；`us_stock` 与 `commodity` 共享 `tradfi` 组 |
| `V15_SLOT_GROUP_QUOTAS` | `crypto:3,tradfi:2` | 组软配额，合计应等于全局槽位 5；非法和会确定性归一并写 `config_warnings` |
| `V15_SLOT_GROUP_HARD_CAPS` | `crypto:4,tradfi:3` | 组硬顶；不得小于软配额、不得超过全局 5。周期 Provider 不能修改硬顶 |
| `V15_SLOT_OVERFLOW_MAX` | `1` | 全账户最多借用闲置软配额的溢出槽数 |
| `V15_CLASS_BUDGET_WEIGHTS` | `crypto:3,us_stock:2,commodity:1` | 类别预算线的槽等价权重；和为 6，**不是可加总的账户保证金上限** |
| `V15_BUDGET_LEADERS` | `crypto:BTC,us_stock:SPY,commodity:XAU\|XCU` | 类别龙头；多龙头用 `\|` 分隔并取最保守档。env 按类覆盖内置默认，不会整串替换掉商品龙头 |
| `V15_BUDGET_TIER_MODE` | `leader` | `leader` / `static` / `risk`；资金层与风险上下文默认已统一 |
| `V15_BUDGET_TIER_DEFAULT` | `defensive` | 龙头全失败或静态模式的保守兜底档 |
| `V15_CLASS_QUOTA_ENFORCE` | `true` | `false` 时组槽位码降级为 warning 且放行候选；全局 5 槽硬门不受影响 |
| `V15_CLASS_POLICY_SNAPSHOT_MAX_AGE_SEC` | `7200` | API 判定 `class_policy_snapshot` 过期的 TTL；默认匹配 3600s 主轮询并容忍一轮延迟。不同于 entry block 的 1800s 展示窗口 |
| `V15_CLASS_BUDGET_ENABLED` | `true` | 类别预算线强制开关；与组槽位开关独立 |
| `V15_CLASS_SLOT_QUOTAS` | 空 | 旧版类别配额；仅当未配置 `V15_SLOT_GROUP_QUOTAS` 时派生：`tradfi=max(us_stock, commodity 实际显式配额)`。缺 `commodity` 时不会拿预算权重 1 参与 max。若未显式配置 `V15_CLASS_BUDGET_WEIGHTS`，`crypto/us_stock` 预算权重也继承旧值，`commodity` 固定从 1 起步 |
| `V15_CLASS_PARAM_PROVIDER` | `none` | 周期参数提供方：`none`（零文件 IO）/ `file`（读取 `v15_class_parameters.v1` JSON） |
| `V15_CLASS_PARAM_MODE` | `shadow` | `off` 不读取；`shadow` 只校验和审计差异；`enforce` 且对应参数段有效才覆盖软配额/权重乘数 |
| `V15_CLASS_PARAM_PROPOSAL_PATH` | 空 | file Provider 的提案路径；缺失时状态为 `source_missing` 并回退静态配置 |
| `V15_CLASS_PARAM_MAX_AGE_DAYS` | `100` | 提案 TTL 兜底；提案自带 `ttl_seconds` 时优先 |
| `V15_CLASS_PARAM_ALLOW_K_CLASS_OVERLAP` | `false` | 当 `V15_SELECT_MODE=on` 且 `V15_CYCLE_ALLOC_ENABLED=true` 时，Provider enforce 默认被 `blocked_double_count` 阻断；显式 `true` 才允许与旧 `k_class` 叠加并保留高风险告警 |

> 类别 target 公式为 `equity × p_tier × budget_slots / 5`；`active` 用于 API 常态展示，`prospective` 仅在组槽位门允许本次新增时用于资金分配。账户级 `V15_MARGIN_TARGET_PCT=0.80`、可用保证金、挂单冻结、单币 envelope 20% 硬顶和 OKX `51008` 仍是所有类别共享的资金门。完整契约见 [`CONTRACT-V15-类别参数周期提供方-v1.md`](./CONTRACT-V15-类别参数周期提供方-v1.md)。

#### 入场条件类

| 配置项 | 默认值 | 说明 | 位置 |
|--------|--------|------|------|
| `V15_VOL_MULT` | `1.875` | 波动率倍数 | v15 |
| `V15_RSI_LOW` | `30` | RSI 超卖阈值 | v15 |
| `V15_RSI_HIGH` | `70` | RSI 超买阈值 | v15 |
| `V15_FIB_ZONE` | `IN_ZONE` | 斐波那契区域 | v15 |
| `BOUNCE_FILTER_ENABLED` | `true` | 反弹过滤开关 | v15 |

#### 离场与风控类

| 配置项 | 默认值 | 说明 | 位置 |
|--------|--------|------|------|
| `V15_TAKE_PROFIT_PCT` | `0.04` | 止盈比例 | v15 |
| `V15_USE_TRAILING_TP` | `true` | 移动止盈开关 | v15 |
| `V15_DAILY_LOSS_LIMIT` | `-50` | 日亏损限额 | v15 |
| `V15_MAX_CONSECUTIVE_LOSSES` | `5` | 最大连续亏损 | v15 |
| `V15_ALLOW_SHORT` | `true` | 是否允许做空 | v15 |

#### 风险评估器与数据质量门禁

| 配置项 | 默认值 | 说明 | 位置 |
|--------|--------|------|------|
| `V15_RISK_EVALUATOR_MODE` | `shadow` | 风险执行模式：`off` / `shadow` / `enforce`。云端实盘以 `/home/luke/.v15-trader.env` 的实际值为准 | env |
| `V15_RISK_DATA_QUALITY_BLOCK` | `true` | enforce 下是否因样本不足、无合格下跌腿、数据 invalid/stale 阻断新的 LONG 初始仓；`false` 降级为仅记录。shadow 始终只产生 `would_block` | env |
| `V15_RISK_DAILY_MIN_LEG_DRAWDOWN` | `0.10` | 日线“前高→后低”下跌腿的最小振幅；不满足时 `anchor_status=no_qualified_leg`、Fib ratio 为空。该值为待校准工程默认值 | env |
| `V15_RISK_RANGE_WINDOW_BARS` | `120` | 独立区间位置指标使用的已收盘日 K 根数；不足 120 根时 `range_position_120d` 等字段为空 | env |
| `V15_RISK_DAILY_LOOKBACK` | `180` | Fib 日线锚点搜索窗口；指数源拉取判定取 `max(120,180)+1` 根原始 K 线（额外 1 根用于未收盘 K） | env |
| `V15_RISK_MIN_DAILY_BARS` | `60` | 可计算风险参数所需的最少日 K 数；少于该值映射为 `INSUFFICIENT_HISTORY` | env |
| `V15_RISK_MIN_WEEKLY_BARS` | `20` | 周线锚点所需的最少周 K 数；不足时回退日线锚点/指数源 | env |

> 数据口径：`120` 指 120 根已收盘日 K。OKX 7×24 日 K 近似自然日，不是传统股票的 120 个交易日。合约历史不足时，系统会读取 `{BASE}-USD` 指数 K 线作为风险锚点/区间基准；指数价格不用于下单、保证金或强平计算。初始开仓的实际硬阻断（风险/数据质量、类别预算/资金分配、资金预检、legacy 风控闸）会通过 `_feishu_alert_v15("risk", ...)` 按“币种+主原因+UTC 日”去重告警；shadow 的 `would_block` 不发送阻断告警。平仓冷却等前置闸门仍以日志/状态为主，避免高频噪音。

#### 性能优化类

| 配置项 | 默认值 | 说明 | 位置 |
|--------|--------|------|------|
| `V15_POLL_INTERVAL` | `3600` | 轮询间隔（秒） | v15 |
| `V15_LOG_LEVEL` | `INFO` | 日志级别 | v15 |

---

## 3. 配置变更管理

### 3.1 变更流程

1. **评估影响**: 确认变更影响范围（是否需要回测验证）
2. **修改配置**: 修改对应配置文件
3. **更新文档**: 同步更新本文档
4. **验证生效**: 运行配置验证脚本
5. **记录变更**: 在 CHANGELOG 中记录

### 3.2 敏感配置管理

- API Key / Secret 等敏感配置禁止提交到代码仓库
- 敏感配置应使用 `.env.local` 或系统环境变量
- `.env.*` 文件中使用占位符或测试账户密钥

### 3.3 配置验证

运行以下命令验证配置：

```bash
cd 14-V15经典马丁策略
python3 -m lib.config_loader
```

或运行完整验证脚本：

```bash
make config-check
```

---

## 4. 常见问题

### Q1: 为什么修改了 .env.v15 但不生效？

**A**: 检查以下几点：
1. 是否有同名环境变量已设置（优先级更高）
2. 配置文件路径是否正确
3. 进程是否重启（配置启动时加载，运行中不动态刷新）

### Q2: LEVERAGE 在 common 和 v15 中都有，以哪个为准？

**A**: 以 `.env.v15` 为准。策略配置优先级高于公共配置。

### Q3: 如何临时修改配置测试？

**A**: 使用环境变量临时覆盖：
```bash
export V15_POLL_INTERVAL=60
python3 run.py
```

---

_本文档是配置管理的唯一事实来源，配置变更必须同步更新本文档。_
