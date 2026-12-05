# TODO — 理论落地缺口清单（2026-11-30）

> 来源：`SPEC-29二层门禁与新闻驱动-v0.1.md` + 6 份 RESEARCH 审计（2026-11-30）
> 口径：只做门禁/平仓；**禁止开仓**；**禁止伪造/合成数据**；缺失一律 FAIL-OPEN；TDD 先 RED。
> 状态：`TODO` / `DOING` / `DONE` / `BLOCKED(数据)` / `BLOCKED(决策)`

## A. 清单总表

| ID | 优先级 | 理论来源 | 现状 | 落地内容 | 验收要点 | 状态 |
|---|---|---|---|---|---|---|
| G-01 | P0 | 可计算代理 §3.1–3.3 | `event_tag.py` 已实现四维，但仅测试引用，未接主链路 | `news_event_source` 调 `build_event_tag`，把 actor/surprise/credibility/capacity 写入 `NewsTarget`；`event_gate_runner` 决策读四维；缺失降级 tighten_only | 单测：有 actor/无 actor、低可信度、缺 capacity 三种路径；集成：targets 带四维且缺字段只收紧 | DONE |
| G-02 | P0 | 事件映射 §1.4、§9 | 39 仅 13 类，无 `tags.actor` | 39 `gen_semantic_events` 增加 `tags.actor`（标题关键词表）与 5 类事件（trade_policy/sanctions/fiscal_policy/financial_stability/crypto_specific）；29 只读兼容 | 39 单测：标题→actor/类型；旧数据无 tags 不报错 | DONE |
| G-03 | P0 | 传统金融 §6.1、周期 §8-2 | 矩阵仅 11 桶，40 无 A 股类别 | 40 `asset_classes.py` 新增 `cn_equity`（沪深300/科创50/创业板）；矩阵扩 12 桶 + policy 行；`resolve_targets` 支持 | 11-27 类政策事件能落到 cn_equity；旧 11 桶行为不变 | DONE |
| G-04 | P1 | 周期 §4.3 | 无 cooldown/reentry/second-bottom | `event_gate_runner` 增日级状态机：`POLICY_COOLDOWN=10` 交易日、`REENTRY_WATCH=20/60`、`SECOND_BOTTOM_REARM=60`；仅 policy_support/policy_tightening；缺失 FAIL-OPEN | 单测：冷却期内不放宽、二次探底重新武装、非政策事件不受影响 | DONE |
| G-05 | P1 | 波动联动 §5.1–5.2、§7 | 只有 close_batch_max/size；无名义上限/on_eff/tranche/留痕 | `vol_linkage` 输出 `cap_round`（30%→25.5%→15%）与 `on_eff`（crisis+Δρ 才 0.65）；`close_intent` 支持 tranche；22 执行器写入 vol_state_id/linkage_id/beta/rho/cap_round/tranche | 单测：上限单调、crisis 降门槛、分批不超限、schema 字段齐全 | DONE |
| G-06 | P1 | 可计算代理 §3.4 | 无 positioning 模块 | 新增 `event_positioning.py`，读 19 DAL（funding/OI/多空比/COT/ETF 份额）；`crowd∈[0,1]`，缺失 0.5；只调 size/分批，不产生方向 | 单测：缺失回退、monotone；DAL 不可用不阻塞 | DONE |
| G-07 | P2 | 统计镜像 §3、波动 §7 | 证据包仅 D-G09 realized_vol | 新增 `vol_state` 证据（IV/RV/VRP/期限结构，D-A06/D-B04 或 48 regime），缺失 degraded | 证据包字段齐全；缺失标 degraded 不阻塞 | DONE |
| G-08 | P2 | 可计算代理 §4 | 仅 D-G23 均值调整 CAR | `stat_baseline`/证据包增市场模型 CAR（`AR=R−α−βR_m`，基准桶指数）；β 缺失回退均值调整 | 单测：β 路径与回退路径；无未来数据 | DONE |
| G-09 | P2 | 可计算代理 §6 | 回放仅 A/B/C | `abc_replay` 扩 D=+credibility、E=+capacity、F=+positioning/regime 分层；保持同数据同阈值 | 每组 Brier/命中/误平成本；C 准入判定不变 | DONE |
| G-10 | P2 | 周期 §7.3 | 无 available_at/发布滞后 | `abc_sample_builder` 支持 `available_at`（CPI/INDPRO +1 月、FEDFUNDS 当日）；严格 ≤ t0 | 单测：发布滞后后仍无未来数据 | DONE |
| G-11 | P2 | 可计算代理 §5 | 只有全局 24h 半衰期 | 分事件 half-life 表（monetary 72h/geopolitical 24h/…）+ 时间止损 + 反转退出；`direction_strength` 可配置 | 单测：分类型衰减、时间止损独立于 strength | DONE |
| G-12 | P2 | SPEC P2 | 标定脚本已就绪，但输入 `event_gate_closes.jsonl` 无产物、回填链路缺失 | `scripts/calibrate_half_life.py` + 新增 `scripts/backfill_close_pnl.py`（读 closes/shadow，按 54 K线回填 px_1h/4h/24h 与 would_be_pnl）；标定产物分档 `source=shadow`（参考）/`source=live`（可替换先验） | 有产物、可复跑、样本不足报错；shadow 不得替换先验 | BLOCKED(数据) |
| G-13 | P2 | 波动 §6 | 固定 bps 成本 | 成本模型 `half_spread + k·σ·√(Q/ADV)·(1+crowd)`；缺 ADV 回退 bps | 单测单调；缺数据不阻塞 | DONE |
| G-14 | P2 | 周期 §3.2、§7.3 | A 股指数/IV/breadth 缺数据 | **用户决策：A 股数据不采集**，不做外部数据接入 | 不落地 | DROPPED |
| G-15 | P3 | SPEC P2 | 后端 veto 状态/审计历史已上线；平仓（含影子平仓）展示缺失 | `_build_event_reasoning` 增 `shadow_closes`；`EventReasoningPanel` 增「影子平仓」区块并明确标注“影子” | 前后端联调 + 浏览器验收 | DONE |

