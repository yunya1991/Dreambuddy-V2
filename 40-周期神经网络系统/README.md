# 40-周期神经网络系统

> 周期中枢驱动的分层传导与策略映射系统。以周期为「中枢神经」，把 39 的描述性产出转成结构化推理输入。
> 主规格：[SPEC.md](./SPEC.md)（v0.10）　工程索引：[docs/ENGINEERING_INDEX.md](./docs/ENGINEERING_INDEX.md)

## 定位

- **只产建议，不产交易信号**：周期判定 / 资产轮动 / 板块传导 / 策略映射均为建议与上下文。
- 主神经网络链路：`40 → 42 信号总线 → 43 战略承接 → 50 主矛盾评估`。
- 宏观约束层（路 2）：40 为唯一权威，向 13 风控 / 22 执行 / 23 自进化提供 `macro_constraint.json`。

## 主要产物

| 产物 | 说明 |
|---|---|
| `cycle_state.json` | 周期判定（真实/理论周期、印证状态、置信度） |
| `asset_rotation.json` | 资产轮动（美林时钟、动量、背离） |
| `sector_transmission.json` | 板块传导（层级动量梯度、regime） |
| `washout_verdicts.json` | 龙头洗盘识别 |
| `strategy_mapping.json` | 策略映射建议（仅建议） |
| `macro_constraint.json` | 全局宏观约束包络（`macro_constraint.v1`，P4b） |
| `p5_model_status.json` / `p6_gate_status.json` / `shadow_status.json` | P5/P6 门禁与 E3 shadow 状态 |

## 目录

```
40-周期神经网络系统/
├── SPEC.md                      # 主规格（v0.10）
├── README.md                    # 本文件
├── ASSET-CLASS-MAP.md
├── config/macro_constraint_params.json   # P4b 冻结参数表
├── docs/
│   ├── ENGINEERING_INDEX.md            # 工程索引
│   ├── TECHNICAL_DESIGN-macro-constraint.md  # 宏观约束层技术设计
│   ├── SPEC_encoder_trend_classifier.md      # P6 编码器趋势判别 SPEC
│   ├── SPEC_execution_layer.md               # 独立执行层 SPEC
│   └── PROPOSAL-E2-PREREG-CHANGE-v0.1.md     # E2 预注册变更
├── scripts/                     # P1–P6 管线与日更入口（run_daily_pipeline.sh）
├── execution/                   # 独立执行层（config/portfolio_execution/x0/x1）
├── tests/                       # 单测（含 test_macro_constraint.py）
└── token_sequence.parquet       # P6 E0 三屏 token 序列
```

## 快速运行

```bash
./scripts/run_daily_pipeline.sh                                  # 日更（P1–P4 + p4b）
python3 scripts/p4b_macro_constraint.py --dry-run                # 仅计算宏观约束
python3 scripts/p6_e3_shadow_run.py                              # P6 E3 shadow
```

## 边界红线（详见 SPEC §五）

1. 不产生交易信号，只产约束与建议。
2. 神经网络训练必须建立在阶段一/二验证之上，禁止端到端黑箱。
3. P6 E3 shadow 未满 4 周门槛前，不参与任何实盘定容。
