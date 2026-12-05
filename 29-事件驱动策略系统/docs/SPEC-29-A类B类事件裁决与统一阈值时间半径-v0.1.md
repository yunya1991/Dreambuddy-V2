# SPEC — 29 事件门禁：A/B 分类与统一裁决（v0.3）

> 日期：2026-12-05 ｜ 状态：**Draft v0.3（P1 后端已实现：逐桶裁决 + live 护栏 + 标签 + 22 分桶消费）**
> 评审记录：[REVIEW-SPEC-29-A类B类事件裁决与统一阈值时间半径-v0.1.md](./REVIEW-SPEC-29-A类B类事件裁决与统一阈值时间半径-v0.1.md)（Major 4 / Minor 6，已在本版逐条修订）
> 关系：**替代** [SPEC-29二层门禁与新闻驱动-v0.1.md](./SPEC-29二层门禁与新闻驱动-v0.1.md) 的 D5（"不冲突、按时效分层"）为"**显式 A/B 分类 + 确定性冲突裁决**"；D1/D2/D4/D6/D7/D8 沿用。
> 前置：[SPEC-29宏观日历预期门禁-v0.1.md](./SPEC-29宏观日历预期门禁-v0.1.md)（A 类，内部 v0.2）、[SPEC-29密码学安全事件与摄取健康-v0.1.md](./SPEC-29密码学安全事件与摄取健康-v0.1.md)（B 类）、`pm_pre_event.py`（A 类无共识兜底）。
> 本文只定义**门禁裁决层**，不新增开仓权；29 仍只做"否决开仓 + 可选平仓"。

---

## 0. 背景问题（本次要解决的单一问题）

29 目前有两条事件源，但**没有统一的裁决语言**：

1. **A 类：经济日历（固定日期大事件）**——已有窗口阶段、方向推理链、PM 无共识兜底；
2. **B 类：新闻事件（偶发，如后量子/密码学安全）**——已有重要度加权、资产矩阵、半衰期。

现状问题：

- 两条轨只在 `direction_strength.fuse()` 做两两融合，**反向且双高 → neutral**，结果是"什么都不拦"，与"重要事件两边都要拦"相反；
- `open_block` 是**无强度阈值的硬拦截**，`hard_veto` 反向开仓阈值被置 **0**，与"任何拦截都要阈值"冲突；
- 时间半径分散在 A 的窗口阶段与 B 的半衰期里，缺少**统一到期/自动解除**契约；
- 没有显式的 A/B 分类、跨类优先度、冲突冻结规则。

本 SPEC 定义：**统一动作提案（EventActionProposal）→ 确定性裁决器（EventArbiter）→ 单一门禁决定**。

---

## 1. 决策表（需用户逐条确认）

| # | 决策项 | 建议结论 | 状态 |
|---|---|---|---|
| AB1 | A/B 显式分类 | 新增 `event_class ∈ {A_calendar, B_news}`；同一事件只能属于一类，禁止双计 | 待确认 |
| AB2 | 统一提案契约 | A/B 均先转 `EventActionProposal`，再交裁决器；裁决器不读原始新闻/日历 | 待确认 |
| AB3 | **任何拦截都要阈值（v0.2 修订）** | 阈值分两类：①**重要度阈值**——A tier1 在时间半径内可 `block_both`，**不受 confidence 限制**（回应"重要事件低共识也双拦"）；②**强度阈值**——方向拦截 `strength≥0.75`。取消 `hard_veto` 的"阈值 0"，但不是用 confidence 取代它 | 待确认 |
| AB4 | 时间脉冲/时间半径 | 每个提案带 `t0/half_life/time_stop/expires_at`；到期即剔除（自动解除） | 待确认 |
| AB5 | **冲突裁决** | "允许开仓方向集合交集"：交集为空 → `block_both`；区分 `protected_both`（单条 tier1 保护）与 `conflict_freeze`（多条互斥） | 待确认 |
| AB5b | 冲突冻结上限 | `conflict_freeze` 最长 `freeze_max_h=24h`，超时降级为 `tighten` + 告警；`protected_both` 不受此限，按 `expires_at` 到期 | 待确认 |
| AB6 | A 保护优先 | 高 tier A 的封锁**不能被 B 解除**；B 只能在 A 未覆盖方向内动作 | 待确认 |
| AB7 | 同向合并 | A/B 同向不叠加强度（取 max），只取更严格的方向限制；禁止 1+1=2 | 待确认 |
| AB8 | 平仓口径 | **本期继续只拦开仓、不启用平仓**；平仓提案只做影子计算，S3 经济门禁通过后再开 | 待确认 |
| AB9 | 上线顺序 | P0 纯函数 + 回放 → P1 接入 runner（shadow 30 天）→ P2 标定 → P3 平仓 | 待确认 |
| AB10 | **同源去重（新增）** | `event_identity` 相同（A/B 指向同一事件）时，A 为唯一生效提案，B 降 `evidence_only`，防伪冲突 | 待确认 |
| AB11 | 裁决方法选型 | 选"集合交集"而非"优先级覆盖/加权证据"，理由见 §7.5 | 待确认 |
| AB12 | 冻结下平仓（新增） | 本期不适用；P3 启用后建议 **允许 close-only（仅平不开）**，冻结不等于禁止止损 | 待确认 |

