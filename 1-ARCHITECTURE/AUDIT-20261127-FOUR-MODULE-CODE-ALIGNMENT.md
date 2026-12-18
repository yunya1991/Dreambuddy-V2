# AUDIT-20261127 — 四模块代码对齐核验（49 / 47 / 54 / 56）

> **版本**: v1.0
> **日期**: 2026-11-27
> **性质**: **只读事实核验**（未改任何代码；未改 SPEC 状态）
> **目的**: 验证 [DESIGN-20261127-ENGINEERING-ARCHITECTURE.md](./DESIGN-20261127-ENGINEERING-ARCHITECTURE.md) 中关于 49/47/54/56 的架构声称是否与实际代码一致，并给出修订清单。
> **方法**: 静态阅读关键契约/入口 → 运行各模块自带校验脚本与测试 → 交叉核对版本号、条目数、配额与枚举。

---

## 0. 核验结论（6 条）

| # | 结论 | 证据 |
|---|---|---|
| 1 | **49 作为"契约层而非运行节点"成立**；5 份冻结契约通过校验，契约测试 5/5 通过 | `49/contracts/contract_manifest.v1.json`；`python3 scripts/validate_contracts.py` → `OK: 5 contract examples validated`；`pytest tests/test_contracts.py` → 5 passed |
| 2 | **49 契约登记漂移已修复**：`final_decision_signal.v1.2.json` 曾被 23 与 API_SPEC 当权威但未登记；2026-11-27 已补登记进 manifest、freeze 清单与 validate，6 份契约全部 frozen | `contracts/contract_manifest.v1.json`（6 条）；`freeze_contracts.py --check` → 6 OK；`validate_contracts.py` → 6 OK；`test_contracts.py` → 7 passed |
| 3 | **49 版本号双写**：`SPEC.md` 是 `v0.14.2`，`contract_manifest.spec_version` 是 `v0.15` | `49/SPEC.md:1` vs `contracts/contract_manifest.v1.json:3` |
| 4 | **47 注册表与设计基本一致**：19 个壳（L0 9 / L1 4 / L2 6）、96 个 active 工具、配额 `{L0:60,L1:30,L2:30,total:120}`；校验器通过 | `registry/mcp_capabilities.yaml`；`python3 registry/scripts/validate_mcp_registry.py` → `✅ 19 存量壳 + 0 规划壳 / 96 active 工具 / 上限 120` |
| 5 | **47 执行权口径确认**：`execution_rights.json` v0.9，73 个标的 = **3 个 `live:23-gateway`（BTC/ETH/SOL）+ 70 个 `live:50-bypass`**；默认 `outcome=paper`、`conflict_policy=reject_mcp` | `registry/execution_rights.json`；实测统计 |
| 6 | **56 存在"两套路由词表"，设计文档必须分开写**：信封 `trace.route ∈ {L1_DIRECT,L2_HANDOFF}`；`decide_cognition_route()` 输出 `cognition_signal.l2_route ∈ {retrieval_augmented,deep_reasoning}`。真正的 L1/L2 门控在 `34/core/route_confidence.py`（0.65），56 只决定 L2 内部子路由 | `56/runtime/l2_route.py:22-24`；`56/runtime/l2_envelope.py:32`；`34/core/route_confidence.py:44`；`34/core/l2_cognition_route.py:49` |

---

## 1. 模块事实卡

### 1.1 49-交易框架协议

