# REVIEW：SPEC-62-太阳黑子周期板块 v0.4

> 评审对象：[SPEC-62-太阳黑子周期板块-v0.1.md](../SPEC-62-太阳黑子周期板块-v0.1.md)（内部版本 **v0.4**）
> 评审日期：2026-12-20
> 评审重点：M1 双口径处理 / AC19–AC22 可测性 / `comparison` 与 AC6 禁用键的豁免边界
> 结论：**P0 = 4（阻断 Q3b 实现）· P1 = 7 · P2 = 5**。四组映射的方向正确，但"结果层"与"统计门槛"两处设计不足以支撑 AC20 / AC22，必须先修 schema 再进 Plan。

---

## 一 · P0（必须修，否则 AC 不可测或实现必然自相矛盾）

### P0-1 `results[]` 缺口径维度，M1 的"取最差版本"无法落地

- 证据：`mappings[0].period_options = [55,60,80,90]`（L166）在映射层给了两口径，但 `results[]` 只有 `mapping_id / layer / lag_months / n / r_* / p_* / verdict`（L183–186），**没有口径字段**。
- 后果：AC20"组 `verdict` 取各版本最差者"在产物层无法表达，只能由实现私自定义"哪条 result 属于哪个口径"，AC20 不可测。
- 修法：`results[]` 增 `period_option`（枚举 `p55_60` / `p80_90` / `null`），M1 每条假设必须产 2 条 result；组 verdict = 两条中较差者。

### P0-2 统计门槛口径错误：`min_n_months` 对长周期等于没设门槛

- 证据：`min_n_months: 120`（L158）与 `candidate ⟺ n ≥ 120`（§3.A）。
- 算术：120 月 = 10 年 ≈ **0.19 个康波周期**；即使 630 月也只有 **1 个**康波周期。月度序列存在强自相关，`n` 会大幅高估自由度（伪回归风险）。用月数门槛会让 M1 在只有 1–2 个独立周期的情形下被判"n 达标"。
- 修法（二者都要）：
  1. 增 `min_independent_cycles: 8`，按"经济层轮数"判定；
  2. 增 `n_eff`（AR(1) 校正后有效样本），`candidate` 判据改为 `n_eff ≥ 120` 且 `independent_cycles ≥ 8`。
- 连带：M1 的 `sample_cycles: 2` 意味着它**永远达不到** 8 轮门槛 → 应直接判 `insufficient_n`，不必跑回归（省算力也避免"跑了就有结果"的暗示）。

### P0-3 示例数值与周期长度自相矛盾（M2 / M3）

- 证据：`M2 n=384`（L183 附近示例）、`M3 n=408`；同表又写 M3 为 `SC1–SC25、1755–、25 轮`（L176、§3.A）。
- 算术：
  - M3：25 轮 × 11.06y ≈ 276.5 年 ≈ **3318 月**，不是 408 月（408 月只够 3 个 Schwabe 轮）；
  - M2：Hale 3 轮 × 22y = 66 年 ≈ 792 月；经济侧 HOUST 1975– ≈ 51 年 ≈ 612 月，重叠期 n 应 ≈ 612，不是 384。
- 后果：示例值会被实现方当"期望量级"抄进夹具，且与 AC15（集合一致）/AC14（可重算）组合后产生自相矛盾的测试基准。
- 修法：把示例 n 改为 M2 = 612、M3 = 3318、M4 = 408，并标注"示例仅演示量级"。

### P0-4 AC22 要求前端显示两口径长度比，但产物没有该字段

- 证据：AC22「M1 卡必须同时显示两口径长度与长度比区间」（L409）；`mappings[0]` 只有 `period_options`，**没有 `ratio_by_option` / `length_ratios`**。
- 后果：前端只能自己拿 `economic_years / period_option` 相除 → 违反本 SPEC 一贯的"前端零重算"（AC17 同理）。
- 修法：`mappings[]` 增 `length_ratios: [{option:"p55_60", min:0.88, max:0.96}, {option:"p80_90", min:0.58, max:0.66}]`，前端只渲染。

---

## 二 · P1（不阻断 schema，但会在实现期产生二义）

