# 资产估值一级模块设计（Asset Valuation Dashboard）

> **版本**：v1.0  
> **日期**：2026-12-14  
> **状态**：设计与书面 Spec 已获用户批准，进入实施  
> **上游**：[BDSM 估值系统 Spec](./2026-12-13-bdsm-valuation-system-spec.md) v0.3.4  
> **视觉方向**：布局 A（榜单 + 右侧详情）+ A1 Slate Professional  
> **实施方式**：只读聚合 BFF + Next.js 前端，不触发生产估值、回测、回填或交易

## 1. 目标与产品边界

新增与“基本面”“经济日历与预测市场”同级的一级模块 **资产估值**。页面回答三个问题：

1. 当前不同资产的估值分位、低估分和区间是什么；
2. 这些结果由哪些真实方法、补维方法和质量门控构成；
3. 数据覆盖、历史缺口与假设检验处于什么状态。

页面是 **v2 影子估值研究台**，不是买卖信号页。首屏持续披露：

> 贵便宜、证据质量与区间 · 不直接输出买卖点

首期必须保留以下边界：

- `ENABLE_VALUATION_V2` 继续默认关闭；本模块只读已有产物，不修改开关。
- 不改变旧七信号、`valuation_percentile`、MA200 合并、phase、方向、评分、仓位、退出或下单。
- 不把旧 `valuation_percentile=50` 或其他旧字段映射成 v2 估值。
- 现有“基本面”页 BTC MVRV/NUPL/Puell 面板保留且行为不变；新 BTC 详情只增加旧面板入口。
- pooled 真实面板、真实 PIT 宏观拟合、在线回测、审批、回填和历史曲线不在首期范围。
- 不写生产数据库，不 commit/push，不部署；实施和验收使用本地代码、测试夹具及既有只读副本。

## 2. 已确认决策

| 决策项 | 结论 |
|---|---|
| 资产范围 | 全部已注册资产；未接入和数据不足者保留并显示原因 |
| 子页深度 | 估值总览、覆盖与质量、方法口径可用；假设检验只读 |
| 历史趋势 | 首期不做曲线，只显示当前快照结果 |
| 旧 BTC 面板 | 原样保留，新页面提供跳转 |
| 推进方案 | 只读聚合层 + 最新快照优先，不在请求时重算估值或 bootstrap |
| 主榜排名 | 仅 `composite_allowed=true` 的资产显示正式数值并参与低估分排序 |
| pending 资产 | 不进入主榜，只在“覆盖与质量”的待登记区展示 |
| 视觉 | A1 Slate Professional，沿用 slate/indigo 深色工作台 |

## 3. 信息架构与导航

### 3.1 一级入口

在 `3.1-FRONTEND/src/lib/navigation.ts` 的 `ALL_NAV_ITEMS` 中新增：

- `id`: `valuation`
- `label`: `资产估值`
- `href`: `/dashboard/valuation`
- `section`: `platform`
- 顺序：位于“基本面”和“经济日历与预测市场”之间
- 图标：使用现有导航支持的字符图标，不新增图标依赖

页面路由：`3.1-FRONTEND/src/app/dashboard/valuation/page.tsx`。

### 3.2 子 tab

| tab | URL `tab` 值 | 首期行为 |
|---|---|---|
| 估值总览 | `overview` | KPI、资产榜、资产详情；默认 tab |
| 覆盖与质量 | `coverage` | 可比组覆盖表、成员展开、pending registration |
| 假设检验 | `hypotheses` | H1/H2/H3/H7/H9 只读状态与审计缺口 |
| 方法口径 | `methods` | 后端返回的配置权重、统计门槛和口径说明 |

`tab` 缺省或无法识别时使用 `overview`。`tab` 与 `symbol` 均写入 URL query；使用 `router.replace(..., { scroll: false })` 更新，并支持浏览器前进/后退。

## 4. 估值总览

### 4.1 KPI

四个 KPI 均带统计口径说明：

1. **已准入资产**：`allowed_count / registered_asset_count`。分子是最新快照中 schema 有效、`status=shadow` 且 `composite.composite_allowed=true` 的注册资产数。
2. **方法检查覆盖率**：coverage matrix 中适用且为 true 的方法检查项数 / 适用检查项总数。它表示源数据与方法检查覆盖，不是可合成资产比例。
3. **待补 180 周历史**：`vertical_required=true` 且 coverage `has_vertical=false` 的注册资产数。
4. **假设状态**：分别显示“协议未批准”“审计未生成”“数据不足”或“已有检验报告”，不得把未批准/样本不足显示为“策略无效”。

