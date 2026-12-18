# GR-F5 自动证据生成 — 五维验收报告

- 验收时间：2026-12-14 01:40 CST
- 验收对象：washout 三库 `record_case` 与 23 `ReverseCaseStore.add_case` 在未显式传入 admission 时自动生成 GR-F5 证据
- 关联 SPEC：`1-ARCHITECTURE/SPEC-DUAL-GUARDRAIL-AUTONOMOUS-EVOLUTION-v0.1.md` §8 GR-F5
- 关联操作规范：`1-ARCHITECTURE/skills/evolution-case-ingest/SKILL.md` §3.5
- 工作区状态：本地未 commit / 未 push；本报告只覆盖声明的 GR-F5 范围

## 1. 验收结论

**本轮范围内通过。** 自动证据可让完整的新案例经真实 45 门禁裁决后入库；近重复、盈亏不一致、未闭环 outcome、非有限或越界置信度/盈亏均被拒，拒绝前后案例库大小不变；pass 审计保留四维 evidence 与四禁入声明。

该结论不等于全仓回归通过，也不等于已完成交易所级成交核验或所有案例写入口接入。

## 2. 实现范围

| 文件 | 本轮行为 |
|---|---|
| `1-ARCHITECTURE/dreamos/evolution/case_admission.py` | `build_case_admission()`：字段/时间/reward=pnl 一致性、可选外部已实现盈亏核对、特征完整度、KNN 查重、序列化成本；KNN 异常或非空库零邻居不冒充“无重复”；pass 审计追加完整证据与禁入声明 |
| `washout_classifier.py` / `washout_reversal_genome.py` / `pump_dump_reversal_genome.py` | `admission=None` 时自动生成；支持可选 `realized_pnl_pct` / `fill_ref`；反转与泵 dump 按实际 5 个特征考核；`AdmissionDenied` 不被 FAIL-OPEN 吞掉 |
| washout 三个 case library | 库级 `add()` 仍要求显式 admission，不隐式生成；先裁决后修改内存/JSON |
| `23-.../engines/gr_f5_adapter.py` | `build_reverse_case_admission()`：错误维度、根因、置信度、闭环 outcome、预期/实际盈亏、同错误维度组合查重与成本；非有限或越界置信度、非有限预期/实际盈亏判正确性 0 分 |
| `23-.../engines/reverse_case_store.py` | `admission=None` 时基于当前案例库自动生成；显式 `{}` 仍为无效记录；先裁决后 append/save |
| 测试与夹具 | 自动证据、真实 CLI、三库/record_case/genome、拒绝不写、审计字段、非法数值；合成检索/权重测试显式绕过门禁，生产默认路径不放行 |

## 3. 五维证据矩阵

| 维度 | 状态 | 证据 |
|---|---|---|
| 症状复测 | ✅ | `repro_after.log`：DreamOS `record_case_auto_evidence_pass`、`duplicate_denied`、`pnl_mismatch_denied`；23 侧 `reverse_auto_pass`、`reverse_duplicate_denied`、`reverse_unclosed_denied`、`reverse_nonfinite_confidence_denied`、`reverse_nonfinite_pnl_denied`。最终复跑 exit=0 |
| 日志/产物证据（强制） | ✅ | 真实 45 CLI 裁决后，临时库案例与 `washout.admission.jsonl` 均只有 1 条；审计含 `correctness/reusability/incremental/cost` 原始 evidence、scores 与 forbidden。SPEC §8 → SKILL §3.5 → `build_case_admission` → 真实 CLI → JSON/JSONL 链路一致 |
| 回归测试 | ✅ | `test.log`：DreamOS **31 passed**；23 侧 **34 passed**；memory_l4 12 个相关套件 **188 passed, 6 warnings**；45 `test_reflection_gate.py` **13 passed**。合计 **266 passed / 0 failed**，各套件 exit=0 |
| 影响面 | ✅ | `fix.diff` 为声明的 16 个代码/测试文件；`change-scope.txt` 另列 5 个文档/台账/旧验收报告。scoped `git diff --check` 通过；未把工作区其他无关改动纳入本范围 |
| 边界验证 | ✅ | 近重复、同 id 更新、KNN FAIL-OPEN 空结果、reward/pnl 不一致、特征不足、成本随体积变化、未闭环 outcome、同维重复、新维度组合、NaN/Inf/越界置信度、NaN 盈亏、显式空 admission 均有测试或端到端证据 |

