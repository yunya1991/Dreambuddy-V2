# GR-F5 代码级写入强制 — 落地报告

- 日期：2026-12-13
- 对象：GR-F5「反思准入门禁」此前仅 SKILL 文案约束，Python 写库可绕过
- 工作区：dreambuddy-v2（本地，未 commit）

## 1. 变更

| 文件 | 变更 |
|---|---|
| `1-ARCHITECTURE/dreamos/evolution/case_admission.py` | 新增共享准入器：记录 schema 本地预校验 → 子进程 `evalctl case-admission-gate` → 校验 rc/verdict/allowed 一致性；仅 pass 返回，其余抛 `AdmissionDenied`；pass 追加 `*.admission.jsonl` 审计 |
| `washout_case_library.py` / `washout_reversal_case_library.py` / `pump_dump_reversal_case_library.py` | `add(case, admission=None)`：类型检查后、改内存前裁决；缺记录/非 pass 不改变库、不保存 |
| `washout_classifier.py` / `washout_reversal_genome.py` / `pump_dump_reversal_genome.py` | `record_case(case, admission=None)` 透传；`except AdmissionDenied: raise`，不再被 FAIL-OPEN 吞掉 |
| `23-.../engines/gr_f5_adapter.py` | 23 侧同构适配器（兼容包导入与历史 sys.path 直导） |
| `23-.../engines/reverse_case_store.py` | `add_case(..., admission=...)`：有错误维度时先裁决再 append/save；显式记录的 `case_id` 优先；支持注入 verifier 便于测试（2026-12-14 起 `None` 表示自动生成） |
| `dreamos/tests/test_case_admission.py`、`test_case_library_admission.py` | 16+2 项：记录构造、缺维度/缺记录、pass/reject/insufficient/error、rc 与 verdict 不一致、真实 CLI、三库参数化、覆盖旧案例失败不变、record_case 不吞拒绝、case_id 不匹配 |
| `23/tests/test_reverse_case_admission.py` | 5 项：缺 admission、reject 不写、pass 持久化+重载、真实 CLI pass/四禁入 reject、无错误维度不调门禁 |
| `11/memory_l4/tests/conftest.py`、`23/.../tests/conftest.py`、`23/tests/test_reverse_case_store.py` | 合成案例测试显式放行写入（只 monkeypatch 各模块 `verify_admission`）；**生产默认不放行**，门禁由专门测试覆盖 |

## 2. 关键语义

1. **fail-closed（2026-12-13 初始口径）**：库级 `add(admission=None)` → `AdmissionDenied(3, admission_record_missing)`；维度缺 score/evidence、四禁入未声明 → rc=3；reject → rc=2；CLI 不可用/超时/JSON 损坏/rc 与 verdict 矛盾 → rc=4。**2026-12-14 起 `record_case` / 23 `add_case` 的 `None` 改为自动生成，生成结果非 pass 仍拒绝；库级 `add()` 的 `None` 语义不变。**
2. **先裁决后变更**：三库在移除旧 `case_id` 之前裁决，覆盖更新被拒时旧案例保留；reverse store 在 `append` 前裁决。
3. **拒绝不可 FAIL-OPEN**：三个 `record_case` 只对非准入异常保留原有 FAIL-OPEN。
4. **跨域合规**：不 import 45 内部模块、不新增 `sys.path.insert`；通过 `python -m api.cli`（cwd=45 域）+ 临时文件交换 JSON。
5. **读取不受影响**：`load()`/检索/KNN/统计不调用门禁，存量案例可继续使用；不提供静默绕过开关，历史回填须逐条过门禁。

## 3. 验证

- DreamOS：`test_case_admission.py` + `test_case_library_admission.py` → **18 passed**（含真实 CLI pass 与四禁入 reject）
- 23：`test_reverse_case_admission.py` + `test_reverse_case_store.py` + `test_auto_weight_adjuster.py` → **23 passed**
- memory_l4 相关 12 套件（持久化/三库/genome/classifier/reward/wireup/W4/W5）→ **169 passed**
- `ruff check` + `black --check` 15 个改动文件通过
- 详见 `test.log`

## 4. 已知边界 / 后续

- 尚未覆盖：29 `EventCaseLibrary.add_case`、34 训练样本 `TSHTTPTrainingExecutor.add_case`、认知库 `record` 写入。它们不属于本次 washout/逆向错误案例写入面，需各自定义 admission 证据后接入。
- ~~生产调用方（自动闭环）目前没有自动生成 4 维证据~~ **该限制已于 2026-12-14 补齐**：`record_case` / 23 `add_case` 在 `admission=None` 时自动生成可核验证据，库级 `add()` 与显式空记录仍 fail-closed；最新证据见 `../20261214_gr_f5_auto_evidence/report.md`。
- 23 `tests/` 全目录另有 `test_evolution_exit_loop.py::test_close_size_unknown_does_not_dispatch` 失败，隔离复现且不引用本次改动文件，属既有问题。
- 未 commit / 未 push。

## 5. 复现

```bash
cd 1-ARCHITECTURE && python3 -m pytest \
  dreamos/tests/test_case_admission.py \
  dreamos/tests/test_case_library_admission.py -v

cd 23-四层闭环自进化交易架构 && python3 -m pytest \
  tests/test_reverse_case_admission.py tests/test_reverse_case_store.py -v

cd 11-易经推理系统/scripts/memory_l4 && python3 -m pytest \
  tests/test_case_library_persistence.py \
  tests/test_washout_reversal_case_library.py \
  tests/test_pump_dump_reversal_case_library.py -v
```