---

## 2. 目标 / 非目标

**目标**

1. 给 A/B 两类事件一个**共同的分类、阈值、时间半径和裁决语言**。
2. 冲突（A 与 B 反向、或高 tier A 与高影响 B）时**安全收敛为双边禁开**，而不是互相抵消。
3. **重要事件（tier1）在低共识/高不确定时仍双拦**，但必须受时间半径与 tier 门约束。
4. 所有拦截可解释、可回放：每次裁决输出命中的规则、主导提案、到期时间。
5. 平仓保持关闭，但预留同一套契约，避免未来再造一套。

**非目标**

- 不新增 29 开仓权；不改 11/23 域；不改 50-NN 方向算法。
- 不重写 A 类推理链与 B 类新闻聚合，只在门禁层做统一裁决。
- 本期不做参数自适应优化（阈值/半衰期仍为先验，P2 回放标定）。

---

## 3. 术语与分类

### 3.1 两类事件

| 类 | 定义 | 时间形态 | 典型事件 |
|---|---|---|---|
| **A_calendar** | 有**预定公布时刻**的离散宏观事件 | 固定时刻 + 前后窗口（脉冲） | FOMC、CPI、NFP、PCE、PPI、零售、GDP、BOJ/ECB、拍卖 |
| **B_news** | **偶发**新闻/叙事冲击 | 无固定时刻，按发布时间 + 半衰期衰减 | 后量子/密码学安全、监管突变、战争/关税、巨头事故 |

### 3.2 重要度分级（跨类统一标尺 `tier`）

| tier | A 类映射 | B 类映射 | `block_both` 权限（v0.2） |
|---|---|---|---|
| `tier1` | FOMC、CPI、NFP、PCE | 系统性密码学风险 / importance≥85 且多源 | **允许**：A 在 `pre_event/hard_veto` 窗口内无 confidence 门槛；B 需 `strength≥0.75` |
| `tier2` | PPI、retail_sales、GDP、jobless_claims、ISM | importance 70–85 | **有条件**：A 需 `confidence≥0.55`；B 需 `strength≥0.75` |
| `tier3` | BOJ/ECB/auction、流动性事件 | importance 60–70（`MIN_IMPORTANCE=60`） | **禁止**：一律降 `tighten` |
| `none` | 未分类/低重要度 | importance<60 或单源低佐证 | 不产生动作 |

> 现有常量：`MIN_IMPORTANCE=60`、`MIN_CORROBORATION=0.815`（≥2 源）；单源 `corroboration=0.5`。B 类单源新闻强度约 0.1–0.2，天然过不了 0.75。

### 3.3 `event_identity`（AB10）

```
event_identity = event_uid（A 有 calendar event_id / B 有 event_id 时优先）
               否则 canonical_event_type + asset_bucket + period（如 cpi|crypto_l1l2|2026-11）
```

