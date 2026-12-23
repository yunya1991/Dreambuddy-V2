# 64-模型训练体系（通用域）

> **定位**：系统内模型训练的**口径层**——契约、切分、指标、台账、编排。不实现任何业务模型。
> **状态**：P0–P2 主体完成（三契约 + 协作产物契约 / 快照 / 切分 / 校准 / 指标 / 台账 / 闭环 / 45 门禁 / L3 编排 / 三层监控；259 测试绿）；P3 逐域 adapter 未启动，29 域已在域内训练、不在 64 范围
> **分支**：`main`

## 一句话定位

各域（29/23/40/11/14/34/48）各自训练模型，但**口径各不相同**：切分方式、隔离带单位、指标定义、校准方法、门禁判据互不统一，导致「改善」常常只是口径差异，且同一个坑被不同域反复踩。

64 只做四件事：

1. **契约**：`training_spec` / `model_manifest` / `run_record` 三份主契约 + `training_proposal` / `sandbox_run` / `verdict` / `critique` / `research_program` 协作产物契约；
2. **共用件**：数据快照与血缘哈希、切分器、校准件（platt/isotonic/temperature）、指标、registry 别名解析；
3. **台账**：experiment_ledger / negative_index / proposal_ledger / program_ledger / coverage_report；
4. **编排与监控**：四类触发判定 + 同 spec 冷却 + system/data/model 三层监控（阈值版本化）。

**不做**：不训练模型、不实现 agent 运行时（归 59）、不做判定（归 45）、不碰各域数据。

## 边界（硬约束，详见 SPEC §18）

| 允许 | 禁止 |
|---|---|
| 定义口径与契约 | import 应用域（29/23/40/11/14/34/48） |
| 提供只读对拍脚本 | 以应用域产物作为运行前提 |
| 只写 `64/registry` 与 `64/docs/reports` | 写任何应用域文件、改生产表 |
| 通过 CLI + JSON 与应用域交互 | 自动合并 `main`、自动晋升模型 |

依赖方向单向：应用域 → 64 → 18/19/21/35/45。

## 目录

```
64-模型训练体系/
├── contracts/          主契约 3 份 + 协作产物契约 5 份 + examples（口径 SSoT）
├── pipeline/           snapshot / split / calibrate / metrics / registry / adapter_base / loop / gate45 / orchestrator / monitor / collab
├── registry/           model_registry（别名）/ experiment_ledger / negative_index / criteria.lock（阈值版本源）
├── scripts/            登记 / 对拍 / 云端只读拉取 / 闭环 / 编排决策 / 三层监控
├── tests/              259 项，全部只读
├── docs/               SPEC / 三图 / 评审 / 调研 / coverage_report
└── runtime/            中间产物（不入库）
```

## 快速使用

```bash
# 全部单测
python3 -m pytest 64-模型训练体系/tests -q

# 7 域只读登记（dry-run 不写 registry）
python3 64-模型训练体系/scripts/register_backfill.py --all --dry-run
python3 64-模型训练体系/scripts/register_backfill.py --all

# 29 域切分/指标对拍（只读，输出 parity_29_report.json）
python3 64-模型训练体系/scripts/verify_29_parity.py

# 闭环：实验包 JSON → 查重/判定/台账/登记（退出码 0/3/4）
python3 64-模型训练体系/scripts/close_loop.py --bundle /tmp/exp.json

# L3 编排：状态快照 → 该不该重训（退出码 0=跑 2=不跑 1=输入错）
python3 64-模型训练体系/scripts/orchestrate.py --state /tmp/orch_state.json

# 三层监控：指标快照 → 分层判定 + 工单（退出码 0=全绿 2=有工单）
python3 64-模型训练体系/scripts/monitor_check.py --metrics /tmp/monitor_metrics.json
```

Python 侧共用件（64 目录名非法包名，按路径加载模块，见 `tests/conftest.py`）：

```python
# S1 数据快照 + 血缘哈希；空样本/无标签直接抛错（C7）
snapshot = snapshot_mod.build_snapshot(records, dataset_id="29-events")
# S4 校准：只允许 train 段拟合（C5），platt / isotonic / temperature
calibration = calibrate_mod.fit("platt", train_probs, train_labels)
calibrated = calibrate_mod.apply(calibration, valid_probs)
```

## 关键文档

| 文档 | 内容 |
|---|---|
| [SPEC-64-训练体系-v0.1.md](docs/SPEC-64-训练体系-v0.1.md) | 唯一口径源：契约字段、五段流水线、异构性适配、协作协议、召唤入口、硬约束 C1–C26 |
| [DESIGN-64-training-arch.md](docs/DESIGN-64-training-arch.md) | 架构链路图（含 L4 协作协议层） |
| [DESIGN-64-training-data.md](docs/DESIGN-64-training-data.md) | 数据消费图（6 个产物键的 producer/consumer） |
| [REVIEW-20261223-SPEC-64-三图评审.md](docs/REVIEW-20261223-SPEC-64-三图评审.md) | 三图评审记录（R1–R3） |
| [RESEARCH-64-外部经验借鉴-v0.1.md](docs/RESEARCH-64-外部经验借鉴-v0.1.md) | SR 11-7 / MLOps / Anthropic 经验与取舍 |
| [PLAN-20261223-P0-只读登记与对拍-v0.1.md](PLAN-20261223-P0-只读登记与对拍-v0.1.md) | P0 任务分解与验收 |

## 工程约束

- 目录名含中文，不是合法 Python 包名 → 模块间**零 import**，测试用 `importlib` 按路径加载（不新增 `sys.path.insert`，守 61 护栏 B-003）；
- 缺失信息一律写字面量 `"unknown"`，禁止 `null` 与臆造；
- 台账只增不删，失败也入账。
