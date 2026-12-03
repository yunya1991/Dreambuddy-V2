# FIXLIST · 矛盾交叉链路退化：head_multipliers 被 MoE 丢弃 / cycle_phase 恒 neutral（2026-12-02）

## 0. 背景

用户报告 AMD/NEAR 两笔决策 `cross_validation` 处于 `degraded_mode=no_reliable_link`，要求：
1. 矛盾交叉链路两条链（矛盾 transformer A_dim / 因果链 Granger）是否正常；
2. 交叉是否生效；
3. 调查云端链路。

本清单是「方案 1 深查根因」的产出：确认 `cycle_phase` 是否恒 neutral、CVG `head_multipliers` 是否真传到 forecast、并评估 `aggregate_attention`。**本阶段仅排查，未修改任何代码。**

---

## 1. 三链 verdict（先给结论）

| 链路 | 状态 | 证据 |
| --- | --- | --- |
| 因果链 Granger（G_dim） | ✅ 正常 | `g_dim_status`: ok 7546 / no_significant 7428（16 天，见 §3），0 条数据故障态；α=0.05 下 ~48% 不显著为统计正常 |
| 矛盾 transformer A_dim | ⚠️ 运行中但信号退化 | `attention_shadow.available` 15308/15308 = True（cross_attn 在跑）；但 `dim_strengths` 在 15308 条里**恒为 `(0.375, 0.375, 0.25)`**，std≈1e-8，无判别力 |
| 交叉 CVG（confidence_mult / shift） | ✅ 结构正常 | `no_reliable_link` 669/15308 是单链不可信时正确 FAIL-OPEN，非故障；gate 分歧期正确产出非均匀 `head_adjustment`（2196 条） |

**核心退化**：A_dim 的 `dim_strengths` 2 天内从未变化 → A_dim 退化为常量，交叉验证的「现在」侧失去判别力。根因见 §2。

---

## 2. 根因（含 5-Why）

### 根因 3（P0 · 已确认 + 修复已验证）：`_MoEDriftNet.forward` 丢弃 `head_multipliers`

**5-Why：**

1. **Why `dim_strengths` 恒为 `(0.375, 0.375, 0.25)`？**
   因为 `aggregate_attention` 对每 head 的 softmax 权重求和；softmax 每行和恒为 1，无 per-head 缩放时每 head strength=1.0，按 3+3+2 维映射归一化即得 head 数先验 `(0.375, 0.375, 0.25)`。要打破均匀，必须靠 `head_multipliers`（gate 分歧期产出）缩放各 head 权重。

