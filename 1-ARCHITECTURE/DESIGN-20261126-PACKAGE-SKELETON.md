> ⚠️ **Superseded · 2026-11-27**：本文档已被 [DESIGN-20261127-ENGINEERING-ARCHITECTURE.md](./DESIGN-20261127-ENGINEERING-ARCHITECTURE.md) 取代，**禁止作为实现依据**，仅作历史留档。

# DESIGN-20261126 — 3×3 骨架包化设计（待确认）

**版本**: v0.1 Proposal
**更新日期**: 2026-11-26
**状态**: **待用户确认（未开工，不含实现代码）**
**定位**: 以《3+3 架构模块映射》v1.2 为主口径，给出新骨架的包结构、架构图与数据流；确认后再改写 SPEC-20261126 §4 并进入实现。

**关联**:
- [3+3架构模块映射.md](./3+3架构模块映射.md) v1.2（三层 × 三链，本设计的**主口径**）
- [SYSTEM_ARCHITECTURE_OVERVIEW.md](./SYSTEM_ARCHITECTURE_OVERVIEW.md) v4.2（架构 SSoT，本设计不改其分层语义）
- [ASSESSMENT-20261126-ENGINEERING-MATURITY.md](./ASSESSMENT-20261126-ENGINEERING-MATURITY.md)（E1-E15 证据）
- [SPEC-20261126-PACKAGE-STRANGLER-REFACTOR.md](./SPEC-20261126-PACKAGE-STRANGLER-REFACTOR.md) v1.0（方案 C；本设计修订其 §4 骨架部分）
- 图: [SKELETON-20261126-3x3.svg](./diagrams/SKELETON-20261126-3x3.svg) · [DATAFLOW-20261126-3x3.svg](./diagrams/DATAFLOW-20261126-3x3.svg)

---

## 0. 结论先行（你问的"是否合理"）

**评估结论：以 3×3 为主是合理的，且比 SPEC v1.0 的通用 DDD 骨架更贴合本项目。建议按本设计推进，但需先确认 §12 的 5 个决策点。**

三条关键依据：

1. **3×3 已在代码中部分落地，改造成本被高估了**。当前仓库已存在三个"层入口"：
   - `dreambuddy_l0/`：`facade.py` + `envelope.py` + `ports/` + `adapters/` + `fakes/`（L0 门面 + 统一信封 `l0-v1`，已被 34 以薄壳 re-export 消费）
   - `54-L1架构能力聚合层/l1agg/` + `capability_manifest.yaml`（L1 能力注册表，声明"能力层唯一事实源"）
   - `56-L2架构能力聚合层/runtime/`：`l2_route.py`（`L1_DIRECT | L2_HANDOFF`）+ `l2_envelope.py`（SAGC trace 信封）
   所以"新建骨架"实际是**统一这三处入口与命名**，不是从零发明。
2. **3×3 给了明确的归属判据**（是否依赖生成式 LLM 推理），能机器化落到目录和依赖门禁上；SPEC v1.0 的 `domain/adapters` 只解决"技术分层"，回答不了"这个模块属于 L0 还是 L1"。
3. **三条链天然是"装配"而非"目录"**。若按链建目录，30 个交易模块会被复制进"交易链"，直接违反 3×3 的"主体唯一归层"。

必须同时接受的三个边界（否则会走偏）：

| 边界 | 说明 |
|---|---|
| 三层 ≠ 三个可独立部署的服务 | L1 交易热路径必须 in-process、永不 MCP（SSoT §1.7 H1/H2）；L0 不对外路由。按层拆服务会撞红线。 |
| 三链 ≠ 三份代码 | 链只做装配与契约（`composition/`），模块只归一层。 |
| 3×3 不是唯一编号体系 | 三大思维链（S/C/F）与三大业务闭环（交易/涌现/执行）是另外两组视角，不得与"三层/三链"混用。 |

---

## 1. 口径对齐（先确认我读对了）

