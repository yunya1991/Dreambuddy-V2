# PLAN — 29 美股子板块细分与事件推演（v0.2）

> 对应 SPEC：[SPEC-29美股子板块细分与事件推演-v0.1.md](./SPEC-29美股子板块细分与事件推演-v0.1.md)（v0.2 修订）
> 评审：[REVIEW-SPEC-29美股子板块细分与事件推演-v0.1.md](./REVIEW-SPEC-29美股子板块细分与事件推演-v0.1.md)
> 三图：[arch](./DESIGN-29-us-sector-arch.md) · [data](./DESIGN-29-us-sector-data.md) · [frontend](./DESIGN-29-us-sector-frontend.html)
> 日期：2026-12-22

## 0. 执行原则

- **TDD**：每阶段先写 RED 测试（断言真实业务行为），再实现；
- **只增不改**：12 桶 `asset_impacts` 字节级不变是每次提测的硬门；
- **开关隔离**：`EVENT_SUB_SECTOR_MODE` 默认 `off`，未验证前不进 live；
- **前置依赖优先**：P0 的事件类型修正不完成，子板块层写了也验不过案例 C1。

---

## 1. 阶段拆分

### P0 · 前置：事件类型判别修正（阻断项 P0-2）— ✅ 2026-12-22 已完成

| 任务 | 文件 | 验收 | 状态 |
|---|---|---|---|
| P0-1 `trade_policy` 关键词补「芯片管制/技术管制/半导体管制/管制法案/出口限制/技术封锁/芯片禁令」 | `event_driven/event_asset_matrix.py` `_TRADE_POLICY_TERMS` | 新增单测：「美国会通过芯片管制法案」→ `trade_policy` | ✅ |
| P0-1b **标题强命中覆盖上游 raw 误标**（回放发现 raw 映射优先于关键词，仅补关键词无效） | `canonical_event_type` | 单测：raw=product/regulatory + 管制标题 → `trade_policy` | ✅ |
| P0-2 `infer_sub_type(trade_policy)` 补「管制/限制/禁令/封锁/反倾销/反补贴/终裁/日落复审/停滞/破裂」→ `escalation`；问卷类 → `unclassified` | 同上 | 单测：sub_type=`escalation`；问卷不产方向 | ✅ |
| P0-3 回归：事件判别用例全绿 | `tests/` | 259 passed；1 failed 为既有 SPX 过期用例（与本次无关） | ✅ |
| P0-4 回放：本地 5806 条真实事件重判 | `/tmp` 一次性脚本 | `trade_policy` 58 条、`sub_type` 无缺失（54 escalation + 4 relief）、芯片管制全命中 | ✅ |

**完成标志达成**：C1 输入稳定产出 `trade_policy.escalation`；新增测试 37 条全绿。

### P1 · 子板块定义与矩阵（纯数据，无门禁）— ✅ 2026-12-22 已完成

| 任务 | 文件 | 验收 | 状态 |
|---|---|---|---|
| P1-1 `SUB_SECTOR_DEFS`：26 个子板块 + members + `inherit_allowed` | **新建** `event_driven/sub_sector_matrix.py` | 单测：成员并集 = 父桶并集；每个成员在 `live_symbols.json` | ✅ |
| P1-2 `SUB_SECTOR_MATRIX`：8 族 × 14 美股板块显式 + 商品/避险继承 + 行级 reason | 同上 | 单测：14 个美股板块全覆盖、每行有 reason | ✅ |
| P1-3 `sub_sector_directions()` / `resolve_sub_sector_targets()` | 同上 | 单测：registered/inherit_parent/inherit_zero/unregistered/no_tradable_member 五条路径 | ✅ |
| P1-4 `sub_sectors_of(symbol)`：双归属（XAU） | 同上 | 单测：XAU → [`metal_gold`,`haven_gold`] | ✅ |

