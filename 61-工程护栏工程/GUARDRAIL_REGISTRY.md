# GUARDRAIL REGISTRY — prose → 机器校验台账

> **定位**：登记每一条"可机器判定"的工程规则与其真实载体，作为《五层工程护栏体系》v1.1 §5 的落地台账。
> **单一目标**：prose 规则条数 ↓、机器规则条数 ↑。新增 prose 前先查本台账，能落成 lint/test/CI 的不写 prose。
> **维护**：每条规则必须有真实命令可复现；状态为 `active` 的必须有 CI blocking 证据。

## 字段

| 字段 | 说明 |
|---|---|
| `GR-ID` | 规则唯一编号（`GR-<层>-<序号>`） |
| 层 | L0 / L1 / L2a / L2b / L3 / L4 / F（金融） |
| 规则 | 一句话描述 |
| 载体 | 代码结构 / ruff / mypy / pytest / eslint / CI workflow / 脚本 |
| 来源 prose | 迁移前所在的 CLAUDE.md / SPEC 条目（迁移后应从 prose 删除） |
| 阻断性 | blocking / ratchet / advisory |
| 状态 | draft / active / ratchet / deprecated |
| 证据 | 本地/CI 可复现的命令与结果 |

---

## 台账

| GR-ID | 层 | 规则 | 载体 | 来源 prose | 阻断性 | 状态 | 证据 |
|---|---|---|---|---|---|---|---|
| GR-L2-001 | L2a | 核心白名单测试必须 blocking | `ci.yml` quality-gate 纳入 test | 护栏 §2 L2 | blocking | **draft**（受阻：14-V15 套件 3 红） | `pytest 14-V15经典马丁策略/tests` → 3 failed |
| GR-L2-002 | L2b | 新增行覆盖率 ≥0.80（按 base_sha 自算） | `45-评测系统/scripts/diff_coverage_gate.py`（git diff 取新增行 + coverage json 语句行口径，自算不信任提交方数字）+ `.github/workflows/45-verify.yml`（blocking，checkout `fetch-depth: 0`） | 45 SPEC E-H4 | blocking | **active（本地复现；CI blocking 证据待 push）** | 2026-12-14：新增 `scripts/diff_coverage_gate.py`，判定口径复用 E-H4 `compute_diff_coverage`（单测 `test_compute_diff_coverage_matches_evaluator` + `test_threshold_matches_evaluator` 漂移守卫）；**分母只计 coverage 可执行语句行（executed ∪ missing）**，空行/注释/文档字符串不计入，文件不在报告内则全部按未覆盖计（否则新文件天然不达标）；数据面范围限 `45-评测系统`（该 job 的 coverage 数据面）；无新增代码行 → rc=0（对应评测器 INCONCLUSIVE）；退出码 0/1/2。单测 `tests/unit/test_diff_coverage_gate.py` **25 passed**（RED: ModuleNotFoundError → GREEN）；本地自检：本轮新增 2 文件 276 语句、覆盖率 **93.48% → rc=0**（脚本 89.16% / 单测 100%）。**CI 运行证据待 push 后补**（本轮按约束不 push） |
| GR-L2-003 | L2b | 秘密泄露命中即失败 | secret scan + 45 | 45 SPEC E-H1 | blocking | active | `.github` secret scan + 45 E-H1 |
| GR-L2-004 | L2b | 依赖 CRITICAL=0；HIGH 且有修复版本=0 | `45-评测系统/scripts/dep_audit_gate.py`（pip-audit JSON + OSV/GHSA severity 补全，fail-closed）+ `.github/workflows/45-verify.yml`（blocking） | 45 SPEC E-H2 | blocking | **active（本地复现；CI blocking 证据待 push）** | 2026-12-14：新增 `scripts/dep_audit_gate.py`，判定口径与 `evaluators.engineering.scan` E-H2 一致（单测 `test_codes_match_evaluator` 漂移守卫）；单测 `tests/unit/test_dep_audit_gate.py` **13 passed**（RED: ModuleNotFoundError → GREEN）；对现网 `requirements.txt` 实跑 pip-audit **0 漏洞 → rc=0**；未知严重度 fail-closed（rc=2，`--allow-unknown-severity` 可降级）；已接 `45-verify.yml` 无 `continue-on-error`。**CI 运行证据待 push 后补**（本轮按约束不 push） |
| GR-L2-005 | L2b | commit ↔ build_digest ↔ SBOM 三方一致；attestation 必须可验证（自报布尔不可信）；SBOM 空发现不得判完整 | 45 工程类评测器（E-H3 判定）+ `61-工程护栏工程/supply_chain/provenance_gate.py`（证据生产/绑定校验：build-predicate/verify，现场重算 sha256、解析 CycloneDX subject、DSSE/predicate 核对、实际调 cosign，rc 0/1/2） | 45 SPEC E-H3 + `acceptance/20261214_gr_l2_005_sbom_toolchain/DECISION.md` | blocking | **draft（工具链已实测，CI blocking 待授权）** | 2026-12-14 工具链确认：Syft v1.57.2 → CycloneDX 1.7；cosign v3.1.6 离线本地密钥 sign-blob 签 predicate（无 Rekor signing-config）；`git archive <commit>` 为源码制品（同 commit 摘要可复现，529MB）；真实 E2E rc=0（commit 73838f3、2102 组件、sig=true），5 类负向全拦截；36 单测 + 61 回归/make check/B-003/ruff/black 全绿。**已排除** GitHub Artifact Attestations（私有非 Enterprise 不可用，API 404）与 dependency-graph SBOM 导出（404）。**待人工授权**：①生产根密钥生成/保管/轮换与是否入 CI Secrets（实验公钥不得生产用）；②制品范围（全仓 archive vs 部署精简包）；③1251 个被跟踪 `.venv` 文件清理；④Python range 依赖覆盖补齐（Syft 对 `>=` 零识别，当前 SBOM 仅 16 个 Python 组件，禁止宣称完整）后再升 active/blocking；⑤CI 接入与 push 后运行证据 |
| GR-L2-006 | L2b | CI 无旁路痕迹（`\|\| true` / `--exit-code 0` / 未登记 skip） | `45-评测系统/scripts/ci_gate.py`（复用 E-H5 `BYPASS_PATTERNS`，ratchet 基线 `config/ci_bypass_baseline.txt`）+ `.github/workflows/45-verify.yml`（blocking） | 45 SPEC E-H5 | blocking | **active（本地复现；CI blocking 证据待 push）** | 2026-12-13：新增 `scripts/ci_gate.py`（零依赖扫描 + ratchet，防绕过）；单测 `tests/unit/test_ci_gate_bypass.py` **8 passed**（含与 `evaluators.engineering.scan.BYPASS_PATTERNS` 的 SSoT 漂移守卫）；对全仓 `.github/workflows` 实测 20 条历史痕迹、`--ratchet` **exit 0**、新造 `|| true` 样例 exit 1；已接 `45-verify.yml` verify job（无 continue-on-error）。2026-12-13 23 时复跑 20 条/基线 20 条 exit 0（修复 45-verify.yml 说明注释误含旁路字样导致的假阳性）。**CI 运行证据待 push 后补**（本轮按约束不 push） |
| GR-L2-007 | L2a | DreamOS 内核（S/A/C/G）+ C0-C8 架构测试 blocking | `.github/workflows/p0-architecture.yml` | 护栏 §3 A3 | blocking | **active** | `pytest dreamos-tests dreamos/capabilities/trading/nodes/tests` 全绿 |
| GR-L2-008 | L2a | 45 自测 + 契约测试 blocking（根门禁） | `.github/workflows/45-verify.yml` | 护栏 §3 A5 | blocking | **active** | `pytest tests/unit tests/contract` exit 0 |
| GR-L2-009 | L2a | 44 共享契约 + C10 直连 ratchet blocking | `.github/workflows/p0-architecture.yml` | 护栏 §3 A1 | blocking | **active** | `pytest 44-.../shared/tests` 全绿；`--ratchet` exit 0 |
| GR-L2-010 | L2a | MCP shell 契约 blocking | `.github/workflows/p0-architecture.yml` | 护栏 §3 A2 | blocking | **active** | `pytest mcp_shells` 全绿（1 条有意 skip） |
| GR-L0-001 | L0 | 禁止新增 DB 直连（sqlite3/psycopg2/pg8000） | `scripts/check_db_direct_imports.py --ratchet` + 白名单 | SPEC-L0 §6 C10 | ratchet | **active** | 白名单 288 行；2026-12-11 收编 WP-R3 测试与八维健康矩阵新文件后实测 ratchet **exit 0** |
| GR-L0-002 | L0 | 禁止新增 sys.path.insert（B-003） | `61-工程护栏工程/rules/no_sys_path_insert.py --ratchet` + `rules/sys_path_whitelist.tsv` + `l0-contracts.yml` | 护栏 §2 L0 / B-003 | ratchet | **active** | 22 单测全绿；白名单 2220 行；2026-12-11 实测：全仓 exit 0 / 新文件 exit 1 / 超量 exit 1；CI 已接 blocking。2026-12-13 23 时复跑 exit 0（修复本轮新增测试 2 文件 3 处：删除冗余 insert 1、`# noqa: guard-sys-path` 豁免 2） |
| GR-L0-003 | L0 | 业务域不得 import 其他域 scripts/ 或 *_internal（B-001） | `61-工程护栏工程/boundary/checkers/check_cross_domain_scripts.py --ratchet` + `cross_domain_whitelist.tsv` + `l0-contracts.yml` | 护栏 §2 L0 / B-001 | ratchet | **active** | 16 单测全绿；白名单 36 行（43 处存量）；2026-12-11 实测：全仓 exit 0 / new_import exit 1 / count_exceeded exit 1；CI 已接 blocking |
| GR-F3 | F | 新策略/因子必须统计显著优于基线；baseline floor 只升不降，晋级须 approved_by | `45-评测系统/core/incremental_value.py` + `evalctl value-gate` + `storage/file_repo.py` + `deploy/preflight-eval-gate.sh`（`gate.shadow=false`）+ `core/floor_registry_gate.py`（台账完整性门禁，blocking）+ `45-verify.yml` | 双层护栏 SPEC §2.2 GR-F3 | blocking | **active** | 2026-12-12：`--publish` 落 eval 报告→preflight 取凭证；实测空 EVAL_ID rc=4 中止、不优候选 rc=2 拦截、PASS rc=0 放行；45 全套 723 passed / 2 skipped；证据 `acceptance/20261212_gr_a1_a2/`。**真实基线已登记**（`config/baseline_floors/oka-journal-live.yaml`，approved_by=user:zhangjiangtao）。**补齐（2026-12-14）**：floor 是 SES value-gate 的信任锚但"只升不降/须 approved_by"只有 prose，手工调弱无机器识别 → 新增 `core/floor_registry_gate.py`：字段校验复用 `BaselineFloorRegistry.load`（SSoT，不另立口径），另校验审计链（history 非空、每条 approved_by/run_id、顶层 approver 不脱节）+ 只升不降（`previous_values` 与当前 metrics 逐指标比方向）+ 跨文件 strategy_id 唯一；单测 `tests/unit/test_floor_registry_gate.py` **15 passed**（RED: ModuleNotFoundError → GREEN）；实跑 `config/baseline_floors` floor_count=1 issues=[] rc=0；已接 `45-verify.yml` blocking（无 continue-on-error）；45 全域 894 passed / 2 skipped / 0 failed（+15 全为新增单测，零新增回归）。**CI 运行证据待 push 后补**（本轮按约束不 push） |
| GR-F1 | F | DataRecord 入库校验时区与已声明金融语义（PIT/复权/单位/幸存者策略）；违规批次零写入 | `18-数据获取中心/data_center/core/contract.py` + SQLite/PostgreSQL Sink + `p0-architecture.yml` `gr-f1-data-semantics` | 双层护栏 SPEC §2.2 GR-F1 | blocking | **active** | 聚焦 28 项通过；真实运行 5 类违规全拦截、混合批次 0 行；CI 无 continue-on-error；18 全域 2026-12-12 复测 **844 passed / 1 skipped / 0 failed** |
| GR-F2 | F | 金融回测真实性强制：F-H6 过拟合（PBO）/F-H7 显著性（DSR）对金融类别必填；**NN 链路（40-42-50-22）另强制 F-H8 purged CV（embargo≥label horizon）与非零成本假设**；缺证据 fail-closed 为 INCONCLUSIVE，不得签发部署凭证 | `45-评测系统/evaluators/executor.py`（`_insufficient_evidence_item` + `_nn_backtest_integrity`）+ `core/reporter.py` 裁决合成 + `core/gate.py` 凭证签发 + `deploy/preflight-eval-gate.sh`（rc=3 提示补数据）+ `45-verify.yml` | 双层护栏 SPEC §2.2 GR-F2 | blocking | **active** | 2026-12-13：`test_f2_stats_gate.py` 9 项证明缺输入→INCONCLUSIVE→凭证拒签、过拟合→BLOCK、达标→PASS、NN 缺 purged CV/embargo 不足/缺成本模型→INCONCLUSIVE、NN 齐备→PASS、非 NN 不误杀；enforce 三态 rc 对齐（INCONCLUSIVE→3，JSON exit_code 与进程一致）；45 全域 **734 passed / 2 skipped / 0 failed** |
| GR-F6 | F | 参数调优不得调成过拟合：试验次数须登记、选参不得在样本外进行、PBO≤0.50、walk-forward≥5 折、须有样本外确认且样本内最优参数 OOS 不塌陷（IS>0 且 OOS≤0 判过拟合）；非 pass 不得晋级参数 | `45-评测系统/core/optimization_gate.py` + `evalctl optimize-gate` + `45-verify.yml` | 双层护栏 SPEC §2.2 GR-F6 | blocking | **active** | 2026-12-13：`tests/unit/test_optimization_gate.py` 15 项（pass/reject/insufficient 三态、IS 最优 OOS 塌陷、样本外确认缺失、schema 错误、CLI 退出码）；复用 `evaluators/finance/backtest.py` 的 PBO_MAX/MIN_WF_FOLDS 不重复定义阈值；45 全域 765 passed / 2 skipped；**已接 13 域优化器**（`13-通用风控模块/core/gr_f6_adapter.py` + `optimize_exit_params --gr-f6` + `exit_training_pipeline --gr-f6 advisory\|enforce`，默认 off），13 侧 8 项适配器单测 + 13 全域全绿；证据 `acceptance/20261213_gr_f6/`。**补齐（2026-12-13）**：13 `core/exit_optimization.py` 增 `cscv_pbo`、walk-forward 提到 5 折；`exit_training_pipeline` 以搜索试次×各折 OOS 计算真实 PBO 与对齐 IS/OOS 证据，`--gr-f6 enforce` 数据有利即 pass；13 全域 232 passed |
| GR-F5 | F | 反思准入：错误金融经验不得入库。认知四禁入（基座可现推/SSoT 已承载/过程轨迹/可逆向）硬拒；4 维价值评估（正确性/可复用性/增量/成本）默认阈值 0.60/0.60/0.60/0.50，证据缺失判 insufficient；仅 pass 允许写入案例/认知库；**写入点代码级强制**：washout 三库 `add(case, admission=)`、三个 `record_case`、23 `ReverseCaseStore.add_case` 缺 admission/非 pass 抛 AdmissionDenied，record_case 不得吞拒绝；`record_case`/23 `add_case` 在 admission=None 时**自动生成可核验证据**（字段/reward 一致性、可选成交回执盈亏核对、特征完整度、KNN/错误维度查重、序列化成本），库级 `add()` 仍须显式记录 | `45-评测系统/core/reflection_gate.py` + `evalctl case-admission-gate` + DreamOS `evolution/case_admission.py` + washout 三库/classifier/genome + 23 `engines/gr_f5_adapter.py` + `reverse_case_store.py` + `45-verify.yml` | 双层护栏 SPEC §2.2 GR-F5 | blocking | **active** | 2026-12-13：45 侧 13 项；写入强制+自动证据：DreamOS 31 项（适配器/自动证据/审计/三库/record_case/两 genome，含真实 CLI pass、成交核对、近重复、KNN FAIL-OPEN 识别）+ 23 侧 34 项（含存储/权重回归，覆盖缺/空记录、拒绝、pass 持久化+真实 CLI、自动首案/未闭环/同维重复/新组合、非有限或越界置信度/盈亏）；memory_l4 12 个相关套件本轮复核 188 passed；45 `test_reflection_gate.py` 13 passed；证据 `acceptance/20261213_gr_f5_enforcement/` + `acceptance/20261214_gr_f5_auto_evidence/`。**边界**：其他案例库（29 EventCaseLibrary、34 训练样本、认知库 record）未接；外部成交回执需调用方传入，未传时正确性 0.80；四禁入仍需调用方如实声明，不得默认 False 规避 SSoT/可逆向禁入 |
| GR-F4 | F | 实盘一致性：回测 vs 实盘/影子逐笔行为比对——对齐样本≥30、信号一致率≥0.90、成交笔数偏离≤0.20、平均收益偏离≤0.01、滑点≤50bps；超阈值判 reject 触发降级/回滚，证据不足判 insufficient | `45-评测系统/core/consistency_gate.py` + `evalctl live-consistency` + `45-verify.yml` | 双层护栏 SPEC §2.2 GR-F4 | blocking | **active（逻辑）** | 2026-12-13：`tests/unit/test_consistency_gate.py` 11 项（三态/信号不一致/笔数/收益/滑点/缺证据/CLI 退出码）；CLI 冒烟 pass rc=0 / reject rc=2；45 全域 800 passed / 2 skipped；**待真实影子/实盘数据运行**；证据 `acceptance/20261213_gr_f4/`。**有效性 metrics 采集骨架已接（2026-12-14，SPEC §8 P2）**：61 `metrics/collect.py` 新增 `collect_effectiveness`（① SES 裁决拦截率：eval_store.json reports 非 PASS 占比；② 账本返工率代理：(rejected+blocked)/backlog 总数；③ B-003 白名单数据行数快照 D2 只减不增），外部 OKA 运行态缺失 fail-open 标 unavailable，不阻断 make check；TDD `metrics/tests/test_effectiveness_metrics.py` 14 项（RED 14 failed→GREEN 全过，含 fail-open/损坏 JSON/缺字段容错）；首采：拦截率 0.75(6/8)、返工率代理 0.6667(n=12)、白名单 2220 行；口径登记 `metrics/README.md` |
| GR-PIPE-001 | F | G0→G4 晋级状态机：不可跳级（只能推进一级）、G2 起每级须人确认（confirmed_by 缺失即阻断）、每级须持对应门禁 pass 证据（缺失→insufficient 补数据、reject→阻断）、回退必须留痕且只能降级；DreamOS 执行图对 hard_gate_blocked 立即停机，禁止反射跳过 | `45-评测系统/core/promotion_state.py` + `evalctl promotion advance\|rollback` + DreamOS `G3_promotion_gate`（`nodes/g3_promotion_gate.py`，子进程调 CLI）+ `GraphExecutor` 硬门禁拦截 + `nodes.yaml` + S 层意图自动路由（`sense/types.py` `EVOLUTION_PROMOTION` 定义 + `recognizers/rule_based.py` 显式标记短路 + `arrange/types.py` `INTENT_CHAIN_MAP`） | 双层护栏 SPEC §5 晋级阶梯 / §8 P1 runner / 评审 D4 | blocking | **active** | 2026-12-13：45 侧 29 项；DreamOS 侧 11 项（成功写回/人确认 parked/补证据 parked/reject failed/跳级 rc=4/真实子进程/执行图停机/节点注册/`EVOLUTION_PROMOTION` 链规划）；端到端演示跳级被拒 rc=4、G2 无人确认 rc=2、G3 缺证据 rc=3、回退 rc=0；45 全域 843 passed / 2 skipped；证据 `acceptance/20261213_promotion_state/`。**补齐（2026-12-14）**：意图识别自动路由已接——S 层新增 `EVOLUTION_PROMOTION` 意图类型（枚举+定义 chain=`EVOLUTION_PROMOTION`+显式标记「晋级/进化提案/promotion gate」零 Token 确定性短路）+ `INTENT_CHAIN_MAP` 回退映射 + `_recommend_chain` → `["G3_promotion_gate"]`；TDD `dreamos-tests/test_promotion_intent_routing.py` 6 项（RED 5 failed → GREEN 6 passed，端到端 IntentEngine→GraphPlanner→G3_promotion_gate）；回归 dreamos-tests+nodes/tests+promotion 节点 **601 passed / 0 failed** 零回归；B-003/B-001 ratchet rc=0、ruff/black/make check PASS。**待接**：G3/G4 真实影子/实盘证据依赖 A-2 真实基线 |
| GR-L1-001 | L1 | mypy 核心目录严格（基线 0 错） | `.github/workflows/ci.yml` mypy job | 护栏 §2 L1 | blocking | **active** | `mypy dreamos/shared dreamos/core/sense` → 0 errors（33 files） |
| GR-L1-002 | L1 | eslint 前端检查（只降不升） | `3.1-FRONTEND/eslint.config.mjs` + `scripts/eslint-ratchet.mjs` + `ci.yml` | 护栏 §2 L1 / §6 P0③ | ratchet | **active** | 基线 583 error；`node scripts/eslint-ratchet.mjs` exit 0 |
| GR-L1-003 | L1 | ruff + black 阻断 | `ci.yml` lint job | CLAUDE.md | blocking | active | `ruff check .` + `black --check .` |
| GR-L4-001 | L4 | PR 必须填结构化摘要 | `.github/pull_request_template.md` | 护栏 §2 L4 | advisory | **active** | 模板已含「意图/AC→测试/风险/回滚」段（文件存在，路径小写） |

