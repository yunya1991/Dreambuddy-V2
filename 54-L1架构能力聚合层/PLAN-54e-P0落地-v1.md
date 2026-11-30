# PLAN-54e P0 落地（v1）

- 依据：`54-L1架构能力聚合层/SPEC-54e-L1对话式联想推荐-v0.3.md`（§3.6 排序、§4.4 门控、§4.7 接口、§六 AC）
- 当前状态：P0 已落地（S1–S4 + S6 骨架）；P1 已落地 escalation（`_unknown_result` + Agent 关闭分支 chip）与 gap 回流（`l1agg/gaps.py` → `48-涌现架构/registry/capability_gaps.jsonl`，同缺口聚合）；NDCG 需真实标签，仍待启用
- 目标：让 L1 答案真正产出 `suggestions` 并可在前端点击，同时不改变答案正文口径

## 1. 必要性评估（先判断值不值得做）

| 事项 | 必要性 | 理由 | 决策 |
|---|---|---|---|
| S1 可用性评估器 `l1agg/availability.py` | **必要** | 没有它就会推荐不可执行项（AC3/AC4）；必须只读轻量元数据（文件 mtime / 注册表存在性 / manifest `min_n`） | 现在做 |
| S2 执行器 `_attach_suggestions` | **必要** | 不接线则 `suggest.py` 永不产出，SPEC 全部价值为 0 | 现在做 |
| S3 `route.ts` 透传 `asked/session_id` | **必要（最小改动）** | `asked` 断链 → 第二轮必推已问项（G1/AC1 不达标）；先只加参数透传与响应字段，不改 Agent 分支控制流 | 现在做 |
| S4 前端 chip（`AgentChatPanel`） | **必要（小改动）** | `ChatPanel` 已消费 `d.suggestions`，但 Agent 工作台是 L1 主入口；不改则 G5 只在旧面板达标 | 现在做 |
| S5 gap 写入 `48-涌现架构` | 可延后 | 不阻塞建议展示；需与云端 gap 路径/字段最终对齐（SPEC §4.8.4 已备契约） | **P1** |
| S6 黄金集完整评估（NDCG） | 可延后 | 需 L1 真实下一轮标签 ≥50 轮；P0 先做「可执行率/重复率/确定性」三项硬门禁 | 骨架现在做，NDCG 延后 |
| S7 bandit / DPP / ANN | **不做** | SPEC §3.4 已用规模账与证据否决 | 拒绝 |

**结论**：P0 只做 S1–S4 + S6 骨架；S5/S6-NDCG 延到 P1；S7 不做。避免一次性改动 7 处挂载点之外的控制流。

## 2. 任务分解（TDD）

### S1 可用性评估器（纯函数）
- 文件：`54-L1架构能力聚合层/l1agg/availability.py`（新增）
- 接口：`evaluate(facts: Mapping[str, Mapping[str, object]], *, now_ts: int, stale_days: int = 7) -> dict[str, str]`
  - `facts` 由执行器注入：`{"news": {"mtime_ts":..., "non_empty":True}, "correlation": {"exists":True}, ...}`
  - 规则：news 24h/36h、correlation 注册表存在、price/compare/persistence 由 leader 解析成功、fundamental/event 默认 `missing`
  - 输出：`{"news":"ready|stale|missing", ...}`
- 测试：`tests/test_availability.py`（6 条：新鲜/过期/缺失/异常/时钟注入/全部 missing）
- 验收：AC3；禁止 I/O（只接受注入事实）

### S2 执行器挂载
- 文件：`3.1-FRONTEND/scripts/data_query_executor.py`
- 改动：
  1. `_attach_hooks` → 保留函数名并内部改为「先 suggestions，失败回退 4 钩子文本」
  2. 新增 `_suggest_context(result, symbol)`：从 `result["data"]` 提取 `current`（capability→intent 映射）、`derived.top_metric`（`topk[0].label`）
  3. `main()` 读取 `req["asked"]`、`req["session_id"]` 并下传到各 `exec_*`（通过模块级上下文变量，避免改 7 个函数签名）
  4. 环境开关 `SUGGESTIONS_ENABLED`（默认 `true`）；关闭时行为与现状完全一致
- 测试：`tests/test_attach_suggestions.py`（4 条：有 suggestions/字段完整/FAIL-OPEN 空数组/开关关闭回退文本）
- 验收：AC4/AC5/AC8；沿用 `test_hooks.py` 回归

### S3 路由透传（最小）
- 文件：`3.1-FRONTEND/src/app/api/agent/chat/route.ts`
- 改动：
  1. `tryL1Direct()` 调 `/api/data/query` 时带 `asked[]`、`session_id`
  2. 响应把 `data.suggestions` 作为 `data-suggestions` part 下发（无则不下发）
  3. 不改 Agent 开关分支与 L2 转交逻辑（escalation 留 P1）
- 验收：AC7 前半（chip 数据可达）；类型检查通过

### S4 前端 chip（Agent 面板）
- 文件：`3.1-FRONTEND/src/components/features/agent/AgentChatPanel.tsx`
- 改动：解析 `data-suggestions` part → 渲染 chip → 点击按普通消息重发 + 本地累计 `asked`
- 验收：AC7；`pnpm exec tsc --noEmit` 通过