| # | 问题 | 证据 | 建议 |
|---|---|---|---|
| P1-1 | AC6 豁免漏 `economic_years` | AC6 只豁免 `mappings[].economic_layer`（L393），但同层还有 `economic_years`（L164 等），字面扫描必然命中 `economic` | 豁免改为"`comparison.mappings[]` 整体 + `comparison.results[]` 白名单键"，或把字段改名 `econ_layer / econ_years` |
| P1-2 | BH-FDR 假设族是 16 还是动态 | §3.A 写"4 组 × 4 滞后 = 16"，但 P0-2 修后 M1/M2 可能 `insufficient_n` 不参与 | 明确"**族固定 16**，不足者以 `not_run` 占位"，否则 p_fdr 随批次漂移，复算不一致 |
| P1-3 | `not_run` 的产生条件未定义 | `verdict_levels` 含 `not_run`（L188），判定规则只定义三态 | 补：数据源缺失 / 预注册缺失 / 未跑批 → 该 result 为 `not_run`；`overall` 全 `not_run` 才为 `not_run` |
| P1-4 | `overall.candidates` 与 `overall.verdict` 关系未定义 | L187 只有两字段并排 | 补规则：`candidates=0` → 若存在已跑 result 则 `no_robust_evidence`，否则 `not_run`；`candidates≥1` → `candidate` |
| P1-5 | `prereg_sha256` 的计算口径未定义 | L161 只给占位串 | 明确"对 `hypotheses` 数组（含 mapping_id / lag_months / period_option）键排序 JSON、UTF-8、无空格序列化后 SHA-256"，否则不同实现哈希不同，AC15 无法复现 |
| P1-6 | M1 无可用 P0 数据源，但 Q3b 仍把 M1 计入交付 | 待核已列（L444 附近），分期 Q3b 未标阻塞 | Q3b 明确："M1 数据源未定时 `M1.verdict=not_run`，C2 显示「数据源待接入」"，不得用 Schwabe 序列冒充长周期 |
| P1-7 | §6.5 免责块与对比子页并列时字面冲突 | §6.5「与任何经济/资产周期无已证因果关系」 vs §六子页 B 允许检验 | 免责块补半句：「上述检验不改变该结论」，避免读者读成"既然能检验就可能有关系" |

---

## 三 · P2（清理项）

| # | 问题 | 建议 |
|---|---|---|
| P2-1 | `period_options` 命名误导（实为两个区间） | 改 `period_option_groups: [[55,60],[80,90]]`，或保留但补 `period_options_note` |
| P2-2 | `period_years=null` + `period_range` 混用（M1/M2 vs M4） | 统一字段族：`period_years` 或 `period_range` 二选一，另一置 null 并说明 |
| P2-3 | §3.A 表"M3 具备检验条件"与 P0-2 的轮数门槛口径冲突 | 改为"M3 是四组中唯一周期数可能通过独立周期门槛的一组" |
| P2-4 | `sample_cycles` 单位未说明（经济轮 / 天体轮） | 补一句"M1/M3 取经济轮数；M2 取 Hale 轮数；M4 取 ENSO 事件数" |
| P2-5 | 文档表格中示例 n 未标"示例" | 在 §3 示例块上方加一行"以下数值仅演示结构，不代表真实计算结果" |

---

## 四 · 修复后的复审判据

修出 v0.5 后，复评只查这 6 条即可判定闭环：

1. `results[]` 有 `period_option`，且 M1 每个滞后阶恰好 2 条；
2. `candidate` 判据同时含 `n_eff` 与 `independent_cycles`，且 M1/M2 的预期结论显式为 `insufficient_n`；
3. 示例 n 与"周期长度 × 轮数 × 12"逐条自洽（M2 612 / M3 3318 / M4 408）；
4. AC6 字面扫描通过（`economic_years` 被豁免或已改名）；
5. AC22 所需字段在产物中直接可读（`length_ratios`），前端零除法；
6. `not_run` 的产生条件与 `overall` 聚合规则成文。

---

## 五 · 评审结论

- **方向**：四组映射（康波 × 长周期 / 库兹涅茨 × Hale / 朱格拉 × Schwabe / 库存 × ENSO）成立，`comparison` 与 AC6 的冲突面已被识别且可收敛。
- **阻断**：P0-1 / P0-2 / P0-4 属 schema 缺字段，必须先改 SPEC；P0-3 属示例数值硬伤，改文档即可。
- **建议**：按本报告修 v0.5，复评上述 6 条 → P0 = 0 → 再出 Plan（Q3b 含 Hale / ONI 采集，M1 数据源单列为阻塞项）。
