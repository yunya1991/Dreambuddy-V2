# 文档索引

> **版本**：v2.0 | **更新日期**：2026-12-05（A/B 事件裁决 SPEC 增补，对齐 DOC_STANDARD L3）

## 标准五件套（SSoT，对齐 DOC_STANDARD L3）

| 文档 | 版本 | 说明 |
|------|------|------|
| [README.md](./README.md) | v2.0 | 文档索引（本文件） |
| [ENGINEERING_INDEX.md](./ENGINEERING_INDEX.md) | v2.0 | 模块工程索引 |
| [TECHNICAL_DESIGN.md](./TECHNICAL_DESIGN.md) | v1.0（v2.0 见 SPEC） | 模块技术设计 |
| [API_SPEC.md](./API_SPEC.md) | v1.0（v2.0 见 SPEC §4） | 模块接口规格 |
| [CHANGELOG.md](./CHANGELOG.md) | v1.0 | 模块变更记录 |

## 模块定位（v2.0）

主神经网络（42/50）的**二层风控门禁 + 逆向持仓平仓执行者**，不再独立开仓。
唯一事实源：[SPEC-29二层门禁与新闻驱动-v0.1.md](./SPEC-29二层门禁与新闻驱动-v0.1.md)。
架构图：[ARCHITECTURE-v2.drawio](./ARCHITECTURE-v2.drawio)（可在 [app.diagrams.net](https://app.diagrams.net) 打开编辑；颜色区分 ✅ 已落地 / ⏳ P1-P2 待建 / 灰色外部系统）。

### 核心组件

| 组件 | 职责 | 状态 |
|------|------|------|
| `event_asset_matrix` | 事件 canonical 归一 + sub_type 推断 + 12 桶 sign 矩阵 | ✅ P0-0 |
| `news_event_source` | 39 新闻 → 类别方向/脉冲强度 + `news_sentiment_score` | ✅ P0-1 |
| `news_writeback` | 新闻情绪回写 23/29 的 `kline_data`（单次计权） | ✅ 已接 23 |
| `event_gate_runner` | VetoState 滞回状态机 + 原子写 + 审计 | ✅ P0-3 |
| `event_evidence_pack` | 54-L1 统计证据包 | ⏳ P0-7 |
| `direction_strength` / `stat_baseline` / `light_model` | 融合 / 统计基线 / M1 | ⏳ P0/P2 |
| `EventDrivenStrategy` / `EventDrivenTrader` | v1.0 评分与开仓执行器（开仓链路已废弃） | 只读/遗留 |

## 研究与标定文档

| 文档 | 主题 |
|------|------|
| [RESEARCH-事件类型与资产类别映射-v0.1.md](./RESEARCH-事件类型与资产类别映射-v0.1.md) | 20 canonical × 12 桶矩阵、scope 路由、个股不外溢（旧版为 13） |
| [RESEARCH-传统金融事件驱动与周期波动-v0.1.md](./RESEARCH-传统金融事件驱动与周期波动-v0.1.md) | 事件驱动逻辑、政策底/市场底、周期相位、波动联动、架构评估 |
| [RESEARCH-事件驱动理论-可计算代理-v0.1.md](./RESEARCH-事件驱动理论-可计算代理-v0.1.md) | surprise/credibility/capacity/positioning 代理、CAR、持有期 |
| [RESEARCH-周期regime与三底leadlag-v0.1.md](./RESEARCH-周期regime与三底leadlag-v0.1.md) | regime 四态/四相位、三底 lead-lag、矩阵调制 |
| [RESEARCH-波动联动与门禁节奏-v0.1.md](./RESEARCH-波动联动与门禁节奏-v0.1.md) | 条件相关、beta 传导、IV/RV/VRP、breadth、平仓节奏 |
| [RESEARCH-金融理论深化汇总-v0.1.md](./RESEARCH-金融理论深化汇总-v0.1.md) | 三份调研合流、数据缺口、路线与决策清单 |
| [RESEARCH-统计镜像与大模型推理方案-v0.1.md](./RESEARCH-统计镜像与大模型推理方案-v0.1.md) | 54-L1 证据包、LLM 约束推理、三方融合 |
| [RESEARCH-专属轻量模型与训练闭环-v0.1.md](./RESEARCH-专属轻量模型与训练闭环-v0.1.md) | M1 LightGBM、样本构造、防泄漏 |
| [CALIBRATION-news-threshold-v0.1.md](./CALIBRATION-news-threshold-v0.1.md) | 新闻阈值标定（0.815 生产 / 0.5 影子 / 0.0 训练） |
| [SAMPLE_SURVEY-90d.md](./SAMPLE_SURVEY-90d.md) | 90 天宏观事件样本量摸底 |
| [REVIEW-SPEC-29-v0.1.md](./REVIEW-SPEC-29-v0.1.md) | SPEC 评审记录 |
| [DIAGNOSIS-29-M1训练效果与特征诊断-v0.1.md](./DIAGNOSIS-29-M1训练效果与特征诊断-v0.1.md) | 训练在跑但无增量（edge_vs_base<0）、特征四缺陷、标签口径根因、P0-P3 改进优先级 |

## 调研指引（议题 × 文档 × 落地）

每个议题给出**主文档 + 关键章节锚点 + 已落地代码 + 优先级落地项**，避免在 7 份 RESEARCH 文档间盲目跳转。优先级对齐 SPEC §9 P0/P1/P2。

| 议题 | 主文档 | 关键章节 | 已落地代码 | 优先级落地 |
|------|--------|----------|------------|------------|
| **传统金融事件驱动逻辑**（Catalyst×错误定价×强制流、事件研究 CAR、PEAD 漂移、悲观先压制后反转） | [传统金融事件驱动与周期波动-v0.1.md](./RESEARCH-传统金融事件驱动与周期波动-v0.1.md) | §1 AIMA 五分类 / §2 三种救市范式 / §4 架构评估 | `event_asset_matrix` 20 canonical × 12 桶矩阵（v2.1 新增 5 类）、`news_writeback` 脉冲衰减 | P0-8a 已完成 policy 行 + 四要素标签；P1-8 矩阵加 regime 维度；P1-6 stat_baseline + LLM 三方融合 |
| **事件驱动理论：可计算代理**（surprise/credibility/capacity/positioning 代理、CAR 窗口、持有期衰减） | [事件驱动理论-可计算代理-v0.1.md](./RESEARCH-事件驱动理论-可计算代理-v0.1.md) | §1-§4 四要素代理 / §5-§7 事件研究 CAR / §8 数据缺口 | `event_tag.py`（actor_authority / compute_credibility / strength_multiplier / tighten_only 降级）、`news_event_source` 按 `event_id` 单次计权 | P0-8a 已完成四要素标签 + 单次计权校验；**数据缺口**：policy_support/tightening 归档关键词命中仅 2 条，需 39 域结构化打标补充（P1 前） |
| **周期 regime 与三底 lead-lag**（risk_on/off/crisis × 政策轴四态、政策底→市场底滞后、三底 lead-lag） | [周期regime与三底leadlag-v0.1.md](./RESEARCH-周期regime与三底leadlag-v0.1.md) | §1 四态四相位 / §2 三底 lead-lag / §3 矩阵调制 | —（仅静态矩阵） | **核心缺口**：SPEC D14 先四态（复用 48 risk_on/neutral/off/crisis × 政策轴）→ P1-8 矩阵加 regime 维度；四相位后续 |
| **波动联动与门禁节奏**（条件相关、beta 传导、IV/RV/VRP、breadth、平仓 D2/D4 节奏） | [波动联动与门禁节奏-v0.1.md](./RESEARCH-波动联动与门禁节奏-v0.1.md) | §1-§3 联动 / §4-§5 门禁节奏 / §6 验证 | `event_gate_runner` 0.75/0.55 滞回、D2 全平 + D4 延迟执行（危机 0.65 暂不启用） | SPEC D15 已确认保持纪律；P1-9 技术指标定位为 timing/vol gate、固定权重滚动校准 |
| **合流汇总 + 数据缺口 + 路线** | [金融理论深化汇总-v0.1.md](./RESEARCH-金融理论深化汇总-v0.1.md) | §1-§3 三份调研合流 / §4 P0/P1/P2 路线 / §5 决策清单 | —（指引文档） | 路线来源；已据此执行 P0-8a 美股优先、cn_equity 降 P1 |
| **事件类型 × 资产类别映射**（20 canonical × 12 桶、scope 路由、个股不外溢；v2.1 扩 5 类） | [事件类型与资产类别映射-v0.1.md](./RESEARCH-事件类型与资产类别映射-v0.1.md) | §3 canonical / §4 矩阵 / §8 路由 | `event_asset_matrix` 主模块 + 92 条测试 | P0-8a 已扩 policy_support/tightening 两行；cn_equity 桶保留至 P1；v2.1 新增 commodity/sovereign/election/market_structure/fund_flow |
| **统计镜像与大模型融合**（CAR 证据包、LLM 约束推理、三方融合） | [统计镜像与大模型推理方案-v0.1.md](./RESEARCH-统计镜像与大模型推理方案-v0.1.md) | §1-§4 证据包 / §5-§6 LLM / §7 融合 | — | P0-7 `event_evidence_pack.py` 组装四组证据；P1-6 `stat_baseline` + `event_llm_reasoner` |

### 优先级路线（对齐 SPEC §9）

| 阶段 | 核心任务 | 依赖 | 状态 |
|------|----------|------|------|
| **P0**（Q1 交付） | P0-0~3 矩阵/新闻/回写/门禁 + **P0-7 证据包** + **P0-8a policy 行/四要素/单次计权** + P0-5 shadow 回放报告 | SPEC 事实源 / 48 域 regime 复用 | P0-8a ✅；P0-7/P0-5 ⏳ |
| **P1** | P1-1~P1-11 已落地：平仓执行、regime 矩阵、技术指标 advisory、权重校准、四态/四象限、vol/linkage 节奏；**cn_equity 拆分待定（D13 降级）** | P0 全部落地；48 regime 可用；54-L1 证据包 | ⏳（除 cn_equity 拆分外） |
| **P2** | 专属 M1 LightGBM 模型 / 11 域监控加固 / kill-switch 演练 | P1 证据包 + 三方融合稳定 | ⏳ |

**数据缺口**：policy_support/tightening 归档仅 2 条（newsflash 以财政/货币为主，关键词命中极少）—— P1 前需 39 域结构化打标（actor + 事件动作）或引入白宫/财政部公告日历，否则美股政策行无法回测验证（已在 [backtest_policy_events.json](./runtime/backtest_policy_events.json) 标记 `insufficient_sample`）。

## 关联 SPEC

- [SPEC-29二层门禁与新闻驱动-v0.1.md](./SPEC-29二层门禁与新闻驱动-v0.1.md) — 当前唯一事实源
- [SPEC-29-A类B类事件裁决与统一阈值时间半径-v0.1.md](./SPEC-29-A类B类事件裁决与统一阈值时间半径-v0.1.md) — **D5 替代**：A/B 显式分类、逐桶资产矩阵、tier 阈值、时间半径与冲突冻结裁决（内部 v0.3，P1 后端已落地）
- [REVIEW-SPEC-29-A类B类事件裁决与统一阈值时间半径-v0.1.md](./REVIEW-SPEC-29-A类B类事件裁决与统一阈值时间半径-v0.1.md) — 同行评审报告（Major 4 / Minor 6，已闭环至 v0.2）
- [SPEC-Phase2-扩展事件类型与双轨制触发.md](./SPEC-Phase2-扩展事件类型与双轨制触发.md)
- [SPEC-事件驱动策略独立化-共享事件层与弹性约束.md](../../23-四层闭环自进化交易架构/SPEC-事件驱动策略独立化-共享事件层与弹性约束.md) v1.2