## B. 依赖与风险

- G-01 依赖 G-02 的 `actor` 质量；无 actor 时必须保持 tighten_only，不能因缺字段而放宽。
- G-03 触碰 40 共享资产分类，必须保证旧 11 桶 sign 与测试不变；`cn_equity` 仅新增。
- G-04 依赖“政策底→市场底”口径决策（交易日/冷却期长度）；未确认前用建议初值并可通过 env 关闭。
- G-05 的 `on_eff` 下调与 D2「全平」冲突，按 RESEARCH 建议仅 `crisis + Δρ_FR>0.2` 生效。
- G-06/G-14 数据源未就绪，代码只做 FAIL-OPEN 与降级，不造数。
- 所有改动不得改变 29 只减不增、禁止开仓的硬约束。

## C. 执行顺序

`G-01 → G-02 → G-03 → G-04 → G-05 → G-06 → G-07 → G-08 → G-09 → G-10 → G-11 → G-12 → G-13`；G-14/G-15 另行排期。

## D. 每项完成定义

1. 先写 RED 测试（断言真实业务逻辑，非实现细节）；
2. 实现后相关测试 + 29 全量 `pytest -q` 通过（存量 `test_pulse_elasticity_trend_follow` 除外）；
3. `ruff check` / `black --check` 通过；
4. 更新 SPEC 对应行 + 本清单状态 + CHANGELOG；
5. 不 commit / 不部署，除非用户明确要求。

## E. 云端数据任务（本地不写生产库）

### E-1 扩展 ForexFactory / FRED 宏观 surprise 历史（close_on 标定输入）

- 目标：把宏观 surprise 历史从默认 1 年扩到 **>2 年**，提升 `scripts/calibrate_macro_gate.py` 的事件数（当前 19 < min_events 20，只能 blocked）。
- 执行位置：**仅云端** `43.160.201.117`，属主 `luke`（`sudo -n -u luke -H`），写前自动备份 DB（脚本内置）。
- 幂等：`INSERT OR REPLACE`（按 source/sub_category/metric_name/source_ts），可重复执行。
- 建议命令（先 dry-run 看抓取量，再落库）：

```bash
sudo -n -u luke -H python3 18-数据获取中心/backfill/backfill_macro_surprise.py \
  --start 2023-12-01 --end 2026-12-02 \
  --jsonl 18-数据获取中心/backfill/macro_surprise_history.jsonl \
  --db 19-数据访问层/data/dreambuddy_core.db \
  --backup-dir 19-数据访问层/data/backups \
  --dry-run
```

- 完成后在云端复跑 `29/scripts/calibrate_macro_gate.py`，关注 `status` 是否从 `blocked_insufficient_data` 转为可定向；**未达门禁不替换线上阈值**。
- 判断：ForexFactory 经 `r.jina.ai` 代理，历史周历可能被 Cloudflare 拦截；失败时脚本按周跳过并回退 FRED 官方 CSV（无 forecast），不造数。