**实施中发现并修正的设计问题**：商品子板块允许继承父桶，导致 `trade_policy.escalation` 下白银/铂钯继承 `precious_metal=+2`，比显式登记的黄金 +1 更强，逻辑不自洽（银/铂工业属性更强）。已在差异行显式登记 `metal_silver=0`、`metal_pgm=-1` 阻断继承，并加测试固化。

**验收**：新增 50 条单测全绿；真实事件回放（5806 条）子板块 target 分布合理，`trade_policy.escalation` 输出 AI 算力 -2、银行 0、黄金 +1。

### P2 · 契约与裁决接入（shadow）— ✅ 2026-12-22 已完成

| 任务 | 文件 | 验收 | 状态 |
|---|---|---|---|
| P2-1 `build_sub_sector_impacts`（26 行，A 类优先 + B 类补充） | `event_driven/event_arbiter_adapter.py` | 单测：AI 链 -2、银行 0、26 行字段齐全 | ✅ |
| P2-2 子板块提案/目标产出（`sub_sector_targets_from_impacts`，同向取 max） | **新建** `event_driven/sub_sector_wiring.py` | 单测：只产出可拦且非 0 | ✅ |
| P2-3 `_apply_arbiter` 挂载 `sub_sector_impacts` / `sub_sector_targets` / 审计段 | `event_driven/event_gate_runner.py` | 单测：off 不写任何键（字节级）；shadow 写入 | ✅ |
| P2-4 VetoState 升 1.5（只增字段） | 同上 | 三处既有 schema 断言同步更新 | ✅ |
| P2-5 `check_sub_sector_veto` 新增 | `event_driven/veto_reader.py` | 单测：shadow 不拦 / live 拦 / 同向放行 / 阈值 / 后缀归一 | ✅ |

**实施中发现并修正的两个问题**：

1. **tier 降级导致子板块层永远不拦**：`macro_tier("trade_policy")` = `tier3`，`_effective_impact_action` 对 tier3 一律降为 `tighten`。已为政策/制裁/金融稳定/监管四族固定 `tier1`（写入 SPEC §4.3）。
2. **目标缺 `symbols`**：impact 行未带成员列表，`sub_sector_targets_from_impacts` 产出空列表。已在返回前补 `symbols`。

**验收**：新增 20 条单测全绿；29 域完整测试通过，唯一失败仍为既有 SPX 过期用例；`EVENT_SUB_SECTOR_MODE=off` 时 component 无任何新增键。

### P3 · API 与前端 — ✅ 2026-12-22 已完成

| 任务 | 文件 | 验收 | 状态 |
|---|---|---|---|
| P3-1 API 透传 `sub_sector_impacts` / `sub_sector_mode` / `sub_sector_meta` | `3.1-FRONTEND/scripts/fundamental_snapshot.py` | curl 实测 4 字段齐全，缺字段不报错 | ✅ |
| P3-2 `AssetImpactBoard` 两级展开（资产族 → 子板块） | `src/components/features/calendar-events/EventReasoningPanel.tsx` | 浏览器实测：切换按钮与看板渲染正常 | ✅ |
| P3-3 保留 12 桶兼容视图，`mode=off` 自动回落 | 同上 | `subEnabled=false` 时默认 12 桶视图 | ✅ |
| P3-4 7 类原因码空态 + 免责块 + 单位说明 | 同上 | 文案与 SPEC §6.2 一一对应 | ✅ |

**验收方式**：`npx tsc --noEmit` 零错误；浏览器实测 `/dashboard/calendar-events?tab=reasoning` 面板正常渲染，`子板块` / `12 桶兼容` 切换存在，无可见报错。

**当前限制**：`EVENT_SUB_SECTOR_MODE=off` 时 `sub_sector_impacts` 为空数组，页面自动停在 12 桶视图；子板块卡片需 P4 开启 shadow 后才能看到真实数据。

### P4 · 回放与标定 — ⏭️ 用户决策跳过（2026-12-22）

用户明确指示「直接实盘」，跳过 shadow 14 天回放。风险自担，保留 KILL 开关作为唯一回滚手段。