静态检查：`ruff check` 通过；`black --check` 13 个相关 Python 文件无需改格式，均 exit=0。6 条 warning 为既有 `datetime.utcnow()` DeprecationWarning，不是失败。

## 4. 关键实测值

- DreamOS 首案提供合成外部盈亏 `0.03002`，案例 pnl=`0.03`：偏差 `0.000020≤0.0005`，correctness=1.0；reusability=1.0，incremental=0.9，cost=1.0，真实门禁 pass。
- 同特征新 case_id：incremental=0，门禁 rc=2，原因 `f5_dim_below_threshold:incremental=0<0.6`，库长度保持 1。
- 外部 realized=-0.02 对案例 pnl=+0.03：correctness=0，rc=2，库长度保持 1。
- 23 首案预期/实际盈亏一致：pass 并持久化；相同 wrong_dimensions 组合、空 outcome、NaN confidence、NaN realized pnl 均 rc=2，库长度保持 1。
- 审计 evidence 包含：`外部已实现盈亏一致（偏差 0.000020≤0.0005）；回执 synthetic-fill-final`。该回执是**合成测试标识**，不是真实交易所凭证。

## 5. 过程异常与处置（不裁剪日志）

`repro_after.log` 前半段保留了一次 23 验收脚本失败（`reverse_final_e2e_exit=1`）。原因是验收脚本按位置构造 `ReverseDeriveResult`，使 `confidence` 错位为列表，门禁据此判 correctness=0；这是测试夹具参数错误，不是生产写入回归。随后改用关键字参数重跑，全部 observed 场景与持久化断言通过；失败段未删除。

## 6. 红旗、限制与后续

- **无本轮范围内的阻塞红旗。** 未运行全仓测试；23 `tests/` 全目录此前存在与本次无关的 `test_close_size_unknown_does_not_dispatch` 失败，本报告不声称其已修复。
- **外部回执尚未由生产平仓链路自动传入**：`record_case` 已提供 `realized_pnl_pct` / `fill_ref` 参数，但现有调用点未传时 correctness=0.80；下一步需从真实成交/平仓回执链路接入。
- **四禁入不是自动检测项**：默认全 `False` 仅表示调用方未主张禁入，不代表机器证明不触发。若内容实际为过程轨迹、SSoT 已承载或可逆向知识，调用方必须显式声明 `True`。
- **覆盖边界**：29 `EventCaseLibrary`、34 训练样本、认知库 `record` 尚未接入；23 reverse store 暂无独立 admission JSONL，当前持久化的是案例本身。
- 自动“增量”对 washout 基于特征距离，对 23 基于 wrong_dimensions 组合，只代表已定义的机器查重口径，不证明理论原创性或跨场景因果价值。

## 7. 复现命令

```bash
cd 1-ARCHITECTURE
python3 -m pytest dreamos/tests/test_case_admission.py \
  dreamos/tests/test_case_library_admission.py -o addopts='' -q

cd ../23-四层闭环自进化交易架构
python3 -m pytest tests/test_reverse_case_admission.py \
  tests/test_reverse_case_store.py \
  dreambuddy_evolution/tests/test_auto_weight_adjuster.py -o addopts='' -q

cd ../11-易经推理系统/scripts/memory_l4
python3 -m pytest tests/test_case_library_persistence.py \
  tests/test_washout_reversal_case_library.py \
  tests/test_pump_dump_reversal_case_library.py \
  tests/test_washout_reversal_genome.py \
  tests/test_pump_dump_reversal_genome.py \
  tests/test_washout_w4.py tests/test_reward_feedback.py \
  tests/test_washout_reversal_wireup.py tests/test_washout_w5.py \
  tests/test_w5_washout_backtest.py tests/test_w5_washout_entry_accuracy.py \
  tests/test_w5_washout_entry_signal_enhanced.py -o addopts='' -q

cd ../../../45-评测系统
python3 -m pytest tests/unit/test_reflection_gate.py -o addopts='' -q
```

完整输出见 `test.log`；较早一轮矩阵保留为 `test-initial.log`。端到端输出见 `repro_after.log`，scoped 改动见 `fix.diff` / `change-scope.txt`。