| 概念 | 含义 | 在本骨架中的落点 |
|---|---|---|
| **三层** L0/L1/L2 | 按「是否依赖生成式 LLM 推理」唯一判据分层 | 顶层三个包 `l0/ l1/ l2/` |
| **三链** 交易框架链/模型训练链/产品能力链 | 模块归属的能力资产视角 | `composition/` 装配 + 各链契约；**不新建模块目录** |
| **横切** 文档/治理/认知/索引/评测/运维/组件 | 服务三条链 | `shared/` + `l0/`（认知、索引、评测按 SSoT 属 L0） |
| 三大业务闭环链 | 运行视角：交易链/涌现链/执行链 | 落在数据流（§6），不是目录 |
| 三大思维链 S/C/F | 骨架层思维框架 | 落在 `l2/kernel` 的 ASTANDARD_CHAINS 与技能选择，不是目录 |

> **消歧**：3×3 的"三链"指**能力资产链**；业务闭环的"三链"指**交易/涌现/执行**；本文提到"三条链"时一律指前者，业务闭环单独标注。

---

## 2. 骨架总原则

1. **层是结构，链是装配**：`l0/l1/l2` 决定代码放哪；`composition/` 决定运行时把谁接起来。
2. **单向依赖**：`l2 → l1 → l0 → ports → core`；`shared` 是叶子；`composition` 只被入口引用；`legacy` 不得反向 import 新包。
3. **契约先于实现**：L0 统一信封（`l0-v1`）、L1 能力注册表（`capability_manifest.yaml`）、L2 信封与路由（`0.1`）三份契约已是既成事实，骨架只做归一，不新造第四套。
4. **热路径不走网络**：`l1/trading` 禁止 import `l2/*`（MCP 在 L2 侧），由依赖门禁机器判定。
5. **迁移不中断云端**：沿用 SPEC 的双入口 + 逐域 shadow，本设计不改该机制。

---

## 3. 目录结构（提案 v1）

```
packages/dreambuddy/
├── core/                     # 层无关内核（禁止 import 任何上层）
│   ├── contracts.py          # Result / Error / ErrorCode 枚举（六值）
│   ├── config.py             # 配置单一入口（含 DREAMBUDDY_RUNTIME）
│   ├── ids.py / clock.py / tracing.py
├── ports/                    # 跨层共享端口（typing.Protocol，无实现）
│   ├── store.py              # 数据访问（DAL 契约）
│   ├── exchange.py           # 交易所
│   ├── llm.py                # 模型调用
│   └── notifier.py
├── l0/                       # ① L0 基础能力层（零 token，事实与经验）
│   ├── envelope.py           # l0-v1 信封（承接 dreambuddy_l0/envelope.py）
│   ├── facade.py             # get_l0() / fetch_context / settle（承接 dreambuddy_l0/facade.py）
│   ├── scheduling/           # 承接 dreambuddy_l0/scheduling
│   ├── search/               # 承接 dreambuddy_l0/search
│   ├── data/                 # 18 采集 / 19 DAL / 20 清洗 / 21 特征 / 38 库管
│   ├── memory/               # 4-MEMORY（认知 C1-C4 实现方）
│   ├── knowledge/            # 2-KNOWLEDGE
│   ├── rea/                  # 33 REA 逆向解析
│   ├── index/                # 41 文件索引
│   ├── evaluation/           # 45 评测框架
│   ├── semantics/            # 39 金融语义蒸馏
│   └── registry/             # 47 MCP 契约 + execution_rights（只读事实）
├── l1/                       # ② L1 基础智能层（零 token，秒级）
│   ├── capability/           # 54 l1agg + capability_manifest.yaml（能力唯一事实源）
│   ├── intent/               # L1-A 意图注册表 / 路由器 / 10 执行器 / 案例沉淀
│   ├── trading/              # L1-B 交易确定性能力
│   │   ├── input/            #   9 基本面 / 10 经典指标（39 语义主体在 L0）
│   │   ├── macro/            #   40 周期NN / 43 战略承接（只产弹性约束）
│   │   ├── coordination/     #   42 插件总线 / 参数治理 / 信号归一化
│   │   ├── subsystems/       #   11/12/14/17/29
│   │   ├── decision/         #   50 NN 主矛盾（出口）/ 23 自进化（对照链）
│   │   ├── execution/        #   13 风控 / 16 调控 / 22 执行引擎 / 51 OKX
│   │   └── access_gate.py    #   live 准入四条件（22 ∧ 47 ∧ Mandate ∧ kill-switch）
│   └── services/             # L1-C 确定性服务：15/36/26/27/28/7/8
├── l2/                       # ③ L2 大模型驱动层（token）
│   ├── boundary/             # 56 runtime：route(L1_DIRECT|L2_HANDOFF) + L2Envelope
│   ├── kernel/               # L2-K 新 SACG：S/A/C/G + registry/evolution/budget
│   ├── harness/              # L2-E 46 DSH Router / Worker 池
│   ├── generative/           # L2-G 34 训练 / 48 涌现 / 32 辩论 / 25 策略生成
│   ├── protocol/             # L2-P 52 LobeHub / 53 Cordis / 24 图压缩
│   ├── prompt/               # 57 提示词宪法 + registry（L2 横切）
│   └── apps/                 # L2-A 3.1 前端 BFF / 6 交易中台
├── composition/              # 三链装配（唯一允许跨层组合）
│   ├── trading_chain.py      # 49 协议契约 + 交易链装配
│   ├── training_chain.py     # 34/48 → 40/50 门禁
│   ├── product_chain.py      # 3.1/52/6/7/8/53
│   └── runtime.py            # DREAMBUDDY_RUNTIME=legacy|shadow|new
├── shared/                   # 横切：59 通用组件/产品、44 三端、31 部署、37 脚本、0/1/2-GOV/5
│   ├── components/           # 59 components（手机预约助手等对外组件）
│   ├── toolchain/            # 59 platform / tools / skillsets
│   └── ops/                  # 31 部署 / 37 启停 / 44 三端协同
├── legacy/                   # 迁移期：现存 62 目录命名空间视图（不搬文件）
│   ├── loader.py             # 全仓唯一 sys.path 注册点（只减不增）
│   └── modules/
└── __main__.py
```

