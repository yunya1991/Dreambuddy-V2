# SPEC — 融合门禁分层与上线准入 v1.0

> 状态：已与用户确认，待落地
> 关联：`TECHNICAL_DESIGN-时序融合预测与42-50双通道-v0.1.md`（本文档细化其 §5.5 与 §7，不重复其预测模型）
> 适用域：29 事件驱动策略系统 → 22 执行引擎中心 → 50 NN 交易层

## 1. 背景与目标

现有 22 门禁由 29 事件推演驱动，依据经济日历、共识与 PM（预测市场）隐含概率，覆盖事前与事后。本次要把「周期推演」与「基线信号预测」并入，形成互补的三层判断，并把上线标准从「融合优于 analog」修正为「分段显著优于现有事件推演」。

目标：

1. 门禁从「单事件推演」升级为「阶段化多层判断」，不替换现有门禁。
2. 事前由 PM 定方向，周期/基线只调强度；事后由周期+基线主导，并纳入 surprise。
3. 任何强度不足都显式放行回 `50 → 22` 主线，且留下可复盘原因。
4. 只在分段对比显著优于现有事件推演时允许切换为 live 门禁。

非目标：不改 42/50 的发布语义；不让融合层开仓或平仓；不做历史 PM 数据回填。

## 2. 术语与边界

| 名称 | 定义 | 是否可决定方向 |
|---|---|---|
| 事件推演 | 经济日历 + 共识 + PM 隐含概率，现有门禁来源 | pre：可（经质量与语义校验）；post：降为归因 |
| 周期推演 | 同类事件历史 CAR、季节性、周期频谱 | pre：仅调强度；post：可为主 |
| 基线信号预测 | 统计基线/技术先验 | pre：仅调强度；post：可为主 |
| surprise | 实际值相对共识的偏离（方向与幅度） | post：可为主 |
| 融合门禁 | 本文档定义的阶段化合成门禁 | 只拦反向开仓 |

## 3. 核心原则

1. **互补不替代**：三类预测回答不同问题，禁止简单投票或平均。
2. **分段主辅**：不同时间窗口主动权不同，不得跨段套用权重。
3. **包含式门禁**：现有事件推演门禁全程保留；融合门禁是叠加扩展。
4. **只拦开仓**：融合门禁不参与平仓、减仓、加仓；不产生任何开仓指令。
5. **强度不足即放行**：由融合层自行判定并回落 `50 → 22`，不得默认拦截。
6. **一切判定可复盘**：每次 veto/pass/observe 都写结构化审计。

## 4. 时间窗口模型

以事件 `release_at`（T）为锚点，定义三段：

| 阶段 | 区间 | 门禁行为 |
|---|---|---|
| `pre` | `(T - pre_window, T - announce_window)` | 可拦截反向开仓 |
| `announce` | `[T - announce_window, T + announce_window]` | 仅观察 `observe`，不拦截 |
| `post` | `(T + announce_window, +∞)` | 可拦截反向开仓 |
| `unknown` | `release_at` 缺失/非法 | 放行并记录 |

默认值（可配置，云端校准后冻结）：`pre_window = 72h`，`announce_window = 30min`。

边界规则：区间左闭右开，同一事件只落一个阶段；跨日不拆分。

## 5. 门禁合成规则

### 5.1 PM 质量门槛

方向交给 PM 前，必须先计算质量分：

| 因子 | 含义 | 默认下限 |
|---|---|---|
| `spread` | 最优买/卖价差 | ≤ 0.05 |
| `depth_usd` | 盘口深度折算美元 | ≥ 5,000 |
| `volume_24h` | 24h 成交额 | ≥ 10,000 |
| `market_agreement` | 多市场同向比例 | ≥ 0.6 |

综合 `pm_quality ∈ [0,1]`；低于 `quality_floor=0.6` 记 `grade=degraded`。`degraded` 时 PM 仅作参考，不得单独决定方向。

### 5.2 方向裁决

- `pre`：方向 = PM 方向，但须同时满足
  1. `pm_quality ≥ quality_floor`；
  2. **金融语义校验通过**：方向与基础语义一致（例：利率上行 → 成长/久期资产承压）。
  任一不满足 → 方向标记 `downgraded`，本事件不产生 veto（放行）。