覆盖率精确规则：

- 逐成员读取 coverage matrix 的 `methods` 布尔检查项。
- 对 `vertical` 键，只有 `vertical_required=true` 时计入分母；首期要求纵向估值历史的资产类别显式限定为 `crypto`、`us_stock`、`rates_credit`，与现有 coverage 能力实现保持一致。
- 其他方法键按 matrix 已返回的适用性计入；false 是缺口，不能从分母删除。
- 某成员适用检查项为 0 时，其覆盖率为 `null`，状态为 `method_not_configured`，不计入分子或分母。
- 全局分母为 0 时，覆盖率为 `null`，页面显示“未配置可统计检查”，不显示 0%。

### 4.2 筛选与排序

工具栏支持：

- 搜索 symbol，去除首尾空白并转大写；
- 资产类别筛选；
- peer group 筛选；
- 状态筛选：`all`、`allowed`、`not_allowed`、`not_emitted`、`method_not_configured`；
- “仅看可合成”开关，默认关闭。

首期不做服务端分页。注册表资产规模为数十至百余项，overview 一次返回全部条目，前端在本地完成搜索、筛选和排序。

排序规则：

1. `allowed` 资产在前，按 `undervalued_score` 从高到低；
2. 其余资产按 symbol 稳定排序并置于其后；
3. 不允许用 `weighted_percentile=50`、零或旧字段填充缺失值参与排序。

### 4.3 左侧资产榜

列：

- 资产 / peer group；
- 低估分；
- 加权估值分位；
- 80% 区间；
- 质量/准入状态。

展示规则：

- 分位保留 1 位小数，低估分保留 2 位小数；区间显示为低估分区间。
- 只有 `allowed` 显示正式数值；其余资产的数值和区间均为 `—`。
- `not_allowed` 可显示首要 blocker；`not_emitted` 显示“v2 尚未生成”；`method_not_configured` 显示“方法未配置”。
- `partial`、`insufficient`、`sufficient` 是数据质量，不得替代准入状态。
- 选中行使用独立视觉态，并提供可聚焦的“查看 `SYMBOL` 详情”按钮；不能只依赖行点击。

### 4.4 右侧资产详情

详情按以下顺序组织：

1. **标题区**：symbol、asset class、peer group、leader、快照 `as_of`、`status`、data quality。
2. **合成区**：加权估值分位量表、低估分、区间及区间依据。量表明确“0 = 相对便宜，100 = 相对昂贵”。
3. **证据权重**：真实权重、封顶后真实权重、补维权重、evidence confidence、quality score、quality gate。
4. **宏观状态**：enabled、regime、regime confidence、macro support、β 是否可用及降级原因。当前没有真实 PIT 宏观面板时，明确显示 `macro_disabled`、`beta_unavailable` 等，不显示非零支持度。
5. **方法明细表**：method、available、raw、vertical、horizontal、residual、有效权重、provenance、data_at、sample size、degraded。
6. **阻断与降级**：composite blockers、全局 degraded、peer center 状态。重复码去重并保留可复制的原始文本。
7. **旧版入口**：仅 BTC 显示“查看旧版链上指标”，跳转 `/dashboard/fundamental?tab=onchain`。现有基本面页只在点击时切换 tab，因此首期需对该页做一个小的兼容改动：首次挂载时读取 `tab`，仅接受现有 tabs 白名单中的值；无参数、非法参数和既有日历重定向行为保持不变。不增加 `symbol` 参数，也不迁移旧面板。

非 `allowed` 资产可以在“诊断数据”中展示已有中间结果，但必须标注“未准入，不参与正式排名”，且顶部合成值仍为 `—`。

### 4.5 选中规则

- URL 中 `symbol` 有效且属于当前可见列表时，优先选中。
- 无有效 `symbol` 时，依次选择：第一个 `allowed` 资产、BTC（若可见）、当前列表第一个资产。
- 筛选、搜索或排序后，若当前选中项不在可见列表，自动选择第一个可见项并更新 URL。
- 空列表时显示空态并清空详情，不保留上一个资产的过期详情。