同一 `event_identity` 同时来自 A/B 时：**A 生效，B 降 `evidence_only`**（只进审计，不进 allowed 交集）。

---

## 4. 统一动作提案契约

### 4.1 数据结构

```python
@dataclass(frozen=True)
class EventActionProposal:
    proposal_id: str
    event_identity: str       # AB10 去重键
    event_class: str          # A_calendar | B_news
    tier: str                 # tier1 | tier2 | tier3 | none
    event_type: str           # cpi / nfp / fomc / cryptographic_risk ...
    asset_bucket: str         # crypto_l1l2 ... us_stock（必填，不做全市场外溢）
    action: str               # block_long | block_short | block_both | tighten | close | none
    strength: float           # 0-1，已含当前时刻的半衰期衰减
    confidence: float         # A: 推理置信度；B: 权重/佐证换算
    threshold_on: float       # 强度阈值（方向拦截用）
    threshold_close: float    # 平仓分档（默认 0.85，本期只影子）
    tighten_only: bool        # 证据不足/降级：只缩量、不拦方向、不平仓
    t0: datetime              # A=release_at；B=published_at
    half_life_h: float
    time_stop_h: float
    expires_at: datetime
    phase: str                # A: pre_event/hard_veto/release...；B: acute/residual
    regime: str               # policy_dominant | growth_dominant（预留）
    source_ref: str           # 审计锚点
    reason: str
```

### 4.2 方向 → 允许开仓集合

| 提案语义 | 允许开仓方向 | 备注 |
|---|---|---|
| `block_both` | `{}` | 双方都不许开 |
| `block_long` | `{short}` | 只拦多 |
| `block_short` | `{long}` | 只拦空 |
| 方向 `long`（B 利好） | `{long}` | 等价于禁止做空 |
| `tighten` / `tighten_only` | `{long, short}` | 方向不禁，`size_mult` 缩量 |
| `evidence_only`（AB10 降级） | 不参与交集 | 只审计 |
| 无动作 / `none` | `{long, short}` | — |

> A 的 `open_block=long` → `block_long`；`open_block=both` → `block_both`。
> B 的 `target.direction=long` → 允许 long；**不直接把 B 的强度当开仓票**。

---

## 5. 阈值体系（v0.2：重要度阈值 + 强度阈值）

### 5.1 阈值矩阵

| 动作 | A tier1 | A tier2 | A tier3 | B tier1 | B tier2 | B tier3 |
|---|---|---|---|---|---|---|
| `block_both` | **允许**（`pre_event/hard_veto` 窗口内，`expires_at` 前，无 confidence 门槛） | `confidence≥0.55` | 禁止→`tighten` | `strength≥0.75` | `strength≥0.75` | 禁止→`tighten` |
| `block_long/short` | `strength≥0.75` 且 `confidence≥0.55` | 同左 | 禁止 | `strength≥0.75` 且 `importance≥60` | 同左 | 禁止 |
| `tighten` | `0.55≤strength<0.75` 或 `tighten_only` | 同左 | 同左 | `0.55≤strength<0.75` 或单源降级 | 同左 | 同左 |
| `close`（影子） | `strength≥0.85` 且 `confidence≥0.55` | 同左 | 禁止 | `strength≥0.85` | 同左 | 禁止 |
| `conflict_freeze` | 交集为空且至少两条提案各自过阈 | — | — | — | — | — |

### 5.2 关键口径（回应评审 Major-1）

- **重要事件双拦的"阈值"是 tier，不是 confidence**：A tier1 在 `pre_event/hard_veto` 窗口内、`expires_at` 之前，即使 consensus 缺失、confidence 很低，也允许 `block_both`。这正是"市场共识不高、不确定性高、未过阈值，重要事件两边都要拦"。
- **方向拦截仍需强度阈值**：`strength≥0.75` 且 `confidence≥0.55`；tier1 若 confidence 不足则退回 `block_both`，不产生方向。
- **`hard_veto` 的阈值 0 被删除**：改为 tier1 的"重要度门 + 时间半径"；不再是"任意强度直接拦"。
- **tier3 永不 `block_both`**：避免低重要度事件冻结全市场（评审 Major-2）。
- `tighten` 的缩量先验：`TIGHTEN_SIZE_MULT=0.75`、`DEGRADED_SIZE_MULT=0.5`（P2 标定）。

