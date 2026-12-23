# ENGINEERING_INDEX — 64-模型训练体系

> 文件级索引。每个文件的职责、状态、对应 SPEC 章节。
> 更新日期：2026-12-23 · 分支：`main`

## contracts/

| 文件 | 职责 | SPEC |
|---|---|---|
| `training_spec.v1.json` | 训练口径契约：数据/切分/校准/指标/准入/requires_context | §5.1、§13 G1–G5 |
| `model_manifest.v1.json` | 模型注册契约（model card）：tier/held_out/promotion_state/live_allowed | §5.2、§15.2 |
| `run_record.v1.json` | 单次运行留痕；`failed` 强制 `blocking_reason`；`program_id` 为 P2 预留 | §5.3、§17.6 |
| `training_proposal.v1.json` | 提案契约：`falsify_condition` + `expected_direction` + `pre_registered=true` 强制 | §16.3 |
| `sandbox_run.v1.json` | 沙箱执行留痕：patch_hash / worktree_ref / exit_code / duration_min | §16.3 |
| `verdict.v1.json` | 裁判结论：`n_trials≥1`、成对胜率、conclusion 三值、reason 必填 | §16.3、§16.4 |
| `critique.v1.json` | 审查意见：concerns[] 必须带 severity（low/medium/high） | §16.3 |
| `research_program.v1.json` | 研发程序：目标必须可判定（metric/target/direction）+ 预算 + 角色分派 + exit_criteria | §17.6 |
| `examples/*.example.json` | 八份最小样例，供契约自检与新人参考 | — |

## pipeline/

| 文件 | 职责 | 关键约束 |
|---|---|---|
| `split.py` | purge + embargo walk-forward 切分 | 事件级按天用**时间戳**隔离；K 线级按天必须给 `bar_seconds`；`origin_rolling` 留 `NotImplementedError` |
| `metrics.py` | brier（含权重）/ auc / direction_hit / balanced_accuracy / reliability_bins / paired_win_rate | 与 29 域 `_brier`、`_balanced_accuracy` 逐位一致（≤1e-9） |
| `registry.py` | 别名解析、切换历史、回退、审计告警、原子落盘 | 晋升只认别名；别名指向未登记模型直接报错 |
| `adapter_base.py` | 域内 adapter 契约（Protocol + `requires_context` 校验） | 64 只做胶水，不参与调参（C14） |
| `loop.py` | 闭环：负向查重 → 准入判定（改善/成本/成对胜率/多重比较校正）→ 台账 → 负向索引 → 候选登记 | 只产判定输入，不置 `live_allowed`、不动 `champion`；45 gate 非 PASS 时不登记 |
| `gate45.py` | 接 45 门禁：子进程调 `python -m api.cli gate --eval-id` | **退出码即契约**，与输出 verdict 冲突判 ERROR（fail-closed）；绝不解析日志 |
| `orchestrator.py` | L3 编排判定：样本增量 / 时间 / 漂移 / 人工四类触发 + 同 spec 24h 冷却 | 纯函数、不跑训练；漂移必须 `drift_confirmed=true` 才触发（未确认只提示"开验证单"，§15.6）；阈值只从 `criteria.lock.json` 读 |
| `monitor.py` | 三层监控：system→fallback、data→open_ticket、model→open_ticket+人工确认；含 PSI 原语 | 阈值版本化（criteria.lock 同源）；漂移不直接重训；未提供的指标视为无遥测跳过 |
| `snapshot.py` | S1 数据快照：内容哈希（顺序无关）+ 样本数/时间窗 + 与 spec 对拍 | 空样本/无标签/缺时间字段一律拒绝（C7 禁止造数据）；strict 下 `available_at < as_of` 直接拒 |
| `calibrate.py` | S4 通用校准：platt / isotonic(PAVA) / temperature + log_loss | 只允许 `fit_on=train_only`（C5）；单类样本拒绝；纯 Python 确定性，参数 JSON 可序列化 |
| `collab.py` | §16.3/§17.6 协作产物：proposal / sandbox_run / verdict / critique / program 语义校验 + proposal/program 台账（只增） | 预注册字段禁改（`prereg_guard`）；`n_trials≥1`；被拒提案必须写 `reject_reason`；目标不可判定拒启动 |