## 5. 覆盖与质量

### 5.1 可比组表

每个 peer group 展示：

- group 名称与 asset class；
- leader、成员数、最小成员数是否满足；
- closure ratio、vertical ratio；
- `closed / partial / no_source / insufficient_members`；
- `closed` 所需条件未满足的主要原因。

点击组行或专用按钮展开成员。成员明细展示：

- 真实方法数；
- `has_vertical`；
- 每个 coverage 方法检查项的 true/false；
- capabilities 中的原始可用性布尔值；
- `vertical_required` 与“不适用”标记。

`closed` 必须直接采用现有 coverage matrix 的判定，不在前端重新发明 G1 阈值。

### 5.2 待登记区

单独展示 `pending_registration`：拟归入的 peer group、symbols、原因。pending 资产不进入 KPI 的注册资产分母，也不进入主榜。

## 6. 假设检验

### 6.1 展示对象

| 假设 | 页面信息 |
|---|---|
| H1 | early exit 改善与 Calmar 不劣化；所需 paired exits/Calmar/trades |
| H2 | 水位 ≥80 后 30 天收益、单边检验、n≥30、非重叠事件要求 |
| H3 | 催化事件下 30 天超额、胜率、n≥50 |
| H7 | raw/residual paired 超额或回撤改善、n≥30 |
| H9 | 80% 区间覆盖率、目标范围 75%–85%、最少 30 个已完成区间观测 |

每项展示：协议阈值、最小样本量、实际评估样本量（仅在已执行评估时）、p 值/调整后 p 值（若有）、效应量（若有）、`passed`、`confirmed`、降级码和缺失数据。

### 6.2 状态语义

- `protocol_not_approved`：协议尚未获用户批准，不执行检验；结果样本量显示 `—（未评估）`，不能把协议拦截报告中的 n=0 说成“真实样本为 0”。真实数据审计计数从 `data_audit` 单独展示。
- `insufficient_data`：已具备评估入口但样本不足，`passed=null`、`confirmed=false`。
- `evaluated`：已有计算结果；`passed` 是阈值判断，家族最终结论以 Holm 校正后的报告为准。
- `audit_not_generated`：没有审计报告，不展示 n=0，也不展示 p 值。
- `report_invalid`：报告存在但无法解析或 schema 不受支持，对应面板显示错误；不得现场重跑回测。
- H9 读取独立区间覆盖率报告；没有报告时显示“区间覆盖率审计未生成”，不得用 bootstrap 区间本身宣称覆盖率有效。

`summary.hypothesis_status` 的总状态优先级固定为：`report_invalid` → `audit_not_generated` → `protocol_not_approved` → `evaluated`（至少一项已评估）→ `insufficient_data`。家族 `confirmed=true` 时另显示“已有假设获确认”，不得覆盖单项状态。

页面不提供“运行回测”“批准协议”“重新审计”按钮。

## 7. 方法口径

方法页由后端 `methods` 响应驱动，展示：

- 每个 peer group 的配置权重；
- residual 不可用时的权重回并规则说明；
- 真实方法权重下限 50%、补维权重上限 30%；
- quality 缺失时 gate=0.7，quality score <0.3 时 gate=0.7，否则 gate=1.0；
- 纵向分位至少 180 周；
- 宏观 β：月度至少 60 个完整观测、季度至少 20 个，最多 3 个预测变量，Newey-West lag=3，斜率先验 `N(0, 0.1)`；
- β 收缩规则：CI 含 0 或 `|t|<1.5` 时 β=0；`1.5≤|t|<2` 且 CI 不含 0 时系数减半且不显著；`|t|≥2` 且 CI 不含 0 时才可显著；
- bootstrap：至少 180 周，默认 1000 次、block=12 周、80% 区间，多方法固定权重复制合并，并披露 `independent_method_bootstrap`；
- 低估分公式：`clamp((1 - weighted_percentile / 50) * quality_gate, -1, 1)`；区间由分位区间按同一质量门控反转得到；
- 真实权重 ≥50% 的准入判断使用补维封顶前的 `real_weight_ratio`，页面同时展示封顶后比例，不能用后者掩盖原始证据不足；
- 方法配置权重不等于方法已接入、数据已覆盖或假设已验证。

## 8. 后端只读聚合设计

### 8.1 组件边界

新增以下 Python dashboard 查询模块及 CLI：