---

## 6. 时间脉冲与时间半径（AB4）

### 6.1 统一时间字段

- `t0`：A = 公布时刻；B = 新闻首次发布时刻。
- `half_life_h`：`direction_strength.HALF_LIFE_BY_EVENT`（`crypto_specific=12h`、`macro_data=24h`、`monetary_policy=72h`；未知 24h）。
- `time_stop_h`：`TIME_STOP_H_BY_EVENT`（`macro_data=72h`、`geopolitical_conflict=72h`、`earnings=480h`；未知 120h）。
- **A 类 `expires_at = max(t0 + time_stop_h, repricing_end)`**；`repricing_end = t0 + RELEASE_MINUTES + REPRICING_HOURS`。pre_event 从窗口起点开始生效，但 `expires_at` 以事后半径为准。
- **B 类 `expires_at = t0 + time_stop_h`**。
- 到期即从裁决集合剔除（自动解除），无需人工。

### 6.2 A 类阶段与半径（现有先验）

| 事件 | pre_event | hard_veto | 事后 |
|---|---|---|---|
| CPI/PCE/NFP | T-24h | T-4h | release 60min → repricing 72h |
| PPI | T-12h | T-2h | 同上 |
| FOMC | T-72h | T-4h | 含 `press_conf` 30min；repricing 72h |
| 其他 | T-12h | T-2h | 默认 repricing 72h |

### 6.3 衰减

```
strength(t) = strength(t0) × 0.5 ^ max(0, (t - t0) / half_life_h)
```

裁决器每个 tick 先重算 `strength`，再与阈值比较；`strength < off` 的提案不参与方向限制，只保留审计。

---

## 7. 冲突裁决器 `EventArbiter`（AB5/AB6/AB7/AB10）

### 7.1 输入/输出

```python
def arbitrate(proposals: list[EventActionProposal], now: datetime,
              freeze_max_h: float = 24.0) -> dict:
    # {
    #   "open_block": {"mode": "none|both|long|short", "reason": "...", "expires_at": "..."},
    #   "size_mult": 0.0-1.0,
    #   "close": [ ... ],            # 本期影子，不执行
    #   "dominant": proposal_id,
    #   "rules_fired": ["R1","R2",...],
    #   "allowed": ["long","short"],
    #   "proposals": [ ... ],        # 审计快照（含 evidence_only / 过期）
    # }
```

### 7.2 算法（确定性、顺序无关）

1. **剔除过期**：`now >= expires_at` 或 `t0` 缺失 → 丢弃。
2. **同源去重（AB10）**：按 `event_identity` 分组；A 优先，B 降 `evidence_only`（不进交集）。
3. **重算强度**：按 §6.3 衰减；`strength < off` 的提案降 `none`（仅审计）。
4. **tier 门 + 阈值分类**：按 §5.1 映射为 `block_both/block_long/block_short/allow_long/allow_short/tighten`；tier3 的 `block_both` 强制降 `tighten`。
5. **求允许集合**：`allowed={long,short}`；对所有生效提案取交集。
6. **生成开仓封锁**：
   - `allowed=={long,short}` → `none`
   - `allowed=={}` → `both`，原因：
     - 单条 tier1 自身 `block_both` → `protected_both`
     - 多条互斥导致空集 → `conflict_freeze`
   - `allowed=={long}` → `short`；`allowed=={short}` → `long`
7. **冻结上限（AB5b）**：`conflict_freeze` 持续超过 `freeze_max_h` → 降级 `tighten`（`size_mult=0.5`）+ 告警 `arbiter_freeze_timeout`；`protected_both` 不受此限。
8. **缩量**：`size_mult = min(各 tighten 系数)`，默认 1.0；只缩不放。
9. **平仓（影子）**：仅当非 `conflict_freeze`、且存在 `strength≥threshold_close` 的逆向提案时生成 `close`；本期 `executor=shadow`。
10. **主导提案**：在"使 allowed 变小的提案"里按 `priority` 取最大，作为审计 `dominant`。