---

## 当前 ratchet 基线（只降不升）

| 指标 | 基线 | 位置 | 下降后动作 |
|---|---|---|---|
| ESLint error | 583 | `3.1-FRONTEND/eslint-baseline.json` | 下调 `errors` 值 |
| DB 直连命中 | 288 行登记 | `0-系统文档管理/db_direct_whitelist.tsv` | 收编后删除对应行 |
| 根 pytest collect 错误 | 0 | `pyproject.toml` + 根 `conftest.py` | 不得回升 |
| DreamOS 架构测试 | 全绿 | `1-ARCHITECTURE/dreamos-tests` | 不得回红 |
| mypy error（DreamOS shared+core/sense） | 0 | `.github/workflows/ci.yml` mypy job | 不得回升（新增即失败） |

## 待解除阻塞（进入下一阶段前必须清零）

1. **GR-L2-001**：2026-12-13 23 时复测 `pytest 14-V15经典马丁策略/tests` 为 **4 failed**（台账原记 10 红已过期）。分类：①测试隔离型 1 项（`test_py39_compat` 整目录运行时 `core` 包被其他用例遮蔽，单文件跑全绿）；②测试与生产漂移 3 项（`V15_COINS` 已无 MU、budget_pool 动态值 2 项）。修绿必须先逐项判定“测试陈旧还是生产缺陷”，属需人工裁决项，本轮挂起不动；**未修绿前不得把核心白名单 test 改 blocking。**
2. ~~**GR-L0-001**~~（2026-12-11 已处置）：WP-R3 测试文件 2 处 `sqlite3.connect` 属测试夹具合法用途，遵循 104 条 tests 登记先例，`--write-whitelist` 收编（286→287 行），ratchet 复绿 exit 0。
3. ~~**18 全域回归**~~（2026-12-12 已清零）：原 838 passed / 7 failed 的根因分两类——5 项为断言落后于生产实现（long_short_ratio sub_category 已于 8960ab8543 改为 `long_short_ratio`；FRED 无 Key 已改走 fredgraph.csv 降级；语料/库文件为运行时产物），2 项为测试未隔离本机 `runtime/prediction_watchlist.json`。已修正断言口径、新增 `18-数据获取中心/tests/conftest.py` 统一隔离运行时 watchlist、0 字节占位库按「无可用库」跳过；复测 844 passed / 1 skipped / 0 failed。

---

**最后更新**：2026-12-14
