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
