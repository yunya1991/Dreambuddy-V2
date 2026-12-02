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
| 1 | A_dim `dim_strengths` 恒为 head 数先验，gate 分歧 mult 全被丢弃 | `_MoEDriftNet.forward` L525 调用 expert 未透传 `head_multipliers`（第 8 参默认 None） | L525 expert 调用追加 `head_multipliers=head_multipliers`；补单测断言 MoE forward 后 expert 权重随 mult 变化 | 分歧期 chain_events 中 `dim_strengths` 出现 `!=(0.375,0.375,0.25)` 的记录；`head_adjustment` 非空时 `a_strength_attention` 随 mult 波动 | [ ] |
| 2 | `cycle_phase` 恒 neutral | 19-DAL 缺 FOMC 日历/CPI/NFP/FOMC 决策数据（mm_metrics 行数 0） | 恢复 18 域 FOMC 日历采集写入 19-DAL；或在 `ExogenousDataBridge` 加 FAIL-OPEN 兜底（无数据时用静态近期 FOMC 日历） | 端到端探测 `cycle_phase ∈ {pre_fomc, ...}` 非恒 neutral；`ImpactMultiplier` 缩放不再恒 1.0 | [ ] |
| 3 | `aggregate_attention` 共识期退化为 head 数先验，A_dim 不反映真实注意力焦点 | 按 head 求和 softmax（每行和恒 1），无 mult 时 strength 恒等于 head 数 | 评估改用因子级聚合（如 per-dim 取跨 head 最大权重、或对因子权重而非 head 求和）；先加 shadow 字段对比，不擅自改生产 | 共识期 `A_dim` 仍有判别力（随真实注意力分布变化），而非恒 technical | [!] blocked · 待评估 |
| 4 | MoE 下全局 `_LAST_ATTN_WEIGHTS` 被最后一个 expert 覆盖 | 3 个 expert 循环都调 `record_last_attn_weights`，后者覆盖前者，shadow 只看到 expert 2 | 聚合各 expert 权重（加权平均）或固定取 router top-1 expert；至少记录 `which_expert` 便于诊断 | shadow 权重代表 MoE 实际路由结果，而非固定最后一个 expert | [-] 次要 · 待 #1 后评估 |
| 5 | `a_dim_identifier` 偶为 None | `compute_a_dim_shadow` 把已是 3 维标签的 `c_dimension`（如 'fundamental'）传给只认 C1/C2 子维度的 `c_dim_to_three` | 统一维度口径：identifier 输出统一为 3 维标签后再对比，或 shadow 层兼容两种输入 | `a_dim_identifier` 不再因口径不一致返回 None | [-] 次要 |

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

---

## 7. 下一步（待用户确认）

1. 是否按 #1 落地修复（一行 + 红测）？本地跑通 → commit → push → 云端 `pull --ff-only` → 重启 entry23 → 观察一轮分歧事件复核 `dim_strengths` 变化。
2. #2 cycle_phase 数据修复是走「恢复 18 域采集」还是「bridge 层静态兜底」？需确认 18 域采集器现状。
3. #3 aggregate_attention 改因子级聚合是否纳入本期？建议先 shadow 对比一轮再定。
