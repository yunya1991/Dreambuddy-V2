# RESEARCH — 专属轻量模型与训练闭环（v0.1）

> 日期：2026-11-30　用途：为 `SPEC-29二层门禁与新闻驱动-v0.1.md` §5.7 提供依据
> 结论：**先做结构化轻量模型（LightGBM / <2M 时序编码器），LLM 只做冷启动教师与离线解释**；现有 14/40 的训练与懒加载范式可直接复用，云端为 4C16G CPU、无 GPU，不适合在线微调 LLM。

---

## 1. 仓库已有轻量模型盘点

| 模型 | 任务 | 形态/规模 | 训练入口 | 推理入口 |
|---|---|---|---|---|
| BiLSTM-Attention | 马丁 bust / maxdd 预测 | `.pt` state_dict，**<2M 参数**，CPU 可训 | `14-V15经典马丁策略/phase_d_train_bilstm.py:131-205` | `14/.../lib/phase_d_gateway.py:194-254`（懒加载、失败 `None` 降级） |
| PatchTST | 时序 patch 预测 | `.pt`，`meta+state_dict`，CPU/CUDA 自适应 | `14/train_phase_d_models.py:25-61, 229-249` | 同上 |
| 周期编码器 | 周期相位编码 | `torch` 编码器，`torch.save` | `40-周期神经网络系统/scripts/p6_e2_train_encoder.py:147-176, 412-414` | `40/scripts/p6_e3_shadow_run.py:133-169`（`torch.load` + `softmax`） |
| CBR/KNN 案例库 | 相似行情检索 | 纯数据，非参数模型 | `23/.../cbr_cases_v03.jsonl` | 29 `event_case_library` |
| 半衰期标定 | 事件脉冲 τ | 网格/贝叶斯参数搜索 | `29/half_life_calibration/` | 产出参数，不是模型 |

**可复用范式**（已被验证）：
- 训练：`npz` 特征 + 标签 → `torch` → `torch.save({meta, state_dict})`，`meta` 内含版本/日期/超参/`best_val_auc`（`phase_d_train_bilstm.py:186-205`）。
- 推理：模块内懒加载、`model.eval()`、异常返回 `None` 走规则降级（`phase_d_gateway.py:194-254`）。
- 云端已装 CPU 版 torch（`31-分布式计算部署/phase7/07-deploy-torch-and-snapshots.sh:35-49`）。

> 注意：现有模型都是"马丁 bust/周期相位"任务，**没有**"新闻事件 → 跨资产方向"的模型，需新建；但工程骨架可复制。

---

## 2. 数据与标签现状

| 资产 | 内容 | 位置 |
|---|---|---|
| 决策日志 | `trader_*.jsonl` 逐次决策 | 11/23 运行目录 |
| 成交与平仓 | `all_trades.jsonl`（已平仓完整记录） | 11 运行目录 |
| 案例库 | `cbr_cases_v03.jsonl`（双时点案例） | 23 |
| 持仓 | `po_positions` 表（symbol/side/qty/entry） | `22/position_ledger.py` |
| 事件状态 | `event_driven_state.json` | `23/runtime` |
| 回测结果 | `exit_backtest_runner.py` 输出 `exit_reason/exit_ts/exit_price/decisions` | `23/scripts/exit_backtest_runner.py:177-187` |
| 标签富化 | `enrich_backtest_trades.py` 由 `pnl_pct` 推 `exit_reason` | `23/scripts/enrich_backtest_trades.py:61-66` |

**关键现实**：认知库记录 `ml_data/samples.jsonl` 不存在、paper ledger 为空（2026-11-07）——**实盘训练样本接近 0**。因此首版模型不能等线上积累，必须先用**历史回放**造样本：

```
39 历史新闻（hot_news/news_digest 归档）
  + 54 证据包（严格 as_of，禁止未来数据）
  + K 线前瞻（4h/24h 收益、MFE/MAE）
  → ml_data/event_samples.jsonl
```

标签三种：
1. **方向/收益标签**：事件后 4h/24h 该资产类别收益符号与幅度；
2. **风险标签**：MFE/MAE、是否触发 SL；
3. **动作标签（对照）**：同一事件"29 拦截/平仓" vs "不动作"的反事实损益（用 23 回测跑两遍生成），用于学习"该不该平"。

---