### 7.3 优先级（仅审计；tier 门已在 §5 生效）

```
A tier1 = 100 ｜ B tier1 = 90 ｜ A tier2 = 80 ｜ B tier2 = 60 ｜ A tier3 = 50 ｜ B tier3 = 40
```

> 交集保证"高 tier A 不能被 B 解除"；tier 门保证低 tier 不能 `block_both`。priority 只用于解释"谁主导"。

### 7.4 规则清单（可直接写单测）

| 规则 | 场景 | 结果 |
|---|---|---|
| R1 | A tier1 窗口内 `block_both`，B 任意 | `both`（B 不能解除） |
| R2 | A `block_long` + B 方向 `long` | {short}∩{long}=∅ → `both`（conflict_freeze） |
| R3 | A `block_long` + B 方向 `short` | {short}∩{short}={short} → `block_long`（同向，不是冲突） |
| R4 | A/B 同向（都利好 long） | {long}∩{long}={long} → `block_short` |
| R5 | A 低于阈值、B 高于阈值 | B 生效，A 只 tighten |
| R6 | A/B 都低于 `on` | `none`，只缩量 |
| R7 | B 单源 `strength<0.55` | `tighten`，不拦方向 |
| R8 | 提案已过 `expires_at` | 剔除，自动解除 |
| R9 | A/B 同 `event_identity` | A 生效，B `evidence_only` |
| R10 | tier3 提案试图 `block_both` | 强制 `tighten` |
| R11 | `conflict_freeze` 超过 `freeze_max_h` | 降 `tighten` + 告警 |

> R3 注：A `block_long` 允许 `{short}`，B 方向 `short` 允许 `{short}`，交集 `{short}` → `block_long`（同向，不是冲突）。原 v0.1 表格笔误已在 v0.2 修正。

### 7.5 方法选型（回应评审"框架锁定"）

| 方法 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| **允许集合交集** | 确定性、顺序无关、硬安全；重要事件不可被解除 | 可能过拦（已用 tier 门 + 冻结上限 + 去重缓解） | **采用** |
| 优先级覆盖 | 简单、可解释 | 高 tier 会整体覆盖低 tier，可能放行低 tier 强禁方向 | 不采用 |
| 加权证据求和 | 平滑、可融合 | 多低质量源可累加成高权重；无硬安全保证 | 不采用（仅作规模因子） |

---

## 8. 数据流与接线

```
A 类：MacroEventSource.evaluate_gate_view()
  → open_block(long/short/both) + direction signals + phase + release_at
  → event_arbiter_adapter.build_macro_proposals()
      · event_asset_matrix: macro_data / monetary_policy 逐桶 sign ∈ {-2,-1,0,+1,+2}
      · sensitivity=|sign|/2；负→拦多、正→拦空；低敏感/观察桶只 tighten
      · 仅 RISK_BUCKETS 产出开仓提案；12 桶影响写入 asset_impacts
  → proposal(class=A, event_identity=event_type|YYYY-MM|bucket, ...)

B 类：NewsEventSource.aggregate() → NewsTrack.targets
  → event_arbiter_adapter.build_news_proposals()
      · 逐桶（仅 RISK_BUCKETS）方向→拦相反侧；权重/重要度→tier
  → proposal(class=B, event_identity=..., ...)

                ↓
EventArbiter.arbitrate(proposals, now)   # 纯函数，按 asset_bucket 分桶
                ↓
EventGateRunner.update()
  → 写 VetoState:
      open_block: {mode, reason, class, tier, expires_at, rules_fired, by_bucket, decision_id}
      components.arbiter: {decision, proposals, asset_impacts, applied, killed, mode}
      components.arbiter.asset_impacts: 12 桶（前端事件推演看板数据）
                ↓
veto_reader.evaluate_symbol_veto()  # 支持 by_bucket；未列出的桶不拦
```