- `post`：方向 = 周期推演与基线预测的一致方向；不一致时取强度更高者并标记 `conflict`；surprise 与之一致时加强，相反时降级。
- `announce` / `unknown`：不裁决方向。

语义校验规则表由 `event_driven/semantic_rules.py` 维护，按 `event_type × bucket` 给出允许方向集合；缺失规则视为 `skipped`，不阻断但记审计。

### 5.3 强度合成

```
pre:
  strength = w_pm * pm_signal
           + w_cycle * cycle_consistency
           + w_base  * baseline_consistency
  （周期/基线只贡献一致性，不改变方向）

post:
  strength = w_surprise * surprise_score
           + w_cycle    * cycle_confidence
           + w_base     * baseline_confidence
```

初始权重（可配置，需云端校准后冻结）：pre `0.6 / 0.25 / 0.15`；post `0.4 / 0.35 / 0.25`。

`w_*` 之和为 1；任一分量缺失时按剩余分量归一化，并记 `degraded_component`。

### 5.4 拦截与放行判据

产生 veto 必须同时满足：

1. `phase ∈ {pre, post}`；
2. 方向非 `neutral` 且未被 `downgraded`；
3. `strength ≥ veto_threshold`（默认 0.75）；
4. 校准可用：`calibration.coverage ≥ 0.6` 且该分组 `n ≥ 100`；
5. 证据年龄 ≤ `max_evidence_age`（pre 默认 6h，post 默认 25h）；
6. `pm_quality` 在 pre 段达标。

任一不满足 → `decision=pass`，`reason` 记录具体项，交回 `50 → 22`。

`announce` 段固定 `decision=observe`。

### 5.5 只拦开仓

- 仅当订单 `action ∈ {open, add}` 且方向与 veto 方向相反时拒绝；`add` 是否纳入由 22 配置决定，默认纳入。
- `close / reduce / stop_loss / take_profit` 永不读取融合门禁。

## 6. 与现有 22 门禁的关系

1. 现有 `EventOpeningVetoGate`（事件推演）**保持启用**，全程有效。
2. 新增 `EventFusionVetoGate` 与其并列注册，二者为「或」关系：任一拒绝即拒绝。
3. 融合门禁不覆盖、不删除旧门禁的 targets；两份状态文件独立：
   - 旧：`runtime/event_veto_state.json`
   - 新：`runtime/event_fusion_veto_state.json`
4. 开关独立：`EVENT_VETO_ENFORCE` 控制旧门禁，`EVENT_FUSION_VETO_ENFORCE` 控制新门禁，默认均为 `0`。
5. **禁止**为启用融合门禁而将 `EVENT_VETO_ENFORCE` 置 0。

## 7. 强度不足与回落主线

触发回落的条件（任一）：

- 阶段为 `announce`/`unknown`；
- 方向 `downgraded` 或 `neutral`；
- `strength < veto_threshold`；
- 校准覆盖率/样本/证据年龄不达标；
- 任何内部异常（FAIL-OPEN）。

回落行为：融合层不产生 veto，订单进入常规 `50 域 → 22 域` 链路，由 50 自身条件与 22 其他门禁决定。回落必须写入 `reason`，不得静默。

## 8. 校准模型

- 按 `phase × event_type × bucket` 分组，分别统计历史方向命中率。
- 基线为**现有事件推演的真实输出**（`event_veto_state.json` 的 targets/strength），不是 analog 代理，也不是「共识+PM」概念。
- 样本必须同口径成对：同一 `event_id / bucket / horizon / as_of`。
- 历史 case 无预测时用 walk-forward 重建，但只用于补齐特征，不作为基线。
- 校准文件：`runtime/event_fusion_gate_calibration.json`，`schema=event_fusion_gate_calibration.v1`，必须含 `phase` 维度与 `mode`。

## 9. 上线准入门槛

分段判定，任一段不达标即暂缓：