### S6 评估骨架
- 文件：`54-L1架构能力聚合层/tests/eval/suggest_eval.py`（新增，仅冒烟三指标：Executability/DupRate/Determinism）
- NDCG/MRR 等 RecBole 公式实现放同文件但标注「待 L1 真实标签启用」
- 验收：AC18 前三项可跑；不进 CI 阻塞

## 3. 执行顺序与门禁

1. S1 → pytest（红→绿）
2. S2 → pytest + 执行器冒烟命令
3. S3 → `pnpm exec tsc --noEmit`
4. S4 → `tsc` + 组件单测（若已有 testing-library 配置）
5. S6 → 跑一次冒烟脚本，输出 Markdown 表

每步完成即跑对应验证；任一硬门禁失败则回退该步，不跨步推进。

## 4. 回滚

- `SUGGESTIONS_ENABLED=false`：执行器回退 4 钩子文本，`suggestions=[]`
- `ESCALATION_ENABLED=false`：独立关闭升级推荐与 gap 写入，普通联想不受影响（SPEC §八）
- `L1_SUGGEST_GAP_ENABLED=false`：仅关闭缺口落盘（`L1_SUGGEST_GAPS_PATH` 可指向临时路径做灰度）
- 路由/前端按 part 存在性渲染，旧响应不受影响
- 不新增数据库写入、不产生交易信号

## 5. 不做清单（防止过度设计）

- 不引入 ANN/向量库/训练模型（SPEC §3.4 证据）
- 不做 bandit/DPP（P2/延后）
- 不改答案正文统计口径与措辞模板
- 不做服务端 `asked` 持久化（P0 前端内存）

## 6. AC 覆盖状态（v1 收尾）

| AC | 状态 | 证据 |
|---|---|---|
| AC1/AC5/AC16 | ✅ | `test_suggest.py` 去重/配额/IDF 退化 |
| AC2 | ✅ | `test_asked_order_does_not_change_output` |
| AC3 | ✅ | `test_availability.py` news 24h/36h |
| AC4 | ✅ | 静态面：建议 intent ⊆ `_EXECUTOR_ATTRS`（`test_suggestion_intents_are_executable`）；评估 Executability@3=100% |
| AC6 | ✅ | `test_no_model_client_in_suggest_module` |
| AC7/AC10 | ✅ | `AgentChatPanel` chip + `route.ts` Agent 关闭 escalation |
| AC8 | ✅ | `test_hooks.py` 原有断言不变（既存 1 例失败与本次无关） |
| AC9 | ✅ | `test_l1_escalation.py` 五原因各 1 条 |
| AC11 | ✅ | gap 字段可被 `_load_open_gaps()` 读取；`missing_capability` 已注册 `D2B_TYPES` 且 generator 产出 `build_l1_executor` 方案（`test_gaps_d2b.py`） |
| AC12 | ✅ | `escalation_candidate(has_model=False)` → `configure_model` |
| AC13 | ✅ | `test_escalation_query_is_original_without_secrets` |
| AC14 | ✅ | 字典序 tie-break + `_rank_list` 单调 |
| AC15 | ✅ | `SUGGEST_SCORER ∈ {rrf,linear}`（执行器读环境变量） |
| AC17 | ✅ | Wilson 仅做 stale 降级，`availability` 调 `mers.wilson_lower_bound` |
| AC18 | ✅/报告 | 评估脚本输出 5 指标；NDCG 用合成夹具仅报告，真实标签 <50 轮不计门槛 |
| AC19 | ✅ | `test_p95_latency_under_15ms` |

## 7. P2 进展

| 项 | 状态 | 说明 |
|---|---|---|
| D3 意图聚类立项 | ✅ 已落地 | `l1agg/d3_intents.py`：读 `capability_gaps.jsonl` → 按 `(intent_guess, l1_reason)` 聚合 → 写 `48-涌现架构/registry/intent_candidates.jsonl`；`count>=3` 标 `ready_for_d3`；`L1_D3_INTENT_ENABLED` 可关。手动运行：`python3 -m l1agg.d3_intents` |
| bandit 坑位重排 | ⏸ 待数据 | 埋点已就绪（见下）；SPEC §3.4 门槛：≥1000 次曝光后再启用 |
| 真实 NDCG 标签 | ✅ 评估器就绪 | `tests/eval/suggest_feedback_eval.py`：按 `message_id` 切 slate、`rank` 位置折扣、二值相关性；输出 CTR / NDCG@K / 点击覆盖率 / 分组 CTR。当前真实数据 1 slate、0 click → `ndcg=null`（无正例），待流量 |
| chip 曝光/点击埋点 | ✅ 已落地（含 slate 字段） | `POST /api/data/suggest_feedback` → `54-L1架构能力聚合层/data/suggest_events.jsonl`；事件含 `message_id/rank/question`；`AgentChatPanel` 与 `ChatPanel` 双入口上报；`SUGGEST_EVENTS_PATH` 可覆盖 |
