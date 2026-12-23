# 64-模型训练体系（通用域）

> **定位**：系统内模型训练的**口径层**——契约、切分、指标、台账、编排。不实现任何业务模型。
> **状态**：P0 进行中（T1–T6 已完成，T5b 云端拉取待做，T7 收尾）
> **分支**：`feat/64-training-system`

## 一句话定位

各域（29/23/40/11/14/34/48）各自训练模型，但**口径各不相同**：切分方式、隔离带单位、指标定义、校准方法、门禁判据互不统一，导致「改善」常常只是口径差异，且同一个坑被不同域反复踩。

64 只做三件事：

1. **契约**：`training_spec` / `model_manifest` / `run_record` 三份 JSON Schema；
2. **共用件**：切分器、指标、registry 别名解析；
3. **台账**：experiment_ledger / negative_index / coverage_report。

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
├── contracts/          三份 v1 JSON Schema + examples（口径 SSoT）
├── pipeline/           split.py / metrics.py / registry.py / adapter_base.py
├── registry/           model_registry.json（别名）/ experiment_ledger / negative_index
├── scripts/            register_backfill.py（7 域只读登记）/ verify_29_parity.py（对拍）
├── tests/              108 项，全部只读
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