2. **Why `head_multipliers` 没打破均匀？**
   运行时 cross_attn 收到的 `head_multipliers` 恒为 None → [cross_attention.py L160](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/23-四层闭环自进化交易架构/dreambuddy_evolution/core/cross_attention.py#L160) `if head_multipliers is not None` 不成立 → FAIL-OPEN，权重不缩放。

3. **Why cross_attn 收到 None？**
   模型实际使用 `_MoEDriftNet`（云端探测确认 `drift_net=_MoEDriftNet, n_experts=3`），其 forward 调用 expert 时**未透传 `head_multipliers`**：
   [neural_sde_model.py L524-526](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/23-四层闭环自进化交易架构/dreambuddy_evolution/core/neural_sde_model.py#L524-L526)
   ```python
   for expert in self.experts:
       d = expert(t, y, log_sig, None, transition, exogenous, exogenous_factors)
       #                                                  ↑ 第8参 head_multipliers 未传 → expert 内默认 None
   ```
   `_MoEDriftNet.forward` 签名 L502 接收了 `head_multipliers`，但循环里只传了 7 个位置参，第 8 参被整层丢弃。

4. **Why 静态追链没发现？**
   从 pipeline L978 → `_agi_enhance` → `reason` → `sde_solver.neural_sde_forecast` L186-189 → `model.forecast` → `forecast_torchsde/euler` 设置 `_current_head_multipliers` → `f(t,y)` L893 → `drift_net.forward` L502 **全程都正确接收**；断点只在 `_MoEDriftNet.forward` → expert 这最后一跳。非 MoE 路径（`_PathSignatureDriftNet` 直用）无此 bug。

5. **Why 没被测试/监控抓到？**
   `aggregate_attention` 无 mult 时返回 head 数先验（一个合法的非零分布），`available=True`，不报错；监控只看 available，不看「是否随分歧变化」。且该退化不抛异常，静默 FAIL-OPEN。

**影响面**：16 天内 gate 产出 2196 条非均匀 `head_adjustment`（如 `{0:1.06, 2:1.06, 4:1.06, 1:0.96, 5:0.96, 7:0.96}`），全部被丢弃，A_dim 从未响应分歧 → 交叉验证的「现在 vs 过去」比对中 A_dim 侧恒为技术面（head 数先验 argmax=technical），实质上只剩 G_dim 单侧在工作。

### 根因 1（P1 · 已确认）：`cycle_phase` 恒 neutral

- 云端 19-DAL `mm_metrics`：`fomc_calendar`/`cpi`/`nfp`/`fomc_decision` 行数均为 0。
- → `ExogenousDataBridge.get_next_fomc()/get_last_fomc()` 返回 None。
- → `EventWindowTracker.get_context()` 落到 `else: 无 FOMC 信息 → 保持 neutral`。
- 端到端探测实锤：`next_fomc=None, last_fomc=None, cycle_phase=neutral`。
- 影响：Phase5 `ImpactMultiplier` 按 cycle_phase 缩放因子矩阵，恒 neutral → 缩放恒 1.0（不影响 K/V 值，但 cycle_phase 语义完全失效）。这是与根因 3 独立的另一处「该变的没变」。

### 根因 2：head_multipliers 静态传参链通畅（已排除，非缺陷）

L978 读 → L1490 写（跨 cycle 持久化在 `self._last_head_multipliers`）→ forecast → `_current_head_multipliers` → `f(t,y)` → `drift_net.forward` 均正确。唯一断点是 MoE expert 调用（根因 3）。

### §2.1 补充（2026-12-03 落地期取证）：#2 的真实根因是「三重拦截」，不是「采集器缺失」

1. **第一重 · DUPLICATE_DETECTED**：`storage/cache.py` macro stable_id = `sub_category:metrics['date']`，而 fomc_calendar 的 metrics 只放 `timestamp` 未放 `date` → 53 条会议 stable_id 全为 `fomc_calendar:`，同 dedupe_key（线上 key=`61345465224a...`，本地红测精确复现同 key）。
2. **第二重 · TIMESTAMP_FRESHNESS**：collector 故意把 `rec.timestamp` 设为决议日（供 dal_sink 按决议日 upsert），2021 年历史会议必然超过 48h 阈值；日历数据的 timestamp 是事件日期而非采集时间，freshness 语义不适用。20 域 Silver QualityGate 复用 18 `QualityChecker`，改一处即作用于真正拦截点。
3. **第三重 · Silver DF 压扁**：过了 Gate 后 `DataCleaningPipeline.clean` 把 53 行压成 1 行全 NaN（timestamp=1970），`cleaned_df_to_records` 重建出 `{'asset': ''}` 废记录（即 PG 里那条 1969 脏数据的来源）。Silver DF 模型面向数值型/OHLCV 指标，无法承载多行独立事件的日历数据 → dispatcher 对 `CALENDAR_SUB_CATEGORIES` 绕过 Silver 链，原始 records 直接落 PG，backfill（通用数值映射）→ sqlite。

落地期日志证据（修复前每天重复）：`[Silver硬门禁] QualityGate未通过, 拦截Bronze数据: source=cme category=macro issues=[('DUPLICATE_DETECTED', '同批次发现 53 条重复...'), ('TIMESTAMP_FRESHNESS', '最老记录距当前 2133 days...')]`。

---

## 3. 复现证据（云端，2026-12-02）

### 3.1 chain_events 全量统计（2026-11-17 → 2026-12-02，16 个文件）

```
TOTAL pipeline.cross_validation 记录: 15308
head_adjustment 空 {}:                    13112
head_adjustment 非空(非均匀, 含 !=1.0):     2196   ← gate 确实在分歧期产出了非均匀 mult
attention_shadow.available True/False:    15308 / 0   ← cross_attn 全程在跑
distinct dim_strengths 元组:                 1        ← 15308 条全部相同！
  15308 × (fundamental=0.375, macro=0.25, technical=0.375)
degraded_mode: None 7687 / attention_only 6348 / both_none 604 / no_reliable_link 669
g_dim_status: ok 7546 / no_significant_granger 7428 / None 334
```

非均匀 `head_adjustment` 样本（与 dim_strengths 对照）：
```
ha = {'0':1.06,'2':1.06,'4':1.06,'1':0.96,'5':0.96,'7':0.96}
dim_strengths = {technical:0.375, fundamental:0.375, macro:0.25}   ← 仍是先验，mult 未生效
```

### 3.2 模型属性探测（生产 ckpt `data/neural_sde_v1.pt`）

```
loaded=True  is_activated=True
use_cross_attention=True  cross_attn_heads=8  exogenous_factor_dim=36
drift_net=_MoEDriftNet  n_experts=3
  expert 0/1/2 cross_attn n_heads=8, factor_head_mask=None
torchsde_available=True
gate _dimensions len=8: ['C1','C2','C3','C4','C6','C7','C8','news']
head_adjustment_to_array len=8: [1.06 0.96 1.06 1. 1.06 0.96 1. 0.96]
```
→ gate 数组长度 8 = 模型 n_heads 8，**长度匹配，排除「长度错配 FAIL-OPEN」假说**。

### 3.3 对照实验（同一份 ckpt，决定性）

| 调用路径 | head_multipliers | dim_strengths | 逐 head 和 |
| --- | --- | --- | --- |
| 直接 `expert.cross_attn(q,k,v)` | 无 | `(0.375, 0.375, 0.25)` | 全 1.0 |
| 直接 `expert.cross_attn(..., mult8)` | mult8 | **`(0.357, 0.395, 0.248)`** | 1.06/0.96/… |
| `drift_net.forward(..., mult8)` 真实路径 | mult8 | `(0.375, 0.375, 0.25)` ❌ | 全 1.0 |
| monkeypatch 修复后 `drift_net.forward(..., mult8)` | mult8 | **`(0.357, 0.395, 0.248)`** ✅ | 1.06/0.96/… |

→ cross_attn 本身正常；mult 只在 MoE forward → expert 这一跳丢失；补传后即恢复。

---

## 4. 修复清单

| # | 问题 | 根因 | 修复动作 | 验收标准 | 状态 |
| --- | --- | --- | --- | --- | --- |
| 1 | A_dim `dim_strengths` 恒为 head 数先验，gate 分歧 mult 全被丢弃 | `_MoEDriftNet.forward` L525 调用 expert 未透传 `head_multipliers`（第 8 参默认 None） | L525 expert 调用追加 `head_multipliers=head_multipliers`；补单测断言 MoE forward 后 expert 权重随 mult 变化 | 分歧期 chain_events 中 `dim_strengths` 出现 `!=(0.375,0.375,0.25)` 的记录；`head_adjustment` 非空时 `a_strength_attention` 随 mult 波动 | [x] `1a1232ba4c` |
| 2 | `cycle_phase` 恒 neutral | 采集器存在且每天执行，但 53 条 FOMC 会议被三重拦截（详见 §2.1 补充）：①metrics 缺 date → macro stable_id 退化为常量，53 条同 dedupe_key 误判 DUPLICATE；②rec.timestamp=决议日（含 2021 历史），freshness 阈值 2 天误判；③过了 Gate 后 Silver DF 转换把 53 行压成 1 行 NaN，重建出 `{'asset':''}` 废记录 | 三环修复：collector 补 `metrics.date/meeting_date`；`QualityChecker` 对 `CALENDAR_SUB_CATEGORIES` 豁免 freshness（20 域 QualityGate 复用同一 Checker，拦截点同步生效）；dispatcher 对日历类绕过 Silver 清洗链直接落库。backfill 通用数值映射天然匹配契约，无需改 | PG records 53 条 → backfill → sqlite mm_metrics 53 条；端到端 `next_fomc=2026-12-09`、`cycle_phase=expectation_jump`、`in_fomc_cycle=True` | [x] `9094753162` + `0d734dbb21` |
| 3 | `aggregate_attention` 共识期退化为 head 数先验，A_dim 不反映真实注意力焦点 | 按 head 求和 softmax（每行和恒 1），无 mult 时 strength 恒等于 head 数 | 评估改用因子级聚合（如 per-dim 取跨 head 最大权重、或对因子权重而非 head 求和）；先加 shadow 字段对比，不擅自改生产 | 共识期 `A_dim` 仍有判别力（随真实注意力分布变化），而非恒 technical | [!] blocked · 待用户拍板 |
| 4 | MoE 下全局 `_LAST_ATTN_WEIGHTS` 被最后一个 expert 覆盖 | 3 个 expert 循环都调 `record_last_attn_weights`，后者覆盖前者，shadow 只看到 expert 2 | 聚合各 expert 权重（加权平均）或固定取 router top-1 expert；至少记录 `which_expert` 便于诊断 | shadow 权重代表 MoE 实际路由结果，而非固定最后一个 expert | [-] 待用户拍板聚合策略 |
| 5 | `a_dim_identifier` 偶为 None | `compute_a_dim_shadow` 把已是 3 维标签的 `c_dimension`（如 'fundamental'）传给只认 C1/C2 子维度的 `c_dim_to_three` | `c_dim_to_three` 对 `THREE_DIMS` 成员原样直通，其余仍按 C 子维度映射 | `a_dim_identifier` 不再因口径不一致返回 None | [x] `4f7a5f8e2f` |

> 状态图例：`[ ]` 待办 / `[~]` 进行中 / `[x]` 完成 / `[-]` 暂缓 / `[!]` 阻塞待裁决

---

## 5. 红测建议（修复 #1 前先写 RED）

在 `23-.../tests/` 新增 `test_moe_head_multipliers_forwarded.py`：

```python
def test_moe_drift_forwards_head_multipliers_to_experts():
    """RED: _MoEDriftNet.forward 必须把 head_multipliers 透传给每个 expert。
    修复前：expert.last_attn_weights 逐 head 和恒为 1.0（mult 被丢）；
    修复后：逐 head 和 == mult 值。"""
    model = NeuralSDEModel(device="cpu"); model.load(CKPT)
    dn = model.drift_net
    mult8 = torch.tensor([1.06,0.96,1.06,1.0,1.06,0.96,1.0,0.96])
    dn(t, y, log_sig, None, transition, None, exogenous_factors, head_multipliers=mult8)
    for expert in dn.experts:
        sums = expert.cross_attn.last_attn_weights.sum(dim=-1).ravel()
        # 每个 head 的和应等于对应 mult（softmax 行和 × mult）
        assert torch.allclose(sums[:8], mult8, atol=1e-5), "head_multipliers not forwarded to expert"
```

配套断言：`aggregate_attention` 在 mult 下 `dim_strengths != (0.375,0.375,0.25)`。

---

## 6. 执行记录

| 日期 | 动作 | 结果 |
| --- | --- | --- |
| 2026-12-02 | 云端 chain_events 全量统计（15308 条） | 确认 2196 条非均匀 mult 但 dim_strengths 恒 1 种 |
| 2026-12-02 | 云端模型属性探测 | 确认 MoE + n_heads=8 + 长度匹配，排除长度错配假说 |
| 2026-12-02 | 云端对照实验 + monkeypatch 修复验证 | 实锤根因 3，验证一行修复有效 |
| 2026-12-02 | 落 FIXLIST | 本文档 |
| 2026-12-03 | #1 落地：RED（per-head sums 全 1.0）→ 修复 → GREEN 3/3 → 回归 152 通过（1 失败 stash 验证为预存）→ `1a1232ba4c` → 云端 pull + 重启 entry23 | 云端真实 MoE 路径验证 PASS：per-head sums=`[1.06,0.96,...]`，dim_strengths=`(0.357,0.395,0.248)`；服务 active 无错误日志 |
| 2026-12-03 | #2 落地期取证 | 发现真实根因是三重拦截（见 §2.1），采集器本身正常（手动 `_fetch_fomc_calendar()` 抓到 53 个会议日） |
| 2026-12-03 | #2 修复①②：`9094753162`（collector metrics.date + QualityChecker 日历 freshness 豁免） | 红测复现线上同 dedupe key；23 测试全绿；18 回归 722 通过（2 失败均预存） |
| 2026-12-03 | #2 修复③：`0d734dbb21`（dispatcher 日历绕过 Silver） | 红测「53→1 压扁」复现 + 非日历仍走 Silver 对照；回归 724 通过 |
| 2026-12-03 | #2 云端端到端验证 | `dc.fetch` 返回完整 53 条 → PostgresSink 写 53 行 → backfill → sqlite mm_metrics 53 行 → 23 bridge `next_fomc=2026-12-09 / cycle_phase=expectation_jump / in_fomc_cycle=True` ✅ |
| 2026-12-03 | #5 落地：`4f7a5f8e2f`（c_dim_to_three 3 维标签直通） | 红测 `None=='fundamental'` → GREEN 4/4 |
| 2026-12-03 | #3 shadow 对比落地：`6ac4471875`（FACTOR_INDEX_TO_3 + aggregate_attention_factor_level + factor_level 侧车块） | 红测「共识期 head-sum 恒先验 technical vs factor_level 判别 macro」→ GREEN 7/7；23 域 0 新增回归（4 预存失败 stash 验证无关）；不切生产 `_a_dim` |
| 2026-12-03 | #4 Phase A 对照验证落地：`6ac4471875`（MoE 多 expert/router 缓存 + aggregate_moe_policy_compare + _MoEDriftNet instrument） | 红测「top1≠last_expert 证明对照有意义 + router 分布统计」→ GREEN 8/8（含真实 MoE forward 集成）；`_LAST_ATTN_WEIGHTS` 生产语义不变 |
| 2026-12-03 | 云端部署 + 运行时复核 | 云端 HEAD 对齐 `6ac447187`，entry23 重启 active 0 错误；首周期后 chain_events 出现 `factor_level`/`moe_policy_compare` 各 10 条且内容真实（非空/非 error） |
| 2026-12-03 | 早期信号（10 条小样本） | factor_level 与 identifier 一致 10/10、head-sum 与 identifier 一致 0/10（生产 head-sum 在共识期卡死先验 `(0.375,0.375,0.25)` A_dim 恒 technical）；router 全均匀（共识期），#4 三策略未分化，待分歧期样本 |
| 2026-12-03 | 数据回填回放落地：`scripts/replay_shadow_backtest.py` + `tests/test_replay_shadow_backtest.py`（summarize_samples 4 测试）+ `_policy_agg` 增 factor_level 口径 | 生产 ckpt 只读回放 500 窗口（19s），逐窗 forecast 收割 shadow |
| 2026-12-03 | 回放结论 #3 | head-sum 实证退化：`technical=0.375 ≡ fundamental=0.375`（并列），A_dim 仅在二者间浮点抖动（technical 269/fundamental 231），macro(0.25) 从不胜出，跨样本 strength std=**0.0**；factor_level 呈真实结构 technical≈0.278 / fundamental≈0.473 / macro≈0.249，跨样本 std=0.0142。**factor_level 严格优于 head-sum** |
| 2026-12-03 | 回放结论 #4 | `moe_routing=hard` → router one-hot → `weighted_avg ≡ router_top1`（factor_level L1=**0.000000**）；「加权平均 vs top1」在 hard routing 下**等价**，应选语义正确的 router_top1。`last_expert` 固定取 expert[N-1]，与真实路由无关，属结构性错误 |
| 2026-12-03 | 二次确认 A（补 transition） | 生产 ckpt `use_transition=False, n_transition=0` → transition 本非模型输入。实验 `--transition none/prefix/full` 三档结果**完全一致**（head/fl std、adim、moe 全等），证明 transition 对 router 是 no-op；回放不加 transition 才是**忠实于生产** |
| 2026-12-03 | 二次确认 B（扩窗口 500→1000→2000） | 结论稳定：head_sum `std_max` 三档均 **0.0**、A_dim technical/fundamental ≈ 50/50（963/1037 @2000，纯并列抖动）；factor_level 恒 fundamental 100%、std 0.0142→0.0148。**#3 结论在 2000 窗口下不变** |
| 2026-12-03 | 新发现（router 塌缩） | 2000/2000 窗口 `top1_idx=1`（regime 覆盖 bull/chop/bear 仍恒选 expert1）→ 生产 router 未随 regime 分化，MoE 实为单专家(expert1)，expert0/2 从不路由。属独立问题（不在本 FIXLIST 修复范围），#4 的 `last_expert`(expert2) 恒为非路由专家 |

---

## 7. 下一步（待用户确认）

1. ~~是否按 #1 落地修复~~ 已完成。~~#3/#4 待拍板~~ 已通过**数据回填回放**补齐证据（500 窗口，commit 见执行记录），**生产裁决路径未动**。回放结论与建议：
   - **#3 建议切换**：head-sum 已实证退化（`technical=fundamental=0.375` 并列、A_dim 浮点抖动、macro 从不胜出、跨样本 std=0），无判别力；factor_level 呈真实结构（fundamental≈0.473 主导，跨样本 std=0.0142）。建议把 pipeline `_a_dim` 来源从 head-sum 切到 `factor_level`。切换为小改（pipeline L1366 附近按 `attention_shadow.factor_level` 取值），待用户确认后 RED→GREEN。
   - **#4 建议改用 router_top1**：`moe_routing=hard` 下 router one-hot，`weighted_avg ≡ router_top1`（等价，无需二选一），故「last_expert vs 加权平均 vs top1」实际归结为「last_expert vs router_top1」。`last_expert` 固定取 expert[N-1] 与真实路由无关，属结构性错误；应改为 `router_top1`（== weighted_avg）。
   - **二次确认结论**：①`use_transition=False` 已证 transition 为 no-op（三档 A/B 完全一致），回放忠实；②扩到 2000 窗口 #3/#4 结论不变；③**新发现 router 塌缩**（2000/2000 恒选 expert1，不随 regime 分化）——独立问题，建议单独立项，#4 修复不受其影响（改 router_top1 后读到的仍是唯一被路由的 expert1，语义正确）。
   - **#4 当前实际影响（如实）**：三 expert 的 factor_level A_dim 均=fundamental，故切 router_top1 不改变 A_dim 标签；但强度向量在约 2–5% 窗口存在实质分歧（L1>0.05 占 4.6%，>0.2 占 0.8%，max 0.31），这些窗口下 last_expert 读到的是错误专家的强度。属**潜在正确性问题**（当前影响小，专家分歧时会放大）。
2. **线上观察项**（无需操作，复核口径）：
   - `attention_shadow.factor_level` 与 `attention_shadow.moe_policy_compare` 应持续出现于 chain_events 的 `data.cross_validation` 下；若 `available=false` 突增需排查。
   - 回放脚本可随时复跑（只读、不改生产）：`python3 -m dreambuddy_evolution.scripts.replay_shadow_backtest --step 12 --n-paths 10`；输出 `samples.jsonl + report.json`。
   - datacenter-scheduler 每 24h 自动采集 fomc_calendar（日志不应再出现 `source=cme` 的 Silver 拦截）；`datacenter-backfill.timer` 每小时自动把 PG 增量搬到 sqlite，无需人工干预。
   - PG 里那条 1969 脏记录（`sub_category=fomc_calendar, metrics={"asset":""}`）为修复前 Silver 废产物，backfill 对其跳过（无数值字段），无害保留；如需整洁可另行清理。
3. 其余 7 个恒零外生因子（cpi/ppi/nfp_surprise、cut_prob、fomc_rate_change、dxy、spx）的数据链路补全属另一独立工作项，不在本 FIXLIST 范围。

---

## 8. 独立立项：MoE router 塌缩（回放二次确认发现，2026-12-03）

**症状**：回放 2000 窗口，`router_top1` 恒为 expert1（regime 覆盖 bull/chop/bear 仍不变）；MoE 实为单专家，expert0/expert2 从不被路由。

**根因证据（从生产 ckpt 提取 router 实测）**：
- router 结构：`Linear(3,64) → Tanh → Linear(64,3)`（n_transition=0，输入仅 regime one-hot 3 维）。
- 各 regime logits 几乎相同且组内三值并列：
  - regime0 `[-0.2622, -0.2616, -0.2631]`
  - regime1 `[0.0093, 0.0110, 0.0086]`
  - regime2 `[0.0634, 0.0642, 0.0608]`
- softmax ≈ `[0.333, 0.333, 0.333]` → **router 未特化（近乎均匀）**。
- 真实 forward 路由权重三 regime 均 `[0,1,0]`（hard argmax）。
- **机理**：`routing="hard"` 对近乎并列的 logits 取 argmax，把 expert1 那 ~0.0008 的恒定微弱优势放大为 one-hot → 恒选 expert1。hard 路由**掩盖**了 router 平坦的事实。

**结论**：MoE 当前**不名副其实**——router 未学到 regime 分化，hard argmax 在平 logits 上做确定性但任意的 tie-break。

**影响**：
- #4 的 `router_top1` 与 `last_expert` 的差异被此塌缩"压平"（expert 间 A_dim 一致、仅约 2–5% 窗口强度分歧）。**router 未修好前，#4 切换的实际收益有限**。
- 反向：若改 soft routing，近乎均匀的 router 会≈三等分混合三 expert——这才是模型当前真实意图，比 hard 单点更稳。

**候选方案（择一或组合，需评估后定）**：
1. `routing="soft"`：让平 router 产出的≈均匀权重真正混合专家（最小改动，先看效果）。
2. 重训 router：加 load-balancing/aux 路由损失 + 更长训练，使其真正按 regime 特化。
3. 增强 router 输入：当前仅 3 维 one-hot（transition 未启用）→ 可引入 regime 概率/波动率/transition 等特征。

**状态**：诊断 + soft 评估已完成；**用户拍板路线①（推理层切 soft）并已落地**。生产 ckpt 文件 `use_transition=False`、`routing=hard` 保持不变（推理层覆盖，不重训、不改 ckpt）。

**Phase B 评估结果（soft vs hard，只读回放，推理层 `--routing` 覆盖，不改 ckpt）**：

| 采样 | hard MAE(mean/median) | soft MAE(mean/median) | 改善 | router max_w(soft) |
| --- | --- | --- | --- | --- |
| step12 (500 窗) | 324.18 / 224.96 | 294.36 / 206.64 | ↓9.2% / ↓8.1% | 0.334（≈三等分） |
| step6 (1000 窗) | 333.52 / 236.41 | 310.28 / 218.79 | ↓7.0% / ↓7.4% | 0.334 |

**结论**：near-uniform 的 router 用 **soft 混合三专家，预测 MAE 稳定改善约 7–9%**；hard argmax(expert1) 的单点选择在伤害预测。soft 让"MoE"名副其实。

**待用户拍板（三种路线）**：
1. **推理层切 soft**（最小改动、无需重训，立即 +7~9% MAE）：加载 ckpt 后覆盖 `drift_net.routing="soft"`（配开关可回滚）。
2. **重训 router**：加 load-balancing/aux 路由损失 + 更长训练，令其按 regime 真正特化（成本高，上限更高）。
3. **增强 router 输入**：引入 regime 概率/波动率/transition，需随重训生效。

**落地实现（2026-12-03，路线①）**：
- `SDESolver._apply_moe_soft_routing_override()`：`load()` 后把 `drift_net.routing` 覆盖为 `"soft"`（ckpt 训练态 `hard` 经 `load()` 重建会保留 hard，故必须在加载后覆盖）。
- 开关 `enable_moe_soft_routing`（`agi_config.py` 默认 True）；回滚 `ENABLE_MOE_SOFT_ROUTING=0`。
- 单测 `test_sde_solver.py::TestMoeSoftRoutingOverride`（启用覆盖/禁用保持/无 MoE no-op）；生产 ckpt 实测 覆盖前 hard → 覆盖后 soft。
- 仅推理层生效，ckpt 与训练口径不变；后续如走路线②③再重训。

**观测能力 1+3（2026-12-03，路线②③前置，不重训、不改生产预测）**：
- **能力1 `BTCRegimeDetector.detect_proba(closes, kind)`**：导出 HMM soft regime 概率（`smoothed` 含未来信息用于离线/训练；`filtered` 无前视用于实盘），列按 bull/chop/bear 重排，与 `detect()` 共用拟合；FAIL-OPEN 用硬标签 one-hot。真实 BTC 1h（6072点）实测：argmax 与 `detect()` 100% 一致、行和=1、分布 bull1573/chop3159/bear1340。
- **能力3 `attention_shadow.aggregate_router_utilization(router_rows)`**：聚合多轮 router 权重 → `mean_weight / top1_usage_rate / dead_experts / near_deterministic_rate / max_w_mean / entropy_mean`，把"恒选同一 expert"量化成可告警指标（本次塌缩本可当场抓到）；已接线到回放 `report.moe.router_utilization`。
- 传统金融口径：HMM 软概率 + 转移矩阵即 Hamilton 式概率门控，是路线③ 的地基；filtered 概率避免标签前视。
- 单测：`test_btc_regime_detector.py::TestDetectProba`、`test_attention_shadow.py::TestRouterUtilization`。

**OOS 对赌评测台（2026-12-03，`scripts/oos_router_ab.py`）**：
- 用法：`python3 -m dreambuddy_evolution.scripts.oos_router_ab --arms hard,soft`（可 `--ckpt` 换模型、后续扩展重训 arm）。在最后 30% 测试段 walk-forward，指标含 MAE + 方向策略 **夏普/最大回撤/换手/胜率/累计收益**。
- 口径：arm 间共享同一数据/参数，用于相对比较（因子 z-score 与 HMM 参数全样本估计，对各 arm 一致）。
- 基线（生产 ckpt，测试段 150 origins，n_paths=200，horizon=20，step=12）：

| arm | MAE mean | Sharpe/step | 累计收益 | 最大回撤 | 换手 | 胜率 |
| --- | --- | --- | --- | --- | --- | --- |
| hard | 535.10 | 2.043 | 33.70% | -4.13% | 0.268 | 56.7% |
| soft | 510.02 | 2.084 | 34.49% | -4.13% | 0.215 | 57.3% |

- 结论：soft（等权 1/N 集成）在 **MAE↓4.7%、夏普↑、换手↓** 上全面优于 hard；为后续"重训门控是否值得"提供了必须打败的基准。
- 单测：`test_oos_router_ab.py`（指标函数）。

**评测台治理设施（2026-12-03，用户硬约束：系统内代码自动触发，非外部调度）**：
- **规则**：①评测台为固定设施，每月自动将在线模型与基准(soft 等权)对比，退化则标记 needs_retrain；②新模型上线必须同时优于基准与在线模型（夏普/回撤为主），否则不 promote。
- `core/promotion_gate.py`：`assess_candidate(candidate, online, benchmark)` 上线门禁；`detect_regression(online, benchmark)` 月度退化检测。纯函数 torch-free。
- `core/model_governance.py`：`maybe_run_monthly_check_async()`（28 天时间门控 + 后台线程 + FAIL-OPEN，状态存 `data/model_governance_state.json`）；`gate_candidate()`（同步门禁，异常时保守不通过）。
- 接线：`entry_runner.py` 主循环每轮调用月度自检（不阻塞巡检）；`train_neural_sde.py` 训练产出先存候选 ckpt，`gate_candidate` 通过才复制为 `neural_sde_v1.pt`，不通过则保留旧主 ckpt。
- 单测：`test_promotion_gate.py`、`test_model_governance.py`。

**路线②③ 重训实现（2026-12-03）**：
- 路线② 门控监督损失：`_MoEDriftNet._compute_weights` 缓存 `_last_router_logits`；`NeuralSDETrainer(gating_loss_weight=...)` 在 `return_mse` 上加 `weight * CE(router_logits, regime_label)`，soft 训练让所有 expert 得梯度 → 鼓励按 regime 特化、防塌缩。
- 路线③ 增强输入：`--use-transition`（n_transition=n_regimes，router 叠加转移矩阵行 Q[regime]，train() 自动估计 Q）。
- `train_neural_sde.py` 新增 `--gating-loss-weight` / `--use-transition` / `--promote`；训练产出候选 ckpt，自动跑上线门禁（候选 vs 基准 soft vs 在线），仅 `--promote` 且门禁通过才写主 ckpt。
- 单测：`test_gating_routing.py`。重训候选与门禁对赌结果见下方执行记录。

**路线②③ 重训对赌结果（2026-12-03，生产 ckpt 未被改动）**：
- 候选：`train_neural_sde --moe-routing soft --gating-loss-weight 0.1 --use-transition --epochs 40`，cross-attention dim64/heads8 对齐生产，真实 6072 点 + 36 因子。
- 门禁对赌（60 origins）：

| arm | MAE | Sharpe | 最大回撤 | 换手 |
| --- | --- | --- | --- | --- |
| 基准 soft | 222.6 | 2.197 | -1.57% | 0.102 |
| 在线 soft | 222.4 | 2.197 | -1.57% | 0.102 |
| 候选②③ | 3117.5 | -0.392 | -3.78% | 0.0 |

- **结论：候选被门禁判 promote=False，生产 ckpt 未被覆盖**。候选训练自评 NeuralSDE MAE 3487 亦劣于 GARCH 1775，说明 `train_neural_sde` 从头重训达不到生产 ckpt 质量（生产为 cloud incremental 流程产出）。实证：①上线门禁有效拦截退化候选；②等权/生产模型难以被简单重训打败。
- 修复：`oos_router_ab._eval_arm` 对 `use_transition=True` 模型补传 `transition=Q[regime]`（prefix 防前视），排除"推理缺 transition 误判候选"——修复后候选仍差，确认为模型本身质量。
- 下一步（用户拍板 2026-12-03）：以生产模型为基线，用 incremental 配方做门控损失**增量微调**，而非从头重训。

**路线② 增量微调（生产配方复用，2026-12-03）**：
- 生产配方 = `core/online_trainer.py::NeuralSDEOnlineTrainer.fine_tune`：低 lr=1e-5 + 少 epochs + **EWC 防遗忘**（Fisher+最优参数）+ rolling window。从头重训失败正因此——增量微调才不破坏生产能力。
- 改动：`NeuralSDEOnlineTrainer` 加 `gating_loss_weight`（默认 0 兼容），`fine_tune(..., routing="soft")` 在 `task_loss+ewc_loss` 上加 `weight*CE(router_logits, regime)`，让 router 在保护旧权重下学 regime 判别。
- 新脚本 `scripts/finetune_gating.py`：load 生产 ckpt → 低 lr+EWC+门控 CE 微调 → 候选 ckpt → 自动过上线门禁（候选 vs 冻结基准 soft vs 在线），`--promote` 且通过才写主 ckpt。
- **冻结基准**：`data/neural_sde_v1_benchmark.pt` = 当前生产 ckpt 副本（与生产 ckpt 同为运行期产物，**不入库**，云端部署时 `cp` 冻结）。评测台 `BENCHMARK_CKPT`/`--gate-benchmark` 默认用之；月度自检 online=生产、benchmark=冻结基准，未来 promote 后二者分化即可测退化。
- **滚动数据（月度自检必要前提，待云端接线）**：本地快照无干净 BTC closes 表（19-DB 仅 3 表），月度评测数据需滚动到最新——须接云端 live kline 存储刷新 `btc_closes_1h.json` 后再跑。当前月度自检在静态窗口上对比；数据滚动为云端接线点。上线门禁（候选 vs 基准+在线）已真实有效。

**★ 最终结论（2026-12-03，路线②③ 两次实验证伪，终止）**：
- 门控增量微调（生产 ckpt + EWC + 门控CE，60 origins）：候选 MAE 303 / Sharpe -0.13 / 回撤 -3.40%，门禁 promote=False。
- 对比：从头重训 MAE 3117；增量微调 303（配方复用正确，远好于从头）；但**均远逊于 soft 等权 223 / Sharpe 2.20**。
- **根因**：本 MoE 专家无真正 regime 专长，等权 1/N 集成已是局部最优；门控监督强迫 router 按 regime 特化 → 损失集成多样性 → 损害预测。正对应传统金融"无差异化 alpha 时分散优于集中"。
- **决策**：router 塌缩的正解 = 已上线的 soft 等权（非 bug，是该 MoE 的真实最优形态）。路线②③（让 router regime 特化）为错误方向，**终止**，不再调参。
- 门禁两次成功拦截退化候选（从头 3117、增量 303），治理设施价值实证。
- 保留设施：上线门禁 + OOS 评测台 + 月度自检（待云端滚动数据接线），作为未来一切模型变更的把关与体检。

**云端部署与运行时验证（2026-12-03 17:29–17:37 CST）**：
- 云端 HEAD：`8688b3686` → `e9e2b1aa5`（含开关注册）。流程：stash 运行期漂移 → `merge --ff-only` → stash pop，无冲突。
- 冻结基准：`data/neural_sde_v1_benchmark.pt`（= 生产 ckpt 副本，346511B，与生产同 mtime）。
- `dreambuddy-entry23.service` 重启成功（User=luke，active since 17:32:46，pid 161265，journal 0 error）。
- 开关运行时复核：`enable_attention_a_dim=True`、`enable_a_dim_factor_level=True`、`enable_moe_soft_routing=True`。
- **月度自检自动触发实证**：服务首轮巡检（约 5 分钟）结束后，钩子自动拉起后台回测，17:37 产出 `data/model_governance_state.json` + `data/monthly_regression_report.json`；本次 `regressed=false`（online 与冻结基准同源，符合预期）。
- 仍待补：评测数据滚动到最新（接云端 live kline，如 `11-易经推理系统/scripts/data/klines/BTC_1H.csv` 或 19-DAL 行情表），否则月度退化检测对"市场漂移"不敏感。

---

## 9. Dimension-MoE P1 本地实现与首轮对赌（2026-12-03）

**实现范围（仅本地代码与 `/tmp` 候选，未改生产 ckpt）**：
- 新增 `_DimensionMoEDriftNet`：原 soft MoE 作为 shared，C1/C2/C3/C6/C7/news 六个小专家只读取本维因子列，输出以 `shared + Σg_k·Δd_k` 残差叠加；专家最后一层 zero-init，支持 availability mask 与逐维禁用消融。
- 新门控输入为 regime one-hot + 各维因子强度 + availability；辅助损失含 balance / diversity / sparse。checkpoint 增加 `use_dimension_moe` 与 `dimension_factor_indices`，旧 ckpt 加载行为不变。
- P1 微调只优化 specialists + 新 gate，冻结 shared/diffusion，并保留生产价格与 log-signature 归一化；训练/OOS 共用 `normalize_cross_attention_factors`，消除原始值 vs z-score 的口径差异。
- OOS 新增 `shared-only` / `shared+equal` / `shared+learned`、专家两两相关、逐维消融与 P1 复合门禁。每个 origin 跨 arm 固定共同随机数；此前未对齐 Monte Carlo 噪声会给 zero-init 模型制造虚假 ΔSharpe，已修复并用 zero-init 冒烟验证四 arm 指标逐项一致、六项消融全为 0。

**候选训练**：生产 ckpt 出发，`lr=1e-5`、`epochs=1`、3000 windows；shared/diffusion 权重最大差 0，价格/log-signature 归一化逐项相等，六个残差最后一层已非零。候选：`/tmp/neural_sde_dimension_moe_p1.pt`。

**完整门禁（60 origins，n_paths=200，horizon=20，共同随机数）**：

| arm | MAE mean | Sharpe/step | 累计收益 | 最大回撤 | 换手 |
| --- | --- | --- | --- | --- | --- |
| benchmark soft | 224.5703 | 2.0396 | 7.8285% | -1.5662% | 0.3051 |
| online/prod soft | 224.5703 | 2.0396 | 7.8285% | -1.5662% | 0.3051 |
| candidate shared-only | 224.5703 | 2.0396 | 7.8285% | -1.5662% | 0.3051 |
| candidate shared+equal | 235.5405 | 1.5708 | 6.0422% | -1.5662% | 0.1695 |
| candidate shared+learned | 235.4648 | 1.5708 | 6.0422% | -1.5662% | 0.1695 |

- shared-only 与生产 soft 全指标一致，证明基线冻结和评测对齐有效。
- `shared+learned` 未胜过 prod/shared-only/shared+equal；专家两两相关最大绝对值 **0.99999**，远高于 `<0.9` 验收门。
- C1/C2/C3/C6/C7/news 逐项禁用后的 **ΔSharpe 全为 0**，六维均未证明正贡献。
- 完整报告：`/tmp/oos_dimension_moe_p1/report.json`。

**结论**：`promote=False`。不同输入子集在本轮训练后仍未产生可用的低相关专家增量，不能上线；保留当前 soft 等权与生产 ckpt，不重启服务，P2 不启动。后续若重开 P1，应先解决专家输出共线性和逐维消融零贡献，而不是直接进入 regime gating。

**验证**：`test_dimension_moe_p1.py` 覆盖 zero-init、因子隔离、availability、消融、辅助损失、checkpoint、冻结基线、共同随机数与治理透传；相关 P0/P1/MoE/训练/预测回归通过，ruff/black 通过。

---

## 10. Dimension-MoE P1.1：根因修复、优化迭代与稳健性复核（2026-12-03）

### 10.1 首轮 P1 失效的决定性根因

- **OOS 与因子数据完全不重叠**：60 个 OOS origin 覆盖 2026-09-18 → 10-18；C1/C3/C6/C7/news 的因子自 2026-11-07/09 才开始采集（约 573 行，占全样本 9.4%）。C2 因 `fear_greed`、C4 因 CPI/PPI/Fed、C8 因 US10Y/DXY/VIX 有长历史。
- 旧六维在全部 OOS 原点输入恒为 0：残差退化为近常量偏置（mean|r|=0.0020 vs shared 0.0325；跨原点 std 仅 4e-5~4e-4），专家两两相关 ±0.94~0.99；仅 2/60 个近零边际样本被翻转（边际 0.031%/0.042%，中位 0.366%）→ Sharpe 2.04→1.57，消融 ΔSharpe 恒为 0。
- 次生缺陷：`availability` 在 z-score 之后判定，缺失 0 变成常数偏移、掩码恒为 1；训练使用全量 closes（含测试段）；`lr=1e-5 / 1 epoch` 等同未训练（末层 4.4e-4）；消融只看向量化信号，分辨率不足。

### 10.2 修复与优化（P1.1）

- `normalize_cross_attention_factors(fit_rows=...)`：只用训练段拟合均值/方差，拟合段内常量列整列置 0，避免测试段量级被当成极端 z-score。
- 新增 `cross_attention_dimension_availability`：在原始值上判定逐行可用性；可用性经 `forecast → f → drift_net` 透传，整维不可用时回退 shared。
- OOS 只评估"至少一个维度真实有数据"的原点，report 与门禁显式检查覆盖率（`min_covered_origins=20`）。
- 训练只用前 70% 数据；`lr=3e-4`、25 epochs、梯度裁剪、15% 时间留出验证 + `patience=4` 早停回滚。
- 新增残差 L2（50）、逐样本门控集中度（0.3）、多样性（0.05）正则，解决残差过大与门控塌缩。
- 消融门禁改为 **ΔSharpe>0 或 ΔMAE>0**。
- 维度按消融证据收敛：C2 移除后 Sharpe +0.137、MAE -15.5（净负），最终保留 **C4+C8**。

### 10.3 结果

官方口径（60 origins，200 paths）：

| 方案 | Sharpe | MAE | 最大回撤 |
| --- | ---: | ---: | ---: |
| soft 基线 / shared-only | 1.0374 | 191.5346 | -2.9395% |
| shared+equal | 1.6684 | 168.4494 | -1.8782% |
| shared+learned（C4/C8） | 1.6684 | 168.8093 | -1.8782% |

稳健性复核（120 origins，100 paths，换种子 20261204）：

| 方案 | Sharpe | MAE |
| --- | ---: | ---: |
| soft 基线 | 3.0726 | 193.0871 |
| shared+equal | 2.8150 | 172.1442 |
| shared+learned | 2.9755 | 172.4159 |

- 专家相关 0.43（C4/C8），通过 `<0.9`；C4、C8 消融均通过。
- **MAE 增益稳定（约 -10.8%），Sharpe 增益不稳定**：60 原点 +0.63，120 原点 -0.10。
- 学习门控未超过等权（60 原点指标相同、MAE 略差；120 原点 Sharpe 略高但 MAE 略差），`P1.candidate_shared_equal` 未通过。
- 结论：`promote=False`。残差专家提升了预测精度，但未稳定提升风险调整后收益；生产 ckpt、生产路由与服务均未变更，P2 不启动。

### 10.4 验证

- 149 个 P0/P1/MoE/在线训练/预测/治理相关用例全绿，exit=0。
- Ruff 检查通过。
- 报告：`/tmp/oos_dimension_moe_p11c/report.json`（60 origins）、`/tmp/oos_dimension_moe_p11d_robust/report.json`（120 origins 稳健性）。
- 候选 ckpt：`/tmp/neural_sde_dimension_moe_p11c.pt`、`/tmp/neural_sde_dimension_moe_p11d.pt`（均未晋级）。

---

## 11. 因子覆盖审计（2026-12-03）

新增只读审计脚本 `dreambuddy_evolution/scripts/audit_factor_coverage.py`：按 `CROSS_ATTENTION_FACTOR_METRICS` 统计每个因子的 `count / first / last / coverage_days / lag_hours`，并按维度判定是否满足 `--min-days`（默认 180）与 `--max-lag-hours`（默认 72）。只读连接、不写库。

本地基线（`EVO_FACTOR_REBIND_P0=1`，`min_days=180`）：

| 维度 | 有数据/总数 | 最短覆盖天数 | 最新滞后 | 判定 |
| --- | --- | ---: | ---: | --- |
| C1 | 6/7 | 2.42 | 4.2h | 不足（funding_rate 全空、etf 仅 2 天） |
| C2 | 5/5 | 23.83 | 2.9h | 不足（fear_greed 长历史，增强项仅 23 天） |
| C3 | 6/6 | 23.73 | 4.2h | 不足 |
| C4 | 5/6 | 2.38 | 2.9h | 不足（fedwatch 仅 2 天、fomc_calendar 为空） |
| C6 | 4/4 | 23.73 | 4.2h | 不足 |
| C7 | 3/3 | 23.71 | 4.9h | 不足 |
| C8 | 3/3 | 7640.5 | 1.9h | 充足 |
| news | 2/2 | 23.88 | 0.9h | 不足 |

价格序列 `data/btc_closes_1h.json` 仅 6072 根 ≈ 253 天。结论：当前瓶颈是数据历史而非训练算力；在补齐 C1/C3/C6/C7/news 与价格历史前，不应继续用现有样本调参或筛维度。

云端审计命令（只读，需云端运维通道）：

```bash
cd /home/luke/dreambuddy/23-四层闭环自进化交易架构
sudo -u luke -H env PYTHONPATH=. EVO_FACTOR_REBIND_P0=1 \
  python3 -m dreambuddy_evolution.scripts.audit_factor_coverage \
  --db /home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db \
  --out /tmp/factor_coverage_cloud.json
```

对比云端与本地 `dimensions[].coverage_days_min`：若一致，说明云端同样缺少历史，需走回填；若云端更长，说明本地快照滞后，拉新快照即可。

### 11.1 审计发现并修复的数据绑定缺陷

- `funding_rate` 因子原绑定 `(funding_rate, funding_rate_pct)`，本地 DAL 该序列 0 行，导致 C1 的 funding 列恒 0；实际数据在 `(okx_derivatives, funding_rate_pct)`（410 行，取值约 ±0.002，口径正确）。
- 已改为 `okx_derivatives` 并在 `test_factor_coverage_audit.py` 增加绑定契约测试；修复后 C1 覆盖从 6/7 变为 7/7。
- 该改动未部署，仅在本地工作区；C1 后续若进入候选训练，仍需先通过 OOS 门禁。

### 11.2 云端审计状态

- 本机经 `dreambuddy-remote`（43.160.201.117:22）连接超时，沙箱内外均如此，未能执行云端只读审计。
- 本地快照新鲜度可佐证：审计时刻 2026-12-03T14:04Z，mm_metrics 最新数据为 13:40Z，滞后约 24 分钟；因此 C1/C3/C6/C7/news 起始于 2026-11-09 是采集器上线时间，不是本地快照陈旧。
- 本地 DAL 为 52MB、仅 3 张表（mm_metrics / mm_metric_vintages / mm_events），不是云端 18G 主库的完整镜像；仍建议 SSH 恢复后跑一次云端审计做最终确认。

### 11.3 云端审计结果（2026-12-03，SSH 恢复后）

云端历史显著长于本地：C1 ETF 1058 天 / long_short 200 天 / funding 115 天；C2 fear_greed 3228 天、增强项 67 天；C3 链上三项 383 天、另两项 59 天；C4 CPI/PPI/FEDFUNDS 长历史、fedwatch 35 天；C6/C7 约 28 天；C8 长历史；news 59 天。价格文件云端同样只有 6072 根 1h（约 253 天），`pm_candles` 是预测市场数据而非 BTC 行情。

已从云端导出只读因子面板 `data/factor_panel_v1.db`（36 因子，62,236 行，3MB，被 `.gitignore` 忽略），本地训练与评估通过 `DAL_DB_PATH` 指向该面板，不依赖云端在线。

### 12. 长面板复核：残差仍只改善 MAE，不改善交易效用（2026-12-03）

用云端面板重训 C4+C8（同结构、同超参），官方口径 60 origins：

| 方案 | Sharpe | MAE | 最大回撤 | 换手 |
| --- | ---: | ---: | ---: | ---: |
| soft 基线 / shared-only | 2.5978 | 226.6723 | -1.3576% | 0.305 |
| shared+equal | 2.0196 | 213.8309 | -1.8782% | 0.610 |
| shared+learned | 1.6372 | 212.0106 | -2.1671% | 0.542 |

- 专家相关 0.59，C4/C8 消融均通过；门禁 `promote=False`。
- 规律与之前一致且更清晰：残差降低 MAE（-6.5%），但换手接近翻倍、回撤扩大、Sharpe 下降。
- 结论：问题不是数据量或维度选择，而是**训练目标（路径 MSE）与交易效用（风险调整收益/换手）错配**。继续加维度或调正则不会改变该结构性矛盾。
- 下一步：实现交易效用对齐的微调目标（用预测收益构造软仓位，优化风险调整收益 + 换手惩罚），在现有 253 天面板上做多 seed、多区间验证；未通过门禁前不晋级。

### 13. 交易效用目标落地与验证：仍无稳健增益（2026-12-03）

**实现**（`core/online_trainer.py::trading_utility_loss`，默认权重 0 = 向后兼容）：
- 软仓位 `pos = tanh(k · (path - s0) / scale)`，`scale` 取批内预测收益绝对值均值（detach）；
- 效用 = `mean(pos_t · Δr_real_t) - λ_turn · mean(|Δpos|) - λ_dd · mean(maxDD(cum_pnl))`，返回负效用；
- 仅作用于 P1 微调，优化器仍只含 specialists + gate；`finetune_gating.py` 新增 `--utility-loss-weight/temperature/turnover-weight/drawdown-weight`；
- RED→GREEN 三例（零仓位、单边行情、换手惩罚）+ P1/在线训练 25 测试全绿，Ruff 通过。

**面板 C4+C8 验证（同结构、60 origins、train_frac=0.7）**：

| 方案 | Sharpe | MAE | 最大回撤 | 换手 | 门禁 |
| --- | ---: | ---: | ---: | ---: | --- |
| soft 基线 / shared-only | 2.5978 | 226.6723 | -1.3576% | 0.305 | — |
| 路径 MSE 候选（§12） | 1.6372 | 212.0106 | -2.1671% | 0.542 | False |
| 效用 w=1.0 | 0.9443 | 216.4557 | -3.2253% | 0.475 | False |
| 效用 w=0.1 | 0.9343 | 192.9524 | -3.1650% | 0.373 | False |

- 两个权重下 MAE 继续下降（w=0.1 降至 192.95），但 Sharpe 均跌破 1、回撤扩大到 -3% 以上；门禁 `promote=False`。
- 效用损失本身的训练均值约 +0.019~0.021（即实现效用略为负），说明在 253 天面板上残差专家学到的方向信号不足以覆盖换手成本。
- 消融仍"通过"（去掉 C4/C8 后 Sharpe 回升），再次说明增益来自 shared 基线，残差维度贡献为负。
- 结论：**在现有 253 天数据、shared 冻结、仅残差专家可训练的结构下，路径 MSE 与交易效用两种目标均无稳定 edge**。按预定口径停止调参，不晋级、不部署；交易效用损失保留为默认关闭的可用能力。
- 未经 OOS 门禁（含多 seed）不得替换生产 checkpoint / 重启服务 / 部署云端。

### 14. 维度差异化是否具备预测力：逐维 IC / 命中率审计（2026-12-03）

方法：面板 36 因子经 `normalize_cross_attention_factors(fit_rows=训练段前 70%)` 后，按维取均值合成信号；OOS 段（后 30%，1822 个 1h 点）对前瞻收益做 Spearman IC，非重叠样本按 stride=H 取样；命中率对比同段基准上涨率。

**OOS 逐维结果（非重叠）**：

| 维度 | 可用列 | H20 IC (t) | H20 命中/基准 | H48 IC (t) | H48 命中/基准 | 训练段 H20 IC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| C1 | 4 | +0.015 (0.14) | 57.1% / 57.1% | -0.071 (-0.42) | 48.6% / 45.9% | +0.031 |
| C2 | 1 | -0.109 (-1.03) | 57.1% / 57.1% | -0.069 (-0.41) | 43.2% / 45.9% | -0.015 |
| C3 | 3 | -0.033 (-0.30) | 51.9% / 55.6% | -0.171 (-0.98) | 50.0% / 55.9% | +0.034 |
| C4 | 3 | +0.060 (0.56) | 61.5% / 57.1% | +0.232 (1.41) | 64.9% / 45.9% | +0.025 |
| C8 | 3 | +0.044 (0.42) | 57.1% / 57.1% | +0.124 (0.74) | 45.9% / 45.9% | -0.041 |
| C6/C7/news | 0 | — | — | — | — | 训练段无可用列 |

单因子 OOS H20 IC 较强者：`us10y` -0.137、`fear_greed` -0.109、`days_to_fomc` +0.086、`etf_total_flow` -0.084。

- 所有维度 IC 的 |t| < 1.5，非重叠样本仅 37–91 个，均未达统计显著；多数维度命中率等于基准上涨率，说明"漂移差异"未转化为方向判别力。
- 唯一跨段同号且随 horizon 增强的是 **C4（宏观日历）**：训练段/OOS H20 均为正（+0.025/+0.060），H48 IC +0.232、命中率 64.9% vs 基准 45.9%（n=37）。方向性证据成立但样本不足。
- **C8（跨市场）**：OOS 为正但训练段为负（-0.041），且 H20/H48 命中率均等于基准；结合 §13 消融"去掉 C8 后 Sharpe 回升"，判定不稳定。
- C1/C2/C3 合成信号无可交易增益；C6/C7/news 在训练段无历史，无法评估。

**决策**：维度专家中仅保留 C4 作为唯一继续验证的候选（需更长面板与多区间复核）；C8/C1/C2/C3 暂停启用，C6/C7/news 维持不启用。生产 checkpoint 保持不变，仍以 shared soft 基线为准。

### 15. C6/C7/news「无训练效果」根因（2026-12-03）

- 直接原因：训练段截止约 2026-09-18，而 C6（bgeometrics/panewslab 11-05 起）、C7（stablecoin 09-28、dominance 11-05）、news（social_volume 10-06、odaily 10-01）均在训练段之后才开始；训练段常量列被置 0、门控权重为 0，三维从未获得梯度。
- 次要原因：训练面板只导出了 36 因子清单，漏掉云端已有的 bgeometrics、deribit、mempool、defillama_stablecoins、coingecko、nasdaq、yfinance、forexfactory、odaily_newsflash；且 `query_metric_by_time` 不按 source 过滤，LSR/ETF 存在多源混排。
- 长期可用源：fred、fear_greed（2018）、farside（2024）、blockchain_info（2025-11）、defillama_stablecoins（2023-08）、nasdaq（2023-11）、binance/okx klines（2017/2023）。
- 完整诊断与 P0/P1/P2 方案见 [RESEARCH-20261203-C6C7news-data-dimension.md](./RESEARCH-20261203-C6C7news-data-dimension.md)。
- **状态同步（2026-12-03）**：SPEC-DimensionMoE §1.4 / §3 P1 对赌结论 / §8 施工清单已更新。P1 shared+specialists 本地实现已 OOS 对赌 fail（learned Sharpe 1.5708 < prod 2.0396，MAE 235.46 > 224.57，专家最大相关 0.99999，逐维消融 ΔSharpe 全 0），`promote=False`，保留 soft 等权、P2 不启动；数据层 P0-1/P0-2/P0-3/P0-4 已实现并单测通过（P0-3 用 11 域 BTC_1H 实跑 4.6 年无断档；binance 2017+ 待云端 klines 复核），均待云端端到端复核。
- **云端 P0 复核（2026-12-03，只读）**：生产 `btc_closes_1h.json` 仅 6,072 根（253 天），训练段截止≈2026-09-18；C6（cycle_signals 11-05、bgeometrics 09-28）、C7（dominance 11-05、stablecoins 09-28）、news（social_volume 10-05）云端起点全部晚于训练段，根因在生产数据上复现。结论：P1 暂缓，先做 P2-1 回填 / P0-3 长价格扩窗。
- **P1 可先行（2026-12-03）**：C7 稳定币总量已从短历史 `stablecoins_top_10`（09-28 起）改绑 `stablecoin_supply`（云端 2023-08-04→2026-11-15，1,200 行），C7 流动性具备可训练前提；C6 可改用价格派生特征（全历史）；news 仍阻塞于回填。
- **P1-2（2026-12-03）**：新增 `core/cycle_price_features.py` 价格派生 C6 特征（Mayer/ATH/减半相位/波动分位，PIT 安全、不改 36 列），6 项单测通过；待接入面板并做 IC 门禁。
- **P1-2 IC 结果（2026-12-03）**：BTC 日线 1,678 根，非重叠采样。`halving_cos` 跨前后半同号（IC 0.137/0.140/0.163，h5 t=2.52、hit 0.57）；`mayer_multiple` 弱负同号；`ath_drawdown` 仅 h20 同号；波动分位/相位变号不稳定。halving_cos 进入候选，待接入面板。
- **P2-2 FDR 复核（2026-12-03）**：block bootstrap(1000×) + BH-FDR：halving_cos h5 CI[0.013,0.225]、名义 p=0.026，但 FDR q=0.546（21 族）未通过；h10/h20 CI 含 0；其余不显著。halving_cos 仅名义显著，暂不接入训练。
- **2017+ 重验（2026-12-04，翻转）**：云端 BTC_1D.csv（2017-08→2026-11，3,377 日线）重跑 bootstrap+FDR：halving_cos h5 q=0.042（IC 0.125）、h20 q=0.042（IC 0.222）过 FDR，h10 q=0.084 边缘；波动分位/相位不显著。结论：halving_cos 稳健候选，进入 C6 面板；先前失败系样本功效不足。
- **C6 接入（2026-12-04）**：`PRICE_DERIVED_OVERRIDES` 用价格派生 halving_cos 覆盖 C6 `reserve_risk` 占位列（列宽/列序不变），单测通过；待模型 OOS 门禁，未重训/promote/部署。
- **C6 OOS 门禁（2026-12-04，本地 60 origins）**：重训候选 shared+learned Sharpe 0.8427 < prod 2.5978、MAE 250.17 > 228.89，promote=False；专家相关降至 0.767，C6 消融 ΔSharpe +0.070。保留 soft 等权。坑：零覆盖维度使 diversity NaN，须 `--dims` 仅可用维 + 关 diversity。
- **soft+C6 对照（2026-12-04）**：soft 微调候选 MAE 392/330 vs prod 244；关 C6 覆盖对照 MAE 349、各 arm Sharpe/turnover 相同 → 退化源于**非 MoE 微调流程**，非 C6；C6 增益未证。待办：排查微调路径 2ep/lr5e-6 即使 MAE 244→330 的根因。
- **根因（2026-12-04）**：`--lr 0` 对照候选≈prod（MAE 243.8/244.2，Sharpe/换手相同）→ 链路忠实、退化来自权重更新；C6 开关下候选指标完全一致→输出近常量；机制为 `fine_tune` 随机 Euler rollout（每步 randn、20 步不 detach）的 MSE 压垮确定性 drift。修复：teacher-forcing/确定性 rollout+detach 或冻结 drift。
- **修复 A 落地（2026-12-04）**：online_trainer 三处 rollout 改确定性 Euler + 步间 detach，2 条断言测试、39 项回归+ruff 通过。修复后同流程 A/B：C6 开 MAE 286.8/Sharpe -0.147，C6 关 303.2/-0.288，prod 244/1.74 → 修复改善候选且 C6 同流程正贡献（MAE −16.3、Sharpe +0.14），但绝对仍 < prod、微调净负。
- **不劣化护栏（2026-12-04）**：非 MoE 启用 val best-state 还原：C6 开 MAE 227.2/Sharpe 0.410，C6 关 241.1/0.700，prod 244/1.74。护栏消除 MAE 退化但 Sharpe 仍远低→MSE 微调侵蚀交易边际（MAE≠Sharpe）。下一步：utility_loss 或 C6 overlay。
- **效用微调（2026-12-04，uw=0.3）**：C6 开 Sharpe 0.689、C6 关 0.373（prod 1.74），仍远低；零样本 prod±C6 近无差异。结论：halving_cos 有 IC 但当前架构无可利用模型级增益，仅宜作组合层 overlay。
- **三 Agent 复核（2026-12-04）**：①C6 组合层 overlay **NO-GO**，当前 252 天 OOS 的 cos∈[-0.796,-0.713]，无相位符号变化，缩放近似恒定降杠杆，须 ≥4 年跨周期数据后重验（[RESULT](./RESULT-20261204-C6-overlay.md)）；②news 回填 **FEASIBLE**，odaily 归档 196,997 个唯一 id、2022-12-31→2026-11-27，训练窗 90/90 天、15,790 条（[RESEARCH](./RESEARCH-20261204-news-backfill.md)）；③C7 dominance **无长历史且不可派生**，仅 panewslab 190 点/27 天，保持短源、仅推理侧可用，本轮训练排除（[RESEARCH](./RESEARCH-20261204-c7-dominance.md)）。
- **C6 长历史复验（2026-12-04，云端）**：40,246 根连续 1h 价格上按 168h 抽样完整 OOS 72 点，cos∈[-0.9999,-0.3750] 仍全为负；baseline Sharpe 0.8116，scale w=0.1/0.2/0.3 降至 0.7792/0.7404/0.6934，累计收益同步下降，仅 MDD/换手改善。总长 4.6 年不等于 4.6 年 OOS，当前切分仍无完整相位对照，维持组合层 NO-GO（[RESULT](./RESULT-20261204-C6-overlay.md) §8）。
- **云端候选训练落地口径（2026-12-04，用户授权）**：代码走本地→GitHub→云端；news 仅回填 `social_volume/news_count_24h` 的 2026-10-01 前空档，写前 `.backup`，按 id 去重、发布小时桶、幂等 `INSERT OR REPLACE`；扩展价格历史后训练**独立候选 ckpt**，dims 首轮仅 `C1,C2,C3,C6,news`，不纳入 C7 dominance。OOS 同时对比 online/prod、冻结 benchmark、candidate 并做逐维消融；Sharpe/MDD/换手未全面优于基线或在线退化均 `promote=False`。周期重训只产出新候选并滚动复验，不自动替换生产。