> **与 SPEC v1.0 的关系**：`core/ports` 保留；`domain/adapters/apps` 被 **层内化**——每个层内部仍按"契约(ports) → 领域 → 适配器"组织，但**顶层按层切分**，因为本项目的第一判据是分层，不是技术角色。

---

## 4. 3×3 → 包映射表

### 4.1 L0 基础能力层（11 个模块）

| 编号 | 模块 | 新位置 |
|---|---|---|
| 18 | 数据获取中心 | `l0/data/collect` |
| 19 | 数据访问层 DAL | `l0/data/dal`（+ `ports/store.py` 契约） |
| 20 | 数据清洗中心 | `l0/data/clean` |
| 21 | 特征工程中心 | `l0/data/features` |
| 38 | 数据库管理系统 | `l0/data/dbops` |
| 4 | MEMORY | `l0/memory` |
| 2-KNOWLEDGE | 知识库 | `l0/knowledge` |
| 33 | REA | `l0/rea` |
| 41 | 文件索引 | `l0/index` |
| 45 | 评测系统 | `l0/evaluation` |
| 39 | 金融语义蒸馏 | `l0/semantics` |
| 47 | MCP 管理（契约面） | `l0/registry` |

### 4.2 L1 基础智能层（~25 个模块，三子层）

| 子层 | 编号 | 新位置 |
|---|---|---|
| L1-A 意图 | 54 能力聚合 + L1 意图注册表 | `l1/capability` / `l1/intent` |
| L1-B 输入 | 9 / 10 | `l1/trading/input` |
| L1-B 宏观 | 40 / 43 | `l1/trading/macro` |
| L1-B 协调 | 42 | `l1/trading/coordination` |
| L1-B 子系统 | 11 / 12 / 14 / 17 / 29 | `l1/trading/subsystems` |
| L1-B 决策 | 50（NN 链出口）/ 23（对照链） | `l1/trading/decision` |
| L1-B 执行 | 13 / 16 / 22 / 51 | `l1/trading/execution` |
| L1-C 服务 | 15 / 36 / 26 / 27 / 28 / 7 / 8 | `l1/services` |

### 4.3 L2 大模型驱动层（~10 个模块，五子层）