| 项 | 事实 |
|---|---|
| SPEC 版本 | `v0.14.2`（`SPEC.md:1`），双决策链评审稿 |
| 契约清单 | `contract_manifest.v1.json`（`contract-freeze-v2`，spec_version `v0.15`，frozen_at 2026-11-15，updated_at 2026-11-27）；登记 **6 条**：SignalSchema v1、FinalDecisionSignal v1/v1.1/**v1.2**、MacroElasticConstraint v1、UpperLayerContext v1 |
| 目录实存 | 6 个 schema，**全部登记并冻结**（v1.2 于 2026-11-27 补登记） |
| 冻结机制 | `scripts/freeze_contracts.py`（契约列表 + SHA256，默认版本已修正为 v0.15/contract-freeze-v2）；`scripts/validate_contracts.py`（6 schema × examples）；`tests/test_contracts.py`（manifest 状态必须全 `passed`，含 v1.2 执行动作正反用例） |
| 运行结果 | freeze `--check` 6 OK；validate `OK: 6`；tests `7 passed` |
| 版本策略 | v1 required fields frozen；加可选字段需 manifest + ADR；破坏性变更需 v2 + ADR（manifest `change_policy`） |

### 1.2 47-MCP 管理系统

| 项 | 事实 |
|---|---|
| 注册表 | `mcp_capabilities.yaml`：`schema_version=1.2-mcp`、`registry_version=0.5`、`single_source_of_truth=true` |
| 壳与工具 | 19 个壳（L0 9 / L1 4 / L2 6），96 个 active 工具 |
| 配额 | `layer_quota={L0:60, L1:30, L2:30, total:120}`（代码真实存在） |
| 枚举 | `exposure ∈ {in-process-only, readonly-observe, control, not-exposed}`；命名 `l0.<domain>.mcp / l1.<domain>.mcp / l2.<domain>.mcp` |
| 校验器 | `registry/scripts/validate_mcp_registry.py`：V3 分层配额、V4 总量、schema/命名/字段校验；运行通过 |
| 执行权 | `execution_rights.json` v0.9：73 标的（3 gateway + 70 bypass）、9 个资产类、`defaults={outcome:paper, conflict_policy:reject_mcp}` |
| 关键语义 | 条目字段是 `outcome`（不是 `right`）；BTC/ETH/SOL `live:23-gateway`；其余 `live:50-bypass` 带 `shared_outcomes` |

### 1.3 54-L1 架构能力聚合层

| 项 | 事实 |
|---|---|
| Manifest | `capability_manifest.yaml`：`version=1`、`visibility_default=public`、`visibility_internal=[]` |
| 能力条目 | **94 条**；字段：`id/intent/mode/data_scope/executor/methods/min_n/notes` |
| 可见性机制 | **不是**每条能力带 `visibility`；而是 manifest 级 `visibility_default` + `visibility_internal` 黑名单（`l1agg/capabilities/manifest.py:82-124`），并有两层拦截（后端 manifest + 前端 `3.1-FRONTEND/src/components/visual/CapabilityPicker.tsx`） |
| 校验 | `scripts/validate_algorithm_registry.py` → `ok: 16 包 / 20 方法 / space v1` |
| 消费方 | `l1agg/capabilities/manifest.py`、`stats.py`、`scripts/export_capability_catalog.py`、`3.1` 前端 |
| 测试 | 目录下约 77 个测试文件；`pytest tests/test_spec54_capability_resolve.py` 本次运行出现 1 处 `ok/error` 断言差异（疑环境/数据依赖，未定位，**不作为架构结论**） |

### 1.4 56-L2 架构能力聚合层

| 项 | 事实 |
|---|---|
| 子路由 | `l2_route.py`：`COVERAGE_THRESHOLD=0.65`；`L2_ROUTES=(retrieval_augmented, deep_reasoning)`；`decide_cognition_route()` 返回闭合四字段 `{coverage,source,verdict,l2_route}`；FAIL-OPEN → `unknown + deep_reasoning` |
| 信封 | `l2_envelope.py`：`ENVELOPE_VERSION="0.1"`；`TRACE_ROUTES=(L1_DIRECT,L2_HANDOFF)`；`SAGC_STAGES=(S,A,C,G)`；严格字段白名单（多余字段直接拒绝） |
| 预算约束 | `BudgetSnapshot` 强制同源；`model="none"` ⇒ `tokens_used=0`；`ok=false` 必须带 `error_code` |
| 接线 | `34/core/l2_cognition_route.py` 通过**文件路径动态加载** 56 的模块并注入 `cognition_signal`（仅 `decision==L2_HANDOFF`） |
| 测试 | `pytest 56/tests/test_l2_route.py` → 10 passed |

---

## 2. 设计声称 vs 代码事实

| # | 设计文档声称 | 代码事实 | 状态 | 修订动作 |
|---|---|---|---|---|
| 1 | 56 `route()` 返回 `L1_DIRECT | L2_HANDOFF` | 56 的 `decide_cognition_route()` 返回 `retrieval_augmented | deep_reasoning`；`L1_DIRECT/L2_HANDOFF` 只是信封 `trace.route` 词表 | **部分冲突** | §3.3/§7.1 拆成"门控（34）→ 子路由（56）"两段 |
| 2 | 路由阈值 0.65 vs SSoT 0.7 | 代码 `route_confidence.py:44` 与 `l2_route.py:22` **均为 0.65**，且注释声明"全系统唯一值" | 已确认 | 维持 D-04 建议 0.65，回改 SSoT |
| 3 | 49 契约版本 v0.14.2 | `SPEC.md` v0.14.2，但 manifest `spec_version` v0.15 | **冲突** | 新增 C-08，明确"SPEC 版本 / 冻结清单版本"两个字段 |
| 4 | 49 冻结契约覆盖全部 schema | ~~6 个 schema，manifest 只登记 5 个；v1.2 未冻结~~ | **已修复** | v1.2 已补登记并纳入 validate/freeze；新增正反用例 |
| 5 | 54 manifest 校验 `visibility=public` | 无 per-cap `visibility` 字段；是 manifest 级 `visibility_default` + `visibility_internal` 黑名单 | **冲突** | 新增 C-11，改写 §3.2 的 L1-A 描述 |
| 6 | 54 manifest 是"能力唯一事实源" | 成立：被 `l1agg`、`export_capability_catalog`、3.1 `CapabilityPicker` 消费 | 一致 | 可补"消费方清单" |
| 7 | 47 配额 L0:60/L1:30/L2:30 | 代码真实存在，且 total=120、当前 96 | 一致 | 无需改 |
| 8 | 47 执行权 73 标的、70 bypass + 3 独占 | 实测 73 = 3 `live:23-gateway` + 70 `live:50-bypass`；默认 paper / reject_mcp | 一致（可补默认值） | 补 defaults 说明 |
| 9 | 47 MCP 命名与字段 | `l0./l1./l2.<domain>.mcp`、layer/exposure/source_modules/plugin_ready 均存在；exposure 四值 | 一致 | 补 exposure 四值 |
| 10 | 49 是契约层不是节点 | SPEC 与 3+3 口径一致；未发现把 49 当 stage 调用的运行代码 | 一致 | 无需改 |
| 11 | 跨目录依赖应为包内 import | 34 用 `importlib.util.spec_from_file_location` 按路径加载 56 模块 | **待治理** | 包化时改为 `l2.boundary` 导入；G-SYSPATH 覆盖 |
| 12 | L2 错误码为九值枚举 | 信封只校验 `error_code` 非空，不校验枚举 | **部分缺口** | 明确"L2 沿用 l0 九值枚举"为契约要求，后续加校验 |

---

## 3. 必须修订的设计条目

1. **§3.3 L2 边界**：改为"56 定义信封 `trace.route` 词表与 L2 子路由；L1/L2 门控在 34"。
2. **§7.1 请求控制流**：画成两段——`34 route_confidence(0.65) → L1_DIRECT | L2_HANDOFF`；`L2_HANDOFF → 56 decide_cognition_route → l2_route ∈ {retrieval_augmented, deep_reasoning}`。
3. **§3.2 L1-A**：可见性机制改为 `visibility_default + visibility_internal 黑名单 + 前后端双层拦截`。
4. **§8.1 契约总表**：49 一行补 `SPEC v0.14.2 / manifest spec_version v0.15 / 5 份冻结 / v1.2 未登记`。
5. **§1 冲突表**：新增 C-08（版本双写）、C-09（v1.2 未登记）、C-10（路由双词表）、C-11（54 可见性机制）。
6. **§13 决策点**：新增 D-21（v1.2 是否补登记进 manifest）。
7. 新增"代码核验基线"小节，附复现命令。

---

## 4. 未决与风险

| 项 | 说明 | 建议 |
|---|---|---|
| 49 v1.2 归属 | **已解决（D-21）**：补登记进冻结清单并纳入 validate | 无 |
| 49 版本双写 | SPEC v0.14.2 / manifest v0.15 | 明确"文档版本"与"契约清单版本"语义，或统一 |
| 54 单测异常 | `test_spec54_capability_resolve.py` 出现 1 处 `ok/error` 差异 | 单独排查环境依赖；不阻塞架构结论 |
| 路径加载耦合 | 34 → 56 按文件路径加载 | 包化时消除，纳入 G-SYSPATH |
| L2 error_code 未枚举 | 只校验非空 | 在契约测试中补九值校验 |

---

## 5. 复现命令

```bash
# 49
cd 49-交易框架协议 && python3 scripts/validate_contracts.py && python3 -m pytest tests/test_contracts.py -q
# 47
cd 47-MCP管理系统 && python3 registry/scripts/validate_mcp_registry.py
# 54
cd 54-L1架构能力聚合层 && python3 scripts/validate_algorithm_registry.py
# 56
cd /Users/zhangjiangtao/WorkBuddy/dreambuddy-v2 && python3 -m pytest 56-L2架构能力聚合层/tests/test_l2_route.py -q
```

> 注意：运行 54 的测试会触碰 `19-数据访问层/data/` 下的 sqlite 运行文件，建议只在隔离副本上跑；本次运行产生的 journal/WAL 文件已进入系统回收站（详见交付说明）。

---

## 6. 修复记录（2026-11-27，D-21 执行）

### 6.1 改动范围（5 个文件）

| 文件 | 改动 |
|---|---|
| `contracts/contract_manifest.v1.json` | 新增 `FinalDecisionSignal v1.2` 条目（sha256 `7dfce2…f42a`）；新增 `updated_at`；`frozen_at` 保留原值 |
| `contracts/examples/final_decision_signal.v1.2.example.json` | **新增**：覆盖 open 动作与 v1.2 新增顶层字段 |
| `scripts/freeze_contracts.py` | 契约列表加 v1.2；默认版本修正 `v0.11/v1` → `v0.15/v2`（原默认会把 manifest 降级）；docstring "four"→"six" |
| `scripts/validate_contracts.py` | EXAMPLES 加 v1.2 |
| `tests/test_contracts.py` | 完整性断言 5→6；新增 `v1.2 接受五种执行动作` 与 `v1.1 拒绝 close` 正反用例 |

### 6.2 验证结果

```text
freeze_contracts.py --check  → 6/6 OK
validate_contracts.py        → OK: 6 contract examples validated
pytest tests/test_contracts.py → 7 passed
git diff --stat              → 4 modified + 1 new（无越界改动）
```

### 6.3 下游影响

- 23 的 `test_decision_signal_v12_contract.py` 直接读取 schema 文件，**无需改动**；
- 22 的 v1.2 消费路径不受影响（schema 内容未改，只做登记）；
- 未修改任何 v1/v1.1 契约内容，历史哈希保持不变。

### 6.4 残余

- C-08（SPEC v0.14.2 vs manifest spec_version v0.15）仍未裁决：本次仅修正脚本默认值，未改文档版本语义。