**代价与缓解**：

- 未积累「细分 vs 粗粒度」的误拦率对照数据；首次真实事件触发时需人工复核审计；
- 已保留 `EVENT_SUB_SECTOR_KILL=1` 即时回退；
- 非美股事件已实测产出 0 target（`unregistered=12`），避免跨族误拦。

### P5 · live — ✅ 2026-12-22 已上线

| 任务 | 结果 | 状态 |
|---|---|---|
| 代码同步（本地 → GitHub → 云端快进） | 云端 HEAD = `601f68c82` | ✅ |
| systemd 配置 `EVENT_SUB_SECTOR_MODE=live` | drop-in `70-sub-sector-live.conf` | ✅ |
| 云端 gate 实跑 | `Result=success`，state schema 1.5、`mode=live` | ✅ |
| 子板块产出 | `sub_sector_impacts=26`，`sub_sector_targets=0`（当前为加密新闻，美股无方向） | ✅ |
| 门禁语义实测 | `NVDA long → EVENT_SUB_SECTOR_VETO_29`；`JPM long → None` | ✅ |
| API 透传 | 云端 `sub_sector_mode=live`、`sub_impacts=26`、`asset_impacts=3` 不变 | ✅ |
| 前端重建 | `Compiled successfully`，3001/3002 active，BUILD_ID 已更新 | ✅ |

**回滚方式**：`EVENT_SUB_SECTOR_KILL=1` → `daemon-reload`（保留审计），或改 `70-sub-sector-live.conf` 为 `shadow`。

### P6 · 接入 direction_fusion 的对照回放 — ❌ 结论：不接入（2026-12-22）

**方法**：新增 `event_driven/sub_sector_replay.py` + `scripts/replay_sub_sector.py`，在 365d 样本
（`ml_data/event_samples_365d_ev_micro_structured_v2.jsonl`，5007 行）上对比
A（桶级 `matrix_score`）与 S（子板块方向按成员数加权）。

**结果**：

| 指标 | A 桶级 | S 子板块 | 判定 |
|---|---|---|---|
| 覆盖样本 | 1974 / 5007（39.4%） | 同 | 其余为加密等无子板块桶 |
| Brier（thr=0.55） | 0.3532 | 0.2831 | 表面改善 19.9% |
| 命中率（thr=0） | 50.05% | 48.33% | 细分反而略低 |
| 分歧子集 n | — | **0** | 细分从不与桶级反向 |

**假象验证**（决定性证据）：

- `|sub|` 均值 0.206、**中位数 0.000**、达 0.75 的占比 **0%**；`|bucket|` 均值 0.614。
- 固定预测 0.5 的 Brier = **0.2500**，细分 0.2831 **比它更差**。

即：细分把信号压缩到接近中性，Brier 的“改善”来自保守化，不是预测力。**拒绝接入 `direction_fusion`**。

**细分的真实价值重新定位**：不是收益预测，而是**同桶内成员级拦截粒度**
（芯片管制时银行 0 不拦、AI 算力 -2 拦）。这一价值已由 P2/P5 的门禁实现，无需融合层。

**要真正验证细分预测力，前置条件**：生成子板块级样本（成员标的如 NVDA/JPM 各自的
forward return），现有桶级样本无法回答。

**附带发现（已排查，2026-12-22）**：早期观察到的 `geopolitical_conflict` 「hit_rate=0.000」是**统计口径假象**，
不是方向全反——该族不在子板块矩阵内（细分为 0），分层脚本要求「桶级与细分均非 0」导致分母为 0。

真实情况（1581 样本，`scripts/recompute_excess_labels.py` 用同期 leave-one-out 基准重算超额收益）：