| 子层 | 编号 | 新位置 |
|---|---|---|
| L2-K 内核 | 1 dreamos（S/A/C/G） | `l2/kernel` |
| L2-E 执行编排 | 46 DSH | `l2/harness` |
| L2-G 生成式 | 34 / 48 / 32 / 25 | `l2/generative` |
| L2-P 协议 | 52 / 53 / 24 | `l2/protocol` |
| L2-A 应用 | 3.1 / 6 | `l2/apps` |
| L2 横切 | 57 提示词工程 | `l2/prompt` |

### 4.4 三链 → 装配

| 链 | 组成 | 装配点 |
|---|---|---|
| ① 交易框架链 | 49 协议 + L0 输入 + L1-B + L1 执行层 | `composition/trading_chain.py` |
| ② 模型训练链 | 34 + 48 + 4/33 支撑 | `composition/training_chain.py` |
| ③ 产品能力链 | 3.1 + 52 + 6 + 7 + 8 + 53 | `composition/product_chain.py` |

### 4.5 横切

| 编号/类别 | 新位置 |
|---|---|
| 59 通用组件 / platform / tools / skillsets | `shared/components` / `shared/toolchain` |
| 31 部署 / 37 脚本 / 44 三端 | `shared/ops` |
| 0 文档 / 1 架构 / 2-GOVERNANCE / 5-BUSINESS | `shared`（文档类不迁代码） |
| 3-EVOLUTION / 3-CHAIN-DEV / 30 E2E | `shared/toolchain`（实验与开发工具） |

### 4.6 映射缺口（必须补）

`3+3架构模块映射.md` v1.2 只覆盖编号 1-53，但仓库实际有 **54/55/56/57/59** 五个目录：

| 编号 | 现状 | 本设计归属 | 处置 |
|---|---|---|---|
| 54 | L1 能力聚合层（`l1agg` + manifest） | **L1-A 能力注册表** | 补进映射 v1.3，作为 L1 唯一能力事实源 |
| 55 | AI 大模型研究报告（文档） | 非代码 | 归 `1-ARCHITECTURE` 参考，不入包 |
| 56 | L2 能力聚合层（`runtime` 路由/信封） | **L2 边界** | 补进映射，作为 L2 入口契约 |
| 57 | Agent 提示词工程（宪法 + registry） | **L2 横切** | 补进映射 |
| 59 | 通用组件管理（components/products/platform） | **产品链 / 横切工具链** | 补进映射；明确它不是 L0 |

---

## 5. 架构图

见 [SKELETON-20261126-3x3.svg](./diagrams/SKELETON-20261126-3x3.svg)（分层 + 三链 + 依赖方向）。要点：

```
接入（3.1 / API / CLI / 8 飞书）
        │
        ▼
L2 边界（56：L1_DIRECT | L2_HANDOFF，L2Envelope）
   ├─ L1_DIRECT ──────────────┐
   ▼                          ▼
L2-K 内核 (S→A→C→G)      L1-A 意图 (54 manifest → 10 执行器)
   ├─ L2-E 46 DSH          ├─ L1-B 交易 (input/macro/coord/subsys/decision/exec)
   ├─ L2-G 34/48/32/25     └─ L1-C 服务 (15/36/26-28/7/8)
   ├─ L2-P 52/53/24
   └─ L2-A 3.1/6
        │                          │
        └──────── fetchContext ────┴──────► L0（data/memory/knowledge/rea/index/eval/semantics/registry）
        ◄──────── settle ─────────────────┘
```

依赖方向（机器可判定）：

```
composition ──► l2 ──► l1 ──► l0 ──► ports ──► core
     │             │       │
     └─────────────┴───────┴──────► shared（叶子，不得反向 import 任何层）
legacy ──✗──► packages（禁止反向依赖；packages 仅 adapters 白名单可临时 import legacy）
```

---

## 6. 数据流

见 [DATAFLOW-20261126-3x3.svg](./diagrams/DATAFLOW-20261126-3x3.svg)。

### 6.1 请求路由主流程（产品链入口 → L1 直答 / L2 编排）