| 项 | 要求 |
|---|---|
| 样本 | `pre` 与 `post` 各自成对样本 ≥ 100 |
| 主指标 | `direction_brier` 差值均值 > 0 |
| 显著性 | bootstrap 95% CI 下界 > 0 |
| 成本 | 误拦率（拦掉原本盈利开仓的比例）不高于基线 |
| 稳定性 | 滚动 3 个窗口方向一致为正 |

`announce` 段不参与准入（只观察）。全部达标才允许 `EVENT_FUSION_VETO_ENFORCE=1`；否则保持 shadow。

## 10. 监控与每日复盘

每次判定写一条 `fusion_gate_decision.v1` 到 `runtime/event_fusion_gate_audit.jsonl`：

```json
{
  "schema_version": "fusion_gate_decision.v1",
  "audit_id": "sha256-16",
  "as_of": "ISO8601",
  "forecast_id": "ef-...",
  "event_id": "...",
  "bucket": "...",
  "phase": "pre|announce|post|unknown",
  "direction": "long|short|neutral",
  "direction_source": "pm|cycle_baseline|none",
  "semantic_check": "pass|fail|skipped",
  "quality": {"pm_score": 0.0, "grade": "ok|degraded", "factors": {}},
  "strength": {"value": 0.0, "components": {}, "threshold": 0.75},
  "decision": "veto|pass|observe",
  "reason": "string",
  "calibration": {"coverage": 0.0, "n": 0, "phase_n": 0}
}
```

日报 `15-监控告警系统/scripts/fusion_daily_review.py` 增加：

- 按 `phase` 分组的 veto/pass/observe 计数；
- 回落原因 Top-N；
- PM `degraded` 占比与语义 `fail` 占比；
- 被拦信号的事后 `car_20d` 与「被拦方向本可获利」比例；
- 分段准入进度（样本数、差值、CI、误拦率）。

## 11. 数据与开关契约

| 项 | 值 |
|---|---|
| 融合门禁状态 | `runtime/event_fusion_veto_state.json` |
| 影子状态 | `runtime/event_fusion_veto_state.shadow.json` |
| 审计 | `runtime/event_fusion_gate_audit.jsonl` |
| 校准 | `runtime/event_fusion_gate_calibration.json` |
| 快照归档 | `runtime/history/YYYY-MM-DD/`（幂等） |
| 新门禁开关 | `EVENT_FUSION_VETO_ENFORCE`（默认 0） |
| 旧门禁开关 | `EVENT_VETO_ENFORCE`（保持 1，禁止置 0 以启用新门禁） |
| 权重/窗口 | `29-.../config/fusion_gate.yaml`（新增，带默认值） |

## 12. 验收标准

1. 单元测试：阶段判定边界、PM 质量分级、语义校验、强度归一化、回落原因、只拦开仓、两门禁叠加、审计幂等。
2. 影子验证：真实产物下 `decision` 分布合理，无 `unknown_phase` 误拦；旧门禁行为不变。
3. 分段准入脚本可运行，输出 `APPROVED/BLOCKED` 与逐项原因；无样本时输出 `BLOCKED:no_samples`。
4. 日报可生成并按 phase 归因；推送失败不影响归档。
5. 回滚：仅关 `EVENT_FUSION_VETO_ENFORCE`，旧门禁不受影响。

## 13. 风险与缓解

| 风险 | 缓解 |
|---|---|
| PM 薄盘导致方向失真 | 质量门槛 + 语义校验 + 降级放行 |
| 周期/基线相关性导致虚增强度 | 相关性检查，重复信息按单项计 |
| 公布瞬间误拦 | announce 段只观察 |
| 校准样本不足造成「无门禁」 | 强度判据显式放行并审计，不假装有门禁 |
| 基线定义漂移 | 固定为 `event_veto_state.json` 真实输出，同口径成对 |

## 14. 落地里程碑

1. 叠加语义固化（不关旧门禁）+ 双门禁叠加测试。
2. `event_phase` 阶段判定模块与测试。
3. 语义规则表与 PM 质量模块。
4. 强度合成重构（pre/post 两套权重）。
5. 分段校准与准入脚本。
6. 日报 phase 归因。
7. 云端 shadow 积累 → 首次分段判定 → 决定是否 live。