## 3. 模型路线（按成本递增）

| 阶段 | 模型 | 输入 | 输出 | 数据量 | 成本 |
|---|---|---|---|---|---|
| M0 | 矩阵 + 统计基线（无 ML） | 事件类型 + 54 指标 | 方向/强度 | 0 | 0 |
| **M1（推荐首发）** | **LightGBM + 等渗校准** | 证据包扁平特征（z/分位/CAR/相关/宽度/事件类型 one-hot） | 每类别 P(long)/P(short) + 强度 | 2k–10k 事件样本 | CPU 分钟级 |
| M2 | 小型时序编码器（复用 40/14 结构，<2M） | 多资产收益序列 + 证据标量 | 方向/强度 | 10k+ | CPU 小时级 |
| M3 | 教师-学生蒸馏 | LLM 在 M1 难例上的判断 | 学生模型 | 1k–5k 难例 | 低 |
| M4（可选） | 小 LLM LoRA（0.5–3B） | 证据包文本化 | 结构化方向 | 10k+ | 需 GPU（当前云端无） |

选型理由：
- 云端 4C16G、无 GPU；M1/M2 纯 CPU 可训练可推理，延迟 <10ms；
- 事件样本天然低维、结构化，GBDT 往往优于小 LLM，且可解释（特征重要度）；
- LLM 在冷启动阶段做"弱标注 + 解释"，数据够了就蒸馏进 M1/M2，**推理期不依赖 LLM**。

---

## 4. 训练协议（防泄漏/防过拟合）

1. **时间切分**：按事件时间 purged walk-forward，事件窗重叠处设 embargo（≥5 个交易日）。
2. **分层**：按 regime（趋势/震荡/高波动）与资产类别分层采样，避免单一 regime 主导。
3. **校准**：等渗/温度缩放；输出概率必须过 Brier 与可靠性曲线。
4. **代价敏感**：误平成本 ≠ 漏拦成本，训练样本权重按"错误动作的反事实损失"加权。
5. **指标**：Brier、方向命中、覆盖-精度、误平成本、按类别分解。
6. **准入**：M1 必须优于 M0 基线（Brier 改善 ≥5%，误平成本不升）才可 shadow；shadow 30 天达标才 live。

---

## 5. 服务与治理

- **形态**：29 进程内懒加载（复制 `phase_d_gateway` 模式），模型缺失/加载失败 → 回退统计基线，不阻塞门禁。
- **产物**：`29-事件驱动策略系统/models/event_model_v{N}.txt|pt` + `model_manifest.json`（版本、训练日期、特征列表、指标、数据窗口、git commit）。
- **版本固定**：推理只读 manifest 指定版本；训练产出新版本不自动上线。
- **监控**：预测分布漂移、特征缺失率、延迟；漂移超阈值告警并降级。
- **重训**：每周离线重训一次（launchd/systemd timer），产出候选版本，人工/门禁审核后切换。

---

## 6. 与 LLM 的分工（最终形态）

```
冷启动：LLM 对少量历史事件做弱标注 + 解释
      ↓
训练：  M1/M2 学习"证据包 → 方向/强度"
      ↓
推理：  M1/M2 为主；LLM 仅在低置信/新事件类型时兜底解释（不参与 live 决策）
      ↓
迭代：  live 结果 + 23 对照 → 新标签 → 每周重训
```

即：**LLM 是教师与解释器，轻量模型是执行者**。这也与之前 D10（LLM 不单独构成方向票）一致。

---

## 7. 风险与待确认

| 风险 | 缓解 |
|---|---|
| 历史新闻归档不全 | 先用 39 的 `news_digest.json`（30 天）+ `hot_news.json` 快照；不足则用事件类型合成样本（弱标签） |
| 标签噪声（新闻时间戳不准） | 事件时间以发布时间为准；±30min 敏感性分析 |
| regime shift | 分层 + 近期样本加权 + 漂移监控 |
| 样本量不足 | M1 先跑 2k 样本可用性验证；不足则延长回放窗口到 1 年 |
| 无 GPU | 不上 M4；确需 LoRA 时用云端临时 GPU 或 API |

**已确认（2026-11-30）**：①首发直接 M1（LightGBM）；②回放窗口先 90 天验证再扩；③允许 LLM 生成弱标签，人工抽检 10%。