## adapters/

| 文件 | 职责 | 能力声明 |
|---|---|---|
| `domain29.py` | 29 事件驱动 M1 薄适配器：训练调 `scripts/retrain_m1_monthly.py`，推理调域根 `predict_m1.py`（全程子进程，禁 import 应用域） | `requires_context=()`；已知漂移：本地 booster 40 维 vs 特征构造 39/47 维，predict 以 rc=5 失败不产假分数 |

## registry/

| 文件 | 职责 |
|---|---|
| `model_registry.json` | 模型登记 + `champion`/`challenger` 别名（唯一晋升依据） |
| `experiment_ledger.jsonl` | 实验台账（只增不删，含被拒提案） |
| `negative_index.json` | 负向结论索引（跨域共享"试过不行"） |
| `criteria.lock.json` | 编排/监控阈值唯一版本源（`orchestrator` / `monitor` 两段 + 文件级 `version`）；改动必须升 version |

## scripts/

| 文件 | 职责 | 只读保证 |
|---|---|---|
| `register_backfill.py` | 7 域产物扫描 → registry 登记 + coverage 报告 | 扫描前后 sha256+mtime 快照对比，不一致即失败 |
| `verify_29_parity.py` | 29 域切分/指标对拍 → `parity_29_report.json` | 只读 29 产物；路径参数化（C26） |
| `pull_cloud_23.py` | 云端 23 域产物只读拉取 → `cloud_23_manifest.json` | 仅按清单取精确文件（禁 rsync）；拉取前/后远端清单二次比对；ckpt 只登记不拉本体 |
| `close_loop.py` | 闭环 CLI：读实验包 JSON → 判定并落台账 | 应用域只通过 CLI+JSON 交互（C25/C26）；退出码 0/3/4 区分 PASS/BLOCK/INCONCLUSIVE |
| `orchestrate.py` | 编排决策 CLI：读状态快照 → 输出 `should_run`/触发原因/冷却 | 纯决策不执行训练；退出码 0=应跑、2=不跑、1=输入错误 |
| `monitor_check.py` | 三层监控 CLI：读指标快照 → 分层判定 + 工单 | 退出码 0=全绿、2=有工单、1=输入错误；不重训、不外发告警 |

## tests/

| 文件 | 覆盖 |
|---|---|
| `test_contracts.py` | 三 Schema 必填/枚举/缺口字面量/29 只读映射可行性 |
| `test_split.py` | 隔离带、时间单调、embargo 单位、事件同日剔除 |
| `test_metrics.py` | 与 29 源码 AST 抽取比对 + 退化输入 |
| `test_parity_29.py` | 对拍报告结构、指标容差、隔离带、adapter 契约 |
| `test_registry_alias.py` | 别名解析/历史/回退/冲突告警/落盘往返 |
| `test_register_backfill.py` | 四维覆盖、缺口不臆造、dry-run 不写、只读快照 |
| `test_pull_cloud_23.py` | 清单解析（含横幅过滤）、稳定性比对、落盘 hash 校验 |
| `test_loop.py` | 负向查重、准入四判据、n_trials 校正、台账只追加、端到端闭环 |
| `test_adapter_29.py` | 契约合规、spec→CLI 参数映射、校准器/ horizon 越界拒绝、失败不静默、能力缺口显式 |
| `test_gate45.py` | 退出码权威性、冲突 fail-closed、wait 参数、闭环按 gate 结果决定是否登记 |
| `test_orchestrator.py` | 四类触发边界、24h 冷却与换 spec 放行、漂移需人工确认、非法输入拒绝、决策可复算、criteria.lock 版本透传 |
| `test_monitor.py` | 三层各自工单与动作、PSI 原语（同分布=0/偏移>0.25/非法输入）、阈值覆写生效、多层不互相吞 |
| `test_orchestration_cli.py` | 编排/监控 CLI 退出码契约（0/2/1）与 `--json` 输出 |
| `test_snapshot.py` | 空样本/无标签/缺时间拒绝、strict 防未来数据、哈希顺序无关与内容敏感、spec 对拍漂移检测 |
| `test_calibrate.py` | train_only 强制、单类拒绝、platt/isotonic/temperature 单调与有界、log_loss 改善、参数可序列化 |
| `test_collab.py` | 五份新 Schema 的 Draft2020 与样例校验、预注册禁改、n_trials/胜率/结论校验、program 目标可判定、台账只增与拒绝原因 |
| `conftest.py` | 按路径加载模块（规避中文目录名，守 B-003） |