```
用户请求（3.1 前端 / API / CLI / 8 飞书）
  → l2/boundary/route.decide()
      读 l0/memory 的 cognition_signal（C3 匹配度 + C4 预测误差）
      route_confidence ≥ THRESHOLD_HIGH(0.65) → L1_DIRECT
      否则 → L2_HANDOFF（携带 l1_intent_hint）
  ├─ L1_DIRECT
  │    l1/capability.resolve(capability_id)   # manifest 校验 visibility=public
  │    → l1/intent 或 l1/services executor
  │    → l0.fetch_context(scope) → l0-v1 信封
  │    → 返回（0 token）
  └─ L2_HANDOFF
       l2/kernel S: recall(l0/memory) + 33 REA + 调研 → Spec/Plan
       l2/kernel A: OKR 节点 + 每节点验收标准
       l2/kernel C: DSH Worker + GraphExecutor + Reflector（节点来自 registry）
                   每个节点只经端口读 l1（只读）/ l0
       l2/kernel G: 图压缩 + settle 四分流（案例/认知/流程/文档）
       → l2/boundary L2Envelope{ok,result,meta,trace{S,A,C,G},quality}
  全链路 trace_id / idempotency_key 透传；失败 FAIL-OPEN 且必须带 error_code
```

**红线**：L2 对 L1 只读，不能经 L1 触发信号或下单；交易热路径不出现 MCP 调用。

### 6.2 交易链（在线闭环，in-process）

```
18 采集 → 19 DAL → 20 清洗 → 21 特征 → 38 库管                          [L0]
   → 40 周期NN → 43 战略承接（只产弹性约束，不出信号）                    [L1 macro]
   → 42 协调层（信号归一化 / 参数治理 / 开关）                            [L1 coord]
   → 10/11/12/14/17/29（传感器 + 候选信号源）                            [L1 subsystems]
   → 50 NN 主矛盾（唯一决策出口） ｜ 23 自进化（对照链，不产主执行）        [L1 decision]
   → 13 风控（Fail-Closed，优先于一切宏观约束与参数）                      [L1 execution]
   → 16 调控/离场 → 22 执行引擎 → 51 OKX CLI / 11 执行器                  [L1 execution]
   → 成交 / PnL / chain_event 证据 → L0                                   [L0]
   → 45 评测 → 48 归因/度量 → 训练建议                                    [L0 → L2-G]
```
live 准入四条件（缺一不下单）：`22 live_symbols.json` ∧ `47 execution_rights=live:50-bypass` ∧ Mandate ∧ kill-switch 关闭。

### 6.3 训练链（离线，带门禁）

```
成交/PnL/链路证据/评测结果（L0 事实）
  → 48 涌现：D1 交易 / D2 架构 / D3 意图 的度量与可证伪判据
  → 训练建议 → 40 / 50 各自训练门禁（采纳 or 拒绝）
  → 34 训练执行（主动采集 + 被动辅导）
  → 版本化产物（L0 存储）→ 受控发布/回滚
```
写工具（record/verify、训练产物落库）须 Mandate + 预算 + trace，经 45 门禁，不得反向取得 L1 写权限。

### 6.4 产品链（对外）

```
3.1 前端 → 52 LobeHub 协议（模型路由 + MCP + PlanCard）
        → 6 交易中台 SKILL / 7 产物中台 / 8 飞书
        → 53 Cordis 插件生态
        → 46 DSH / 47 MCP 能力面（53 → 46/47 属接入，不是依赖倒置）
```

---

## 7. 依赖规则与机器门禁

采用 **import-linter** 的 Layers / Forbidden / Independence / Acyclic siblings 四类契约（成熟工具，CI 可跑），替代手写 if-else 检查：

```ini
# setup.cfg / .importlinter
[importlinter:contract:layers]
name = 3x3 layers
type = layers
layers =
    dreambuddy.composition
    dreambuddy.l2
    dreambuddy.l1
    dreambuddy.l0
    dreambuddy.ports
    dreambuddy.core

[importlinter:contract:shared-leaf]
name = shared is a leaf
type = forbidden
source_modules = dreambuddy.shared
forbidden_modules =
    dreambuddy.l0
    dreambuddy.l1
    dreambuddy.l2
    dreambuddy.composition

[importlinter:contract:no-legacy]
name = no reverse dependency
type = forbidden
source_modules = dreambuddy.legacy
forbidden_modules = dreambuddy
```