| 桶 | 矩阵档位 | n | 绝对命中 | **超额命中** | 超额均值 |
|---|---|---|---|---|---|
| `crypto_l1l2` | -2（最强看空） | 333 | 45.6% | **48.9%** | -0.00017 |
| `precious_metal` | +2（最强看多） | 96 | 45.8% | **50.0%** | -0.00055 |
| `energy` | +2 | 244 | 55.3% | **41.0%** | -0.00037 |
| `fx` | +1 | 244 | 54.5% | **34.8%** | +0.00002 |
| `industrial_metal` | -1 | 302 | 49.3% | 51.3% | +0.00082 |
| `us_index` | -1 | 245 | 53.1% | 65.3% | -0.00003 |
| `us_stock` | -1 | 96 | 56.2% | 51.0% | +0.00120 |

**结论（两轮验证后稳定）**：

1. `crypto_l1l2` 的 45.6% 在超额标签下回升到 48.9% —— 不是稳健的符号错误，是漂移 + 噪声；
2. `energy` 的 55.3% 确认是**样本期漂移假象**（超额 41.0%），不是方向能力；
3. **全部桶的超额收益均值都 ≈ 0**（|mean| ≤ 0.0006），即地缘冲突对该族资产**没有可测量的超额方向影响**；
4. 命中率在 34.8%–65.3% 间剧烈摆动，是弱信号下的噪声放大，不构成方向能力。

**整族无预测力**。处置：将 `geopolitical_conflict` 收敛为「只收紧不产方向」（`tighten_only`），
保留风险控制、去掉方向噪声。**2026-12-22 已实施**：

- `event_asset_matrix._TIGHTEN_ONLY_EVENT_TYPES = {"geopolitical_conflict"}`，`is_tighten_only` 首行判定；
- `regime_matrix` 移除已成死规则的「crisis 抛售黄金」（只作用于该族）；
- 受影响测试改用同向的 `trade_policy.escalation` / `monetary_policy.tightening`，保住原测试意图；
- 新增 `test_geopolitical_conflict_is_tighten_only` 固化语义；
- 影响面：`class_directions` / `resolve_targets` / `news_insights` / `event_tag` / `event_signal` /
  `regime_matrix` / 样本生成全线生效，29 域 2029 项测试通过（仅 SPX 既有用例失败）。

---

## 2. 开关与回滚

| 开关 | 默认 | 作用 |
|---|---|---|
| `EVENT_SUB_SECTOR_MODE` | `off` | off/shadow/live 三态 |
| `EVENT_SUB_SECTOR_KILL` | 空 | `1` 立即回退 shadow |

回滚：任一阶段失败 → 置 `off`，12 桶行为字节级恢复；P0 事件类型修正若导致误判上升 → 单独 revert P0 commit，不影响 P1-P3 代码（P1-P3 依赖其结论，但可先以单测注入方式验证）。

## 3. 任务清单（按依赖顺序）

```
P0-1 → P0-2 → P0-3 → P0-4
                    ↓
P1-1 → P1-2 → P1-3 → P1-4
                    ↓
P2-1 → P2-2 → P2-3 → P2-4 → P2-5
                    ↓
P3-1 → P3-2 → P3-3 → P3-4
                    ↓
P4-1 → P4-2 → P4-3（用户确认）
                    ↓
P5-1 → P5-2
```

## 4. 明确不做（本 PLAN 范围外）

- 不拆 `us_etf_tech`（QQQ 单独归类）——P1 已知限制；
- 不升级 energy/industrial_metal 为可拦桶；
- 不改 `sector_map.py` 5 个赛道；
- 不接 39 的抓取链路改造（华尔街见闻深度已在范围，是否需要「深度头条」单独频道另立任务）；
- 不做 A 股国产替代反向利好（cn_equity 仍按父桶）。

## 5. 验收总门（提测前必须全绿）

1. `EVENT_SUB_SECTOR_MODE=off` 时 `asset_impacts` 与基线逐字节一致；
2. 案例 C1–C6 全通过（SPEC §7.1）；
3. 22 现有测试全绿；
4. 前端 7 类空态文案与原因码一一对应；
5. 成员覆盖率 100%（无孤儿标的、无未登记成员）。