- `force_vector/valuation/dashboard_query.py`：注册表、快照、coverage、报告的只读装载与响应组装；
- `force_vector/valuation/dashboard_cli.py`：子进程 JSON 入口，不写报告、不访问网络；
- 对应 `tests/test_valuation_dashboard_query.py`。

Next.js：

- `src/lib/v3/api/valuation.ts`：TypeScript 类型与 API client；
- `src/components/features/valuation/`：总览、榜单、详情、覆盖、假设、方法组件；
- `src/app/dashboard/valuation/page.tsx`：路由与 tab/symbol 状态；
- 复用并扩展 `src/app/api/fundamental/[...path]/route.ts`，在聚合器和 prediction-market 分支之前增加 `valuation/*` 只读分支；首期只暴露 GET，POST 对这些路径返回 405。

Python 模块必须使用包化导入，不新增 `sys.path.insert`，不跨域 import 其他域的 `scripts/` 或内部模块。

### 8.2 API

所有路径位于 `/api/fundamental/valuation/`：

#### `GET overview`

返回：

- `schema`: `valuation_v2.dashboard_overview.v1`；
- `source`: 快照日期、生成时间、报告文件名等非路径来源信息；
- `summary`: 注册资产数、allowed 数、覆盖率分子/分母/比率、待补历史数、假设总体状态；
- `items[]`: 每个注册资产的列表字段、准入状态、质量状态、首要 blocker、coverage 状态和 `vertical_required`。

coverage 子查询失败时，overview 仍返回 200 和完整榜单，但 `summary.coverage=null`、`summary.pending_history_count=null`，并设置 `summary.coverage_error` 为脱敏错误码；不得把该错误转换为 0%、0 个待补或“无数据”。hypotheses 摘要读取失败同样只把 `summary.hypothesis_status` 标为 `report_invalid`，不阻断榜单。

支持可选 query：`asset_class`、`peer_group`、`status`、`allowed_only`、`q`。非法 `status`、布尔值或参数长度返回 400；未知的非枚举筛选值返回空结果。页面默认请求全量并在本地筛选，API 筛选能力供测试和外部只读调用。

#### `GET detail?symbol=BTC`

返回该 symbol 的：

- overview 摘要；
- 完整 `valuation_v2.snapshot.v1` 的 methods、composite、macro、peer center、degraded、health；
- coverage 对应成员信息；
- `vertical_required`。

`symbol` 缺失、为空、长度超过 32 或不符合 `[A-Za-z0-9._-]+` 时返回 400 `invalid_symbol`；格式合法但不在注册表时返回 404 `symbol_not_registered`。pending symbol 不提供主详情。

#### 响应信封

五个端点统一返回现有 api client 可识别的成功信封：

```json
{ "success": true, "data": { "schema": "..." } }
```

失败返回：

```json
{
  "success": false,
  "error": { "code": "machine_readable_code", "message": "可读说明" }
}
```

BFF 负责将 CLI 的参数错误、未知命令、快照无效、DAL 不可读和内部异常映射为稳定错误码；Python CLI 的 stdout 只输出一个 JSON 对象，诊断信息写 stderr。返回给前端的错误 message 必须经过脱敏，不得包含服务器绝对路径、环境变量或凭据。

#### `GET coverage`

返回现有 coverage matrix 的 groups、pending、summary、生成时间和 G1 参数，并为每成员补充 `vertical_required` 与适用检查项说明。不得暴露服务器绝对 `dal_db` 路径。

#### `GET hypotheses`

返回最近离线 P1 报告的 protocol、hypotheses、data audit、generated_at（若报告包含）和文件来源；若配置了独立 H9 报告，同时返回 H9。报告缺少 `generated_at` 时，`generated_at=null`，页面显示“报告时间未知”；不得把文件 mtime、页面请求时间或当前时间伪装成报告生成时间。报告缺失使用 §6.2 的 `audit_not_generated` 空态，不现场调用 `backtest_cli`。

#### `GET methods`

返回：

- registry updated_at、min_members；
- peer groups 及其 `configured_weights`；
- real/imputed 权重门槛、quality、macro、bootstrap、H1/H2/H3/H7/H9 的展示常量；
- “配置不等于已验证”的明确提示。

### 8.3 环境与路径