补充三条**只能自定义脚本**的门禁（沿用 SPEC 的棘轮语义，只减不增）：

| 门禁 | 判定 | 归属 |
|---|---|---|
| G-SYSPATH | `packages/` 内新增 `sys.path.insert` → 阻断 | 自定义 |
| G-DB | 生产代码 `sqlite3/psycopg2/pg8000.connect` 不在 `l0/data/dal` → 阻断 | 复用 C10 棘轮 |
| G-HOTPATH | `l1/trading/**` 出现 `mcp` / `requests` 到交易所网关 → 阻断 | 自定义 |

> 为什么这一套够用：评估报告 E3/E6/E7 的三个根因（边界靠 sys.path、C10 直连、DAL 被绕过）分别对应 G-SYSPATH / G-DB / Layers 契约，正好闭合。

---

## 8. 与现有资产的复用关系（关键：不要重写）

| 现有资产 | 现状 | 本设计处置 |
|---|---|---|
| `dreambuddy_l0` | facade + envelope + ports + adapters + fakes + scheduling + search | **整体提升为 `l0/`**；旧路径保留薄壳 re-export 30 天（与它现在对 34 的做法一致） |
| `54-L1架构能力聚合层/l1agg` + `capability_manifest.yaml` | L1 能力注册表 + 方法库 | **提升为 `l1/capability`**；manifest 继续做唯一事实源，**禁止**再建第二张能力表 |
| `56-L2架构能力聚合层/runtime` | `l2_route` + `l2_envelope` | **提升为 `l2/boundary`**；`L2Envelope` 版本 0.1 保持不变，扩展走 ADR 升次版本 |
| `57-Agent提示词工程` | 提示词宪法 + registry + evals | **提升为 `l2/prompt`**；宪法门禁编号（C-05 E_PROPHECY 等）原样保留 |
| `59-通用组件管理` | components / products / platform / skillsets / tools | **`shared/components` + `shared/toolchain`**；它是对外通用组件资产，不属 L0 |
| `49-交易框架协议/contracts` | 冻结契约 + freeze 脚本 | 只读引用，作为 `composition/trading_chain.py` 的契约源；**不改冻结契约** |
| 45 评测 / 48 factor_gate | 可运行算法 | 迁移时只包一层端口，算法不动 |

**迁移期临时例外**：`dreambuddy_l0`、`54/l1agg`、`56/runtime`、`57`、`59` 这五处目录名含中文/数字，不能作为 `dreambuddy.*` 子包被 import。处置为：**搬迁为合法包名 + 旧路径薄壳 re-export**（这是对 SPEC"不移动原文件"的唯一例外，范围仅这五处新代码包，不涉及 53 个 legacy 域）。

---

## 9. 与 SPEC v1.0 §4 的差异（待确认后修订 SPEC）

| 项 | SPEC v1.0 | 本设计 | 理由 |
|---|---|---|---|
| 顶层切分 | `core/ports/domain/adapters/apps` | `core/ports/l0/l1/l2/composition/shared/legacy` | 第一判据是分层，不是技术角色 |
| `domain/` | 统一放 45/13/22/memory | 按层拆到 `l1/trading/*`、`l1/services`、`l0/*` | 3×3 的归属判据 |
| `adapters/` | 顶层统一 | 层内化（`l0/data/dal`、`l1/trading/execution` 等） | 适配器的层归属与被适配能力一致 |
| 三链 | 未体现 | `composition/` 三链装配 | 链是装配不是目录 |
| 边界检查 | 自写 `check_import_boundaries.py` | import-linter Layers 契约 + 3 条自定义 | 成熟工具，漏检更少 |
| 里程碑 M1-M3 | 不变 | **不变** | 本设计只改骨架，不改节奏与门禁强度 |

---

## 10. 合理性评估

### 10.1 支持理由

1. **贴合既有代码**：三个层入口已存在，改造是"归一 + 提升"，不是推倒。
2. **判据可机器化**：层归属有唯一判据，import-linter 可判定，避免人肉 review。
3. **链与层解耦**：不会出现"同一模块在三条链各存一份"的重复建设。
4. **热路径安全**：`l1` 不可 import `l2`，MCP 天然被挡在交易热路径之外（H1/H2 红线由依赖图保证）。
5. **可回滚**：每层每域可单独缩回 `legacy`，无需数据迁移。

