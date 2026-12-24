# AUDIT-29 event_type 分类规则偏差审计（I-10）

- 日期：2026-12-24
- 触发：39 域近 1 个月有 2,053 条财政类新闻，29 域近 1,400 天仅 78 条 fiscal 事件（事件级），怀疑存在系统性误判
- 方法：只读全量统计 + 关键词双向校验（不改 29 域任何代码与数据）
- 数据源：`29-事件驱动策略系统/ml_data/experiments/event_samples_1400d_ev_micro_1h_labels.jsonl`（21,688 样本）

---

## 1. 去重后的事件分布

| event_type | 唯一 title（事件级） | 占比 |
|---|---|---|
| monetary_policy | 3,060 | 87.6% |
| macro_data | 346 | 9.9% |
| fiscal_policy | 86 | 2.5% |
| **合计** | **3,492** | 100% |

（与 65 域 `sampler` 聚合出的 3,492 事件完全一致，交叉验证通过。）

---

## 2. 双向校验结果

### A. 漏标：monetary / macro 中应属财政

| 组 | 唯一 title | 含财政强特征词 | 比例 |
|---|---|---|---|
| monetary_policy | 3,060 | **24** | **0.8%** |
| macro_data | 346 | 2 | 0.6% |

### B. 错标：fiscal 中应属其他

| 检查项 | 数量 | 比例 |
|---|---|---|
| 含 DeFi/链上词（MakerDAO、Compound、Spark D3M） | 4 / 86 | 4.7% |
| 含货币政策词 | 0 / 86 | 0.0% |

### C. 正向校验：monetary 是否真的含货币特征

| 指标 | 值 |
|---|---|
| 含明确货币关键词（美联储/央行/降息/加息/利率/FOMC…） | **3,042 / 3,060 = 99.4%** |

---

## 3. 结论

**29 域 event_type 分类规则不存在系统性偏差，可直接用于标注参考。**

- 综合误判率 **0.86%**（30/3,492，阈值 15%）；**人工逐条核对后真实误判 8 条 = 0.23%**（见 §4）
- 正向准确率 99.4%，说明 monetary_policy 这个主导类别标识可靠

### 原假设为何不成立（重要纠正）

我上一条的判断错在**用绝对数量对比，忽略了两域的采集口径差异**：

| 口径 | 29 域 | 39 域 |
|---|---|---|
| 性质 | **高影响事件筛选**（rule-gated） | **全量新闻流** |
| 时间跨度 | 1,400 天 | 约 30 天 |
| 唯一 title | 3,492（≈2.5/天） | 72,321（≈2,400/天） |
| fiscal 占比 | **2.5%**（86/3,492） | **2.8%**（2,053/72,321） |

两域的 fiscal 占比几乎相同（2.5% vs 2.8%），说明分类规则在两种数据上表现一致。绝对数量差 2 个数量级，来源是采集量级（2.5 条/天 vs 2,400 条/天），不是分类错误。

---

## 4. 四类真实缺陷（人工逐条核对 30 条，合计 8 条 / 0.23%）

### 缺陷 1：`补贴` 关键词过宽，把加密激励活动拉进货币政策

| 标题 | 当前标注 | 应为 |
|---|---|---|
| OKX Web3钱包推出Lido-ETH补贴活动，享投资品原有收益和额外加息补贴 | monetary_policy | product / 营销活动 |
| OKX Web3 DeFi与Swell合作开启加息补贴 | monetary_policy | product / 营销活动 |

成因：命中"加息"字样的营销文案。人工逐条核对后**仅这 2 条成立**（24 条疑似中其余 18 条为审计假阳性、4 条为边界样本）。

### 缺陷 2：`债务上限` 缺领域消歧（DeFi vs 主权财政）

| 标题 | 当前标注 | 应为 |
|---|---|---|
| MakerDAO 发布新提议，以提高 Compound D3M 债务上限 | fiscal_policy / debt_ceiling | crypto_protocol |
| Maker：将执行多项变更，包括将 Spark D3M 最高债务上限提高至 8 亿枚 DAI | fiscal_policy / debt_ceiling | crypto_protocol |
| MakerDAO 社区投票通过"将 SparkLend D3M 债务上限提高至 12 亿枚 DAI" | fiscal_policy / debt_ceiling | crypto_protocol |
| SparkLend 创始人：weETH 隔离模式债务上限已增至 2 亿美元 | fiscal_policy / debt_ceiling | crypto_protocol |

成因：`debt_ceiling` 子类未区分链上协议参数与主权债务上限。影响 4 条（全部是 D3M/Spark 类协议参数）。

### 缺陷 3：预算/赤字被归入 macro_data

| 标题 | 当前标注 | 应为 |
|---|---|---|
| 美国财长贝森特：特朗普任期结束前的赤字削减目标是占GDP的3% | macro_data | fiscal_policy |
| 特朗普预算案预计2027财年实际GDP增长3.1%，预计CPI将上涨2.3% | macro_data | fiscal_policy |

成因：标题含 GDP/CPI 被抢到 `macro_data`，但主体是预算案/赤字目标。影响 2 条。

### 说明：审计假阳性（非数据缺陷，18 条）

如「美联储利率掉期显示…5 年期国债实际收益率…」被判为"疑似财政"，但主体是美联储利率预期，**原标注 monetary_policy 是正确的**。这类样本占 24 条 monetary 疑似中的 18 条，另有 4 条为边界样本（双工具）。综合人工核对：真实误判 **8 / 3,492 = 0.23%**。

---

## 5. 对 65 标注的影响与建议

| 项 | 结论 |
|---|---|
| 是否阻塞开标 | **不阻塞**。hint 可信，可直接开标 1,500 条 |
| G-agree 门禁是否失真的风险 | 低。hint 准确率 99.4%，参照源可靠 |
| event_type 标注建议 | 标注员应把 hint 当作**参考而非答案**；缺陷 1/2 类型（补贴活动、DeFi 债务上限）正是需要人工纠正的样本 |
| 后续动作 | 缺陷 1/2/3 已逐条核对并给出可执行改法，见 [IMPROVE-29-event-type-rules.md](./IMPROVE-29-event-type-rules.md)；29 域规则修订需另立 SPEC，本次不动 29 域 |

---

## 6. 审计可复现

统计逻辑为纯关键词匹配 + title 去重，无随机采样，任何人重跑同一命令应得到完全相同的数字。

```bash
python3 65-标注系统工程/scripts/audit_event_type_bias.py \
  --json 65-标注系统工程/runtime/audit/audit-29-event-type-bias.json
```

- 脚本：`scripts/audit_event_type_bias.py`（词表 `FISCAL_STRONG` / `MONETARY_STRONG` / `CRYPTO_PROTOCOL` 在代码内显式声明，可审计）
- 用例：`tests/test_audit_bias.py`（9 条，不依赖真实数据，CI 可跑）
- 期望输出：唯一 title 3,492 / monetary 24（0.8%）/ macro 2（0.6%）/ fiscal 链上 4（4.7%）/ 正向 3,042（99.4%）/ 综合 0.86%
- **词表版本**：`v1.0-20261224`（本次固化）。原审计为临时脚本、词表未落盘，故与首版记录存在 2 处微小差异——A 组 25→24、B 组链上 2→4（后者是原记录只举例 2 条，实际 D3M/Spark 类共 4 条）。差异已回填到第 2、4 节，**结论不变**。
- 证据 JSON 落 `runtime/audit/`（已 gitignore，不入库）。