## docs/

| 文件 | 类型 |
|---|---|
| `SPEC-64-训练体系-v0.1.md` | 规范（v0.6，C1–C26） |
| `DESIGN-64-training-arch.md` | 架构链路图（Mermaid） |
| `DESIGN-64-training-data.md` | 数据消费图（Mermaid） |
| `DESIGN-64-training-frontend.html` | 前端设计稿（P0 不实装） |
| `REVIEW-20261223-SPEC-64-三图评审.md` | 三图评审（R1–R3） |
| `RESEARCH-64-外部经验借鉴-v0.1.md` | 外部经验与取舍 |
| `reports/coverage_report.json` | 7 域四维覆盖率与缺口 |
| `reports/parity_29_report.json` | 29 对拍结果（max_diff=0.0） |
| `reports/cloud_23_manifest.json` | 云端 23 域只读拉取证据（4 文件 sha256 全验证 + 9 个 ckpt 锚点 + 稳定性比对） |

## 阶段状态

| 任务 | 状态 |
|---|---|
| T1 三契约 Schema | ✅ |
| T2 切分器 | ✅ |
| T3 指标 | ✅ |
| T4 29 对拍 + adapter 契约 | ✅ |
| T5 7 域只读登记 | ✅ |
| T6 registry 别名 | ✅ |
| T7 域登记与文档 | ✅ |
| T5b 23 域云端只读拉取 | ✅ 4 文件 sha256 全验证、9 ckpt 锚点、远端稳定 |
| 闭环（查重→判定→台账→登记） | ✅ P1.5 本地部分：CLI 可跑通，45 gate 走入参预留 |
| 29 薄 adapter（S1–S4 真实执行） | 🟡 train/evaluate/predict 三件就绪；本地产物维度漂移导致真实推理 rc=5（29 域待重训对齐） |
| 45 门禁通道 | ✅ 链路已验证：真实调用未知 eval_id 返回 ERROR/exit 4 并阻断登记 |
| P2 L3 编排（四类触发 + 24h 冷却） | ✅ `orchestrator.py` + `orchestrate.py`；阈值 `criteria.lock.json` 版本化；离线可复算 |
| P2 三层监控（system/data/model） | ✅ `monitor.py` + `monitor_check.py`；漂移只开验证单，model 工单要求人工确认后才重训 |
| P2 定时重训全链路 | 🟡 判定→训练→判定→台账→负向阻断已可串（CLI+JSON）；**定时器未注册**（部署动作需用户批准） |
| S1 数据快照与血缘 | ✅ `snapshot.py`（哈希顺序无关、C7 拒空、strict 防未来数据、与 spec 对拍） |
| S4 通用校准件 | ✅ `calibrate.py`（platt/isotonic/temperature，仅 train_only；域内特定方法不代实现） |
| §16.3 协作产物契约 | ✅ 4 份 Schema + `collab.py` 语义校验 + proposal 台账（预注册禁改、n_trials 必登、被拒留因） |
| §17.6 ResearchProgram 契约 | ✅ `research_program.v1.json` + `validate_program` + `append_program_ledger`（目标不可判定拒启动） |
| P3 逐域推广（34/40/11/14/23 adapter） | ⬜ 唯一剩余项：需逐域定位训练入口；29 域不在范围内（用户 2026-12-23 明确） |
| T4b 29 反向依赖通用实现 | ⬜ P1（需共享包骨架） |