### 10.2 风险与对策

| ID | 风险 | 概率 | 影响 | 对策 |
|---|---|---|---|---|
| S1 | 五处包搬迁引起 import 断裂 | 中 | 高 | 先建薄壳 re-export + 全量 import 冒烟；单次只搬一个包 |
| S2 | 层内仍可互相 sys.path 穿透 | 高 | 高 | G-SYSPATH + Layers 契约双门禁；一次性收敛到 `legacy/loader.py` |
| S3 | 能力表出现第二份事实源 | 中 | 高 | 只认 `l1/capability/capability_manifest.yaml`；新增能力必须走 manifest.validate() |
| S4 | 阈值口径冲突（代码 0.65 vs SSoT 0.7） | **已存在** | 高 | 先裁定唯一值再动代码；禁止第三套（见 §12 决策点 4） |
| S5 | 54/56/57/59 未入 3×3 映射 | **已存在** | 中 | 先出映射 v1.3，再按映射迁 |
| S6 | 层内 `scheduling`/`search` 归层瑕疵 | 低 | 中 | 首轮保持原位置，标注待评估；不阻塞 |

### 10.3 No-Go

- 若决策点 1/2 选择"按层拆独立服务"或"按链建模块目录"→ 本设计不成立，退回 SPEC v1.0。
- 若 M1（W4：collect 0 error + 新增 sys.path 0）未达成 → 不进入任何域迁移（沿用 SPEC 切换门）。

---

## 11. 落地顺序（仅阶段，不含实现）

| 阶段 | 内容 | 出口 |
|---|---|---|
| D0 | 本文确认 + 出 3×3 映射 v1.3（补 54/56/57/59） | 用户签字 |
| D1 | SPEC §4 按本文修订 v1.1；阈值口径裁定 | SPEC 评审通过 |
| D2 | 建立 `packages/dreambuddy/{core,ports,l0,l1,l2,composition,shared,legacy}` 空骨架 + import-linter 契约 | 契约首次跑通（允许报存量） |
| D3 | 五处包提升 + 薄壳 re-export + import 冒烟 | 旧入口行为不变 |
| D4 | 门禁转 blocking（一次一个）+ 首域 shadow | 同 SPEC M2 |

---

## 12. 待你确认的 5 个决策点

1. **顶层切分**：按层（`l0/l1/l2`，本设计推荐）还是按技术角色（SPEC v1.0 的 `domain/adapters/apps`）？
2. **三链形态**：只做 `composition/` 装配（推荐），还是建 `chains/trading|training|product` 目录？
3. **五处包提升**：是否同意把 `dreambuddy_l0 / 54 l1agg / 56 runtime / 57 / 59` 搬迁为合法包名 + 旧路径薄壳 re-export（唯一"移动文件"例外）？
4. **阈值口径**：`route_confidence` 直答门限以 **0.65（代码现值）** 还是 **0.7（SSoT §16.5 现值）** 为唯一值？本设计建议先以代码 0.65 为准并回改 SSoT（因为 bge-small 实际分布 0.6~0.7，0.7 会大量误转 L2）。
5. **3×3 映射修订**：是否授权出 v1.3 补 54/55/56/57/59 五个目录？

---

## 13. 调研依据

- 仓库内：`3+3架构模块映射.md` v1.2、`SYSTEM_ARCHITECTURE_OVERVIEW.md` v4.2 §1/§2/§4/§10/§16、`SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md`、`46-DSH架构` 与 `47-MCP管理系统` 接口口径。
- 仓库内代码契约：`dreambuddy_l0/envelope.py`（l0-v1 + error_code 枚举）、`54/capability_manifest.yaml`（能力注册表规则）、`56/runtime/l2_route.py`（COVERAGE_THRESHOLD）、`56/runtime/l2_envelope.py`（L2Envelope 0.1）。
- 外部：Import Linter 分层契约（Layers / Forbidden / Independence / Acyclic siblings）。

---

## 14. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-11-26 | 首版：3×3 优先骨架、包映射、两张图、数据流、门禁、差异与 5 个决策点 |