### 8.1 向后兼容

- `VetoState.schema_version` 升到 **1.4**；新增字段均可选，旧消费方按缺省处理。
- `open_block.mode` 语义不变（none/both/long/short），消费端无需改动。
- 未接裁决器时（P0 前）走旧路径，行为不变。

### 8.2 与现有模块的边界

- `macro_arbitration.py`：仍负责 **A 类内部多事件**选主导，输出给 `EventArbiter` 作为 A 类提案来源。
- `direction_strength.fuse()`：降级为"方向强度融合"，**不再承担跨类冲突裁决**；冲突裁决上移到 `EventArbiter`。
- `event_dominance_controller.py`：继续服务"宏观覆盖其他子系统"，不并入本裁决器。
- `pm_pre_event.py`：A 类无共识兜底，输出 `block_long/block_short/tighten`，作为 A 提案参与交集。

---

## 9. 平仓门禁（AB8 / AB12）

- 本期 **不启用**平仓；`event_veto_close.py` 保持 shadow。
- `EventArbiter` 可生成 `close` 提案用于回放/审计；`executor=shadow` 时只落 `components.arbiter.close_shadow`。
- 启用前置（沿用现有纪律）：S2 稳定 + veto 经济门禁通过（`n≥30`、命中≥55%、误拦≤45%、净收益>0；平仓档 `n≥10`），人工评审后才进 S3。
- **冻结语义**：`conflict_freeze` 只禁止"新开仓"，不等于禁止止损。P3 启用后建议允许 **close-only（仅平不开）**；本期不适用，作为 AB12 待确认。

---

## 10. 审计与可观测性

`VetoState` 新增 `components.arbiter`：

```json
{
  "allowed": ["short"],
  "open_block": {"mode": "long", "reason": "conflict_freeze", "tier": "tier1"},
  "size_mult": 0.6,
  "dominant": "A:us.cpi.2026-12",
  "rules_fired": ["R2", "R6"],
  "freeze_age_h": 3.2,
  "proposals": [
    {"id": "A:us.cpi", "identity": "cpi|crypto_l1l2|2026-11", "class": "A_calendar",
     "tier": "tier1", "action": "block_long", "strength": 0.82, "confidence": 0.71,
     "expires_at": "2026-12-10T14:30:00Z"},
    {"id": "B:crypto.abc", "identity": "cryptographic_risk|crypto_l1l2|2026-12", "class": "B_news",
     "tier": "tier1", "action": "allow_long", "strength": 0.78, "confidence": 0.66,
     "expires_at": "2026-12-06T02:00:00Z"}
  ]
}
```

监控指标：`arbiter_conflict_freeze_count`、`arbiter_freeze_timeout_count`、`blocks_by_class`、`blocks_by_tier`、`expired_proposals`、`evidence_only_dedup_count`。

**append-only 标签**：`29/runtime/event_arbiter_decisions.jsonl`，每 tick/每桶一行，字段含
`audit_id / decision_id / bucket / mode / reason / class / tier / expires_at / rules_fired / dominant / asset_impacts / applied / killed / error`；
`decision_id` 通过 22 的 `reason` 字符串透出，便于与成交/拦截事件对齐。`asset_impacts` 为 12 桶影响（`direction/sensitivity/block_side/blockable`），供前端事件推演看板按资产分类展示。

**P1 护栏（live）**：
- `EVENT_ARBITER_MODE=off|shadow|live`（默认 `shadow`）；
- `EVENT_ARBITER_ALLOW_LIVE=1` 才允许 live，否则自动降回 shadow（`live_blocked_by_flag`）；
- `EVENT_ARBITER_KILL=1` 一键回退 legacy（`killed`）；
- arbiter 异常 → 回退 legacy（`arbiter_error`，FAIL-OPEN）；
- 只替换 `open_block`；`close` 与 `size_mult` 不生效（仅审计）。

---

## 11. 实施分期与验收（v0.2：量化）

### 11.1 指标与 ground truth（P1 前预注册）