- `VALUATION_SNAPSHOT_DIR`：BDSM 快照目录；默认 `11-易经推理系统/.workbuddy/bdsm`。
- `VALUATION_DAL_PATH`：只读 SQLite 路径；缺省使用 coverage matrix 现有默认路径。
- `VALUATION_BACKTEST_REPORT`：离线 P1 审计报告 JSON 路径；未设置时视为未生成。
- `VALUATION_INTERVAL_REPORT`：可选 H9 覆盖率报告路径；未设置时视为未生成。
- `DREAMBUDDY_ROOT`：可选仓库根覆盖；BFF 未设置时由 `process.cwd()` 的 `3.1-FRONTEND` 父目录推导。

BFF 以 `python3 -m valuation.dashboard_cli` 调用，`PYTHONPATH` 将 `11-易经推理系统/scripts/memory_l4/force_vector` 置前并保留 `11-易经推理系统/scripts/memory_l4`。该入口直接加载轻量 `valuation` 包，避免 `force_vector/__init__.py` 预热整套战略计算模块导致 detail/hypotheses 超过 30 秒超时；不得在 Python 代码中拼接 `sys.path`。响应中的 source 只含 basename 或逻辑数据源名称，不返回绝对路径、凭据或环境变量。

### 8.4 快照选择与损坏处理

- 只识别 `bdsm_snapshot_YYYYMMDD.json`，按快照内 `snapshot_date` 选择最新；相同日期依次比较 `generated_at`、文件名。
- 目录不存在或没有任何匹配文件：`snapshot=null`，overview 仍返回注册表和 200，`allowed_count=0`；各资产按下方状态优先级显示 `not_emitted` 或 `method_not_configured`。
- 最新文件 JSON 损坏、`coins` 不是对象或 `coins` 为空时，overview/detail 返回 503 `latest_snapshot_invalid`；不得静默回退旧日期并冒充最新。
- 单资产 v2 payload 损坏时，该资产标为 `not_allowed` / `invalid_v2_payload`，其他资产和 coverage 不受影响。
- 资产没有 `valuation_v2` 键时，即使旧 coin 中存在 `valuation_percentile` 也不得回退：若该资产类别尚无估值适配器，状态为 `method_not_configured`；若已有适配器但本快照未产出，状态为 `not_emitted`。
- v2 存在但 schema 不支持或 `status` 不是 `shadow`：状态为 `not_allowed`，首要原因分别为 `schema_unsupported` 或 `v2_disabled`。
- 只有 schema 受支持、status=shadow、composite 为对象且 `composite_allowed=true` 才是 `allowed`；其余 shadow 结果为 `not_allowed`。
- 状态优先级固定为：`allowed` → `not_allowed`（含 invalid/disabled/schema 不支持）→ `not_emitted` 或 `method_not_configured`。`method_not_configured` 只由后端按 asset class 的实际适配器可用性给出，不能由 coverage false 或数据库查询失败推断。

### 8.5 缓存、超时与并发

- BFF 对成功结果做进程内 TTL 缓存和同 key in-flight 去重：
  - overview/detail：30 秒；
  - coverage：300 秒；
  - hypotheses：60 秒；
  - methods：300 秒。
- 错误、损坏报告和降级失败结果不写入成功缓存。
- overview 因包含 coverage 子查询，超时 60 秒；detail/hypotheses/methods 超时 30 秒；coverage 60 秒。
- 首期失败时不返回过期缓存，避免把不同 `as_of` 的数据当作同一时刻结果。

## 9. 前端状态、可访问性与响应式

### 9.1 独立加载与错误边界

- 四个 tab 按需加载；切换 tab 不阻塞已加载的其他面板。
- overview 中 registry/snapshot 是主数据：若没有任何快照，按 §8.4 返回注册表和 `not_emitted` / `method_not_configured` 空态；若最新快照损坏，显示快照错误且不回退旧日期；若注册表本身无效，总览显示致命配置错误。
- coverage 读取 DAL 失败只影响 coverage，不把数据库故障显示为“无数据”。
- hypotheses 报告缺失是正常空态；报告损坏是错误态。
- detail 加载期间保留列表，但清空旧详情，防止显示上一个 symbol 的数据。
- 错误码、可读消息和重试入口同时展示；重试只重新请求只读接口。

### 9.2 响应式与可访问性

- 桌面端总览使用约 5:7 的两栏；宽度低于 1024px 时上下排列。
- 表格在窄屏允许横向滚动，不压缩数字到不可读。
- 状态同时使用文本标签和颜色，不只依赖红绿色。
- 所有交互控件可通过 Tab 聚焦，使用按钮或链接完成选择；焦点态清晰。
- 分位量表提供 `aria-label` 或等效文本；不得仅靠颜色表示便宜/昂贵。
- 不新增图表库，不引入动画或装饰性视觉噪声。

## 10. 测试与验收

### 10.1 Python 查询层测试

使用临时目录和合成注册表/快照，先写 RED 测试再实现，至少覆盖：

1. 全部注册资产进入 overview，pending 不进入；
2. 缺少 v2 时为 `not_emitted`，旧 `valuation_percentile=50` 不产生分数；
3. `composite_allowed=false` 不显示正式数值、不参与 allowed 计数；
4. 只有 shadow + 受支持 schema + allowed 才进入排名；
5. 最新快照按 snapshot_date/generated_at 选择；
6. 最新文件损坏返回明确错误，不静默使用旧文件；
7. 单资产损坏只降级该资产；
8. 非法/未注册 symbol 的 400/404 约定；
9. coverage 分母排除不适用的 vertical，待补历史不包含 ETF/指数等不适用资产；
10. 空分母返回 null 而不是 0；
11. hypotheses 未生成、未批准、数据不足、已评估四种状态不混淆；
12. H9 缺失不伪造覆盖率；
13. methods 权重来自 `METHOD_WEIGHTS`；
14. 响应不包含服务器绝对路径；
15. SQLite 以只读 URI 打开，CLI 不写报告、不调用回测或网络；
16. coverage 查询失败时，overview 的覆盖率和待补历史均为 null，并保留完整榜单。

### 10.2 BFF 与前端测试

BFF：

- query 校验、symbol 校验、400/404/503；
- 子进程超时和非零退出；
- TTL、并发去重、失败不缓存；
- 只允许 GET。

前端：

- 一级导航位置、label、href；
- 四个 tab 与 URL 同步；
- 搜索、筛选、仅看可合成和排序；
- 筛选后选中项自动切换、空列表清空详情；
- allowed 显示数值，其他状态显示 `—`；
- 方法明细和 blocker/degraded 完整渲染；
- 覆盖组展开与 pending 区；
- 假设状态文案，不把 null 显示为失败或无效；
- BTC 旧面板链接；
- 加载、空态、部分失败与重试；
- 窄屏基本布局和键盘可达。

### 10.3 回归与浏览器验收

实施完成后运行：

- 本模块 Python 测试及相关 valuation 回归；
- 相关 BFF/前端 Jest 定向测试；
- TypeScript 类型检查；
- 工程护栏 B-001/B-003 检查；
- 实际页面浏览器验收。

浏览器验收必须核对：

- KPI 分子/分母与榜单、覆盖明细一致；
- 快照 `as_of`、coverage `generated_at`、审计 `generated_at` 分开显示；
- 当前真实样本下大量资产为待数据/未准入，页面不出现伪造 50 分；
- 假设页只显示审计状态，不出现“策略已证伪/无效”；
- 刷新、浏览器前进/后退、筛选深链和旧面板链接可用；
- 控制台无未处理异常，网络请求无意外 POST 或回测请求。

宣称“通过”时必须给出实际命令和结果，不得将不同测试范围的计数相加，也不得声称全仓测试通过。

## 11. 非目标与后续顺序

首期不做：

- 历史估值曲线、多日期对比和导出；
- 请求时重算、实时 bootstrap、在线回测或协议审批；
- 数据回填、云端写入、生产覆盖变更；
- pooled 加密真实面板，直到 `growth/profitability/risk` 有同口径定义；
- 真实 PIT 宏观面板、H4/H8 结论和 H9 覆盖率确认；
- 新交易信号、仓位规则或自动执行动作；
- 旧 BTC 面板迁移与旧导航重组。

建议实施顺序：

1. Python 查询层及契约测试；
2. BFF 路由、缓存、错误映射及测试；
3. API client 与总览组件；
4. 覆盖、假设、方法三个子页；
5. 导航接入、响应式/可访问性和浏览器验收。

云端只读核查可在实施前后另行进行，但不是页面开发的前置条件；任何生产回填、commit、push、部署均需单独明确授权。