- **ground truth**：被拦方向在事件后持有窗口内的**异常收益**（A：至 `repricing_end`；B：`2×half_life`）。若被拦方向本可盈利 → `false_block`。
- 指标定义：
  - `false_block_rate = false_block / blocked_actions`
  - `conflict_freeze_rate = freeze_ticks / active_ticks`
  - `net_benefit = 拦截避免的损失 − 拦截错过的收益 − 成本`
- 样本要求：A 每类事件 `n≥30`；B 每类 `n≥50`；平仓档 `n≥10`。
- 通过线：`false_block_rate ≤ 45%`、`net_benefit > 0`、`conflict_freeze_rate ≤ 10%`；任一不达标 → 不进 P1 live。

### 11.2 分期

| 阶段 | 内容 | 验收 |
|---|---|---|
| **P0** | `event_arbiter.py` 契约 + 交集 + R1–R11；单测覆盖衰减/过期/tier 门/去重/冻结上限 | 单测全绿；回放可解释；生产零变化 |
| **P1** | runner 接入：A/B 逐桶提案 → 裁决 → `by_bucket` + `asset_impacts` + append-only 标签；`shadow` 默认，`live` 需 `ALLOW_LIVE`，`KILL` 可回退 | 标签完整率 100%；22 `decision_id` 可关联；分桶无外溢；shadow 对比清单 |
| **P1.5** | 前端事件推演看板：按资产族展示 12 桶 `asset_impacts`（方向/敏感度/拦哪侧/A-B 来源/时间半径/decision_id/冲突） | 看板与后端逐桶一致；可人工监督合理性 |
| **P2** | 标定阈值/窗口/半衰期（回放网格） | 分事件阈值表替换先验 |
| **P3** | 平仓（含 close-only 决策） | 经济门禁通过 + 单账户小流量 |

---

## 12. 风险与未决问题

1. **交集过严**：A tier1 `block_both` 会吞掉 B 的所有方向。当前口径：安全优先，不允许 B 解除；用 `protected_both` 标注。
2. **B 单源强度天然低**：多数 B 新闻到不了 0.75，裁决器介入少；需回放确认是否符合预期。
3. **时间半径先验未标定**：A 窗口、B 半衰期均为先验，P2 必须用 CAR/事件研究校准。
4. **PM 覆盖有限**：当前 CPI/FOMC 可用，PPI/PCE/NFP 多无市场；A 无共识兜底仍以分类规则为主。
5. **regime 未纳入裁决**：`growth_dominant` 下增长类方向应取反；本版仅预留 `regime` 字段，P2 处理。
6. **同源识别依赖数据**：`event_identity` 的准确性取决于 A 的 calendar id 与 B 的 event_id；缺失时用三元组兜底，仍有误去重风险。
7. **冻结时长与重要事件半径冲突**：conflict_freeze 上限 24h 可能短于 FOMC 72h；本版只对"跨类冲突"设上限，单类保护按 `expires_at`。

---

## 13. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-05 | 首版：A/B 分类、统一提案、阈值去 0、时间半径、交集裁决、平仓门禁 |
| v0.2 | 2026-12-05 | 按评审修订：①block_both 改为 tier/重要度阈值（tier1 低共识仍双拦）；②tier3 禁止 block_both；③新增 event_identity 同源去重；④conflict_freeze 24h 上限；⑤新增量化验收与 ground truth；⑥补方法选型对比；⑦明确 D5 为替代；⑧修正 R3 笔误与头部链接；⑨tighten_only/degraded 映射；⑩A expires_at 显式公式 |
| v0.3 | 2026-12-05 | P1 后端落地：①A 类接入 event_asset_matrix（macro_data/monetary_policy）逐桶差异化，敏感度=|sign|/2；②仅 RISK_BUCKETS 拦开仓，观察桶只观察；③VetoState 1.4 支持 by_bucket，22 分桶消费禁止外溢；④append-only 标签 + decision_id 透出 22；⑤live 护栏 MODE/ALLOW_LIVE/KILL/异常 FAIL-OPEN；⑥输出 asset_impacts 供前端看板 |
