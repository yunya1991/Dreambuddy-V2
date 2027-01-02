# CONTRACT：V15 类别参数周期提供方 v1

> 状态：v1 契约已定稿并完成本地 seam 实现（`lib/class_parameter_provider.py`）；尚未云端部署或启用 file/enforce。
> 日期：2027-01-01
> 本期范围：**实现版本化参数契约、校验器、文件 Provider、shadow/enforce 开关与审计字段；不接入 40/62 域的自动映射，不改变当前实盘配额。**
> 消费方：14-V15 经典马丁策略类别预算/槽位组策略。
> 生产方（未来）：40-周期神经网络系统 / 62-周期理论研究，或独立的周期趋势适配服务。

## 1. 为什么不直接消费 `allocation_plan.v1`

`allocation_plan.v1` 是包含现金、债券、股票、加密、商品、黄金等大类的组合配置产物。2026-Q4 产物中的权重为：

```text
SAA：CASH 17 / CRYPTO 12 / GOLD 12 / US_EQ 20 / US_SEC 21 / CN_EQ 9 / BOND 5 / COMM 4
target：CRYPTO ≈10.98 / US_EQ ≈18.51 / COMM ≈5.62 / GOLD ≈13.72
band：status=inside_band, hit=[]
```

现有 [allocation_reader.py](../lib/allocation_reader.py) 只在 `band.status != inside_band` 且类别进入 `band.hit` 时，把 `1 + rel_delta` 限制在 `[0.7, 1.3]` 后输出 `k_class`。当前带宽未触发，因此 `k_class=1.0`。

直接把组合权重归一为 5 个马丁槽位存在三个未定义问题：

1. `CASH/BOND/US_SEC/CN_EQ` 不对应 V15 交易类，剔除后如何重新归一没有唯一答案。
2. `COMM` 与 `GOLD` 在上游是两个类，V15 当前合并为 `commodity`，需要定义聚合口径。
3. 季度战略权重不等于槽位调度信号；槽位是离散整数，且还要受组硬顶、持仓路径依赖和保证金约束。

因此 v1 契约接收的是**已经完成映射的类别参数提案**。映射算法由未来生产方或独立适配器负责，并须经过回测/影子对照；V15 只负责 schema 校验、安全边界夹紧、审计和降级。

## 2. 数据流与责任边界

```mermaid
flowchart LR
    subgraph UP["周期研究域（未来生产方，本期不接）"]
        A1["allocation_plan.v1 / 周期趋势产物"]
        A2["映射器（未来）<br/>权重/周期阶段 → 槽位与乘数"]
        A3["v15_class_parameters.v1.json<br/>或版本化 HTTP 响应"]
        A1 --> A2 --> A3
    end

    subgraph V15["14-V15（本期实现 seam）"]
        B1["ClassParameterProvider<br/>none / file"]
        B2["校验、TTL、hash、边界夹紧"]
        B3["shadow：只审计不生效<br/>enforce：覆盖软配额/权重乘数"]
        B4["class_policy_snapshot + entry_blocks + account-overview"]
        B1 --> B2 --> B3 --> B4
    end

    A3 -.->|"只读文件/API；禁止 import 40 域 scripts"| B1
```

V15 不写回上游产物，不要求 40/62 域为本契约改造内部模型。未来可以由 40/62 域发布 overlay 文件，也可以先在 V15 域内增加只读 adapter，但 adapter 仍不得 import 其他域的 `scripts/` 或 `*_internal` 模块；只能读取稳定 JSON、schema 或版本化 API。

## 3. 提案 JSON Schema（逻辑契约）

Schema 名：`v15_class_parameters.v1`。所有金额/比例字段禁止传入保证金绝对值；提案只能调节结构性参数，不能绕过账户资金门。

```json
{
  "schema": "v15_class_parameters.v1",
  "as_of": "2027-01-01",
  "generated_at": "2027-01-01T08:00:00+00:00",
  "available_at": "2027-01-01T08:05:00+00:00",
  "ttl_seconds": 7776000,
  "source": {
    "system": "40-cycle-neural-system",
    "artifact_schema": "allocation_plan.v1",
    "artifact_generated_at": "2026-12-20T10:43:56.516442+00:00",
    "run_hash": "示例：上游 run_hash",
    "idempotency_key": "示例：季度+映射版本"
  },
  "slot_group_quotas": {
    "crypto": 3,
    "tradfi": 2
  },
  "classes": {
    "crypto": { "budget_weight_multiplier": 1.0 },
    "us_stock": { "budget_weight_multiplier": 1.0 },
    "commodity": { "budget_weight_multiplier": 1.0 }
  },
  "rationale_codes": ["CYCLE_NEUTRAL_BASELINE"],
  "evidence_refs": ["allocation_plan.json#/band"]
}
```

字段规则：

| 字段 | 必填 | 规则 |
|---|---|---|
| `schema` | 是 | 恒为 `v15_class_parameters.v1`；主版本不匹配时拒绝整个提案 |
| `generated_at` | 是 | ISO8601 带时区；不得晚于当前时间超过 300 秒时钟偏移 |
| `as_of` | 否 | `YYYY-MM-DD` 或 ISO8601；只能表示数据截止日，不得晚于当前日期 |
| `available_at` | 否 | PIT 可用时间；晚于当前时间则拒绝为 `not_yet_available` |
| `ttl_seconds` | 否 | 正整数；缺省使用 `V15_CLASS_PARAM_MAX_AGE_DAYS`（默认 100 天）对应的秒数 |
| `source` | 否，但生产环境建议填 | 上游系统、产物 schema、生成时间、run_hash、idempotency_key；V15 另计算原始文件 SHA-256 |
| `slot_group_quotas` | 否 | 若出现，必须包含 `crypto` 与 `tradfi` 两个已知组；值为 `0..5` 的整数，合计必须等于全局槽位 5，且每个值不得超过运行时生效的 `group_hard_caps`（默认 `crypto=4`、`tradfi=3`；env 覆盖时以运行时硬顶为准）。超过硬顶按 `invalid_quota` 处理；提案不能修改硬顶 |
| `classes` | 否 | 可只提供需要调整的类；未知类忽略并产生 warning；已知类的 `budget_weight_multiplier` 必须是有限数值且可夹紧到 `[0.7, 1.3]`，越界夹紧并记录 warning。若任一**已知类**字段存在但类型错误、为 `null`/非有限数或 `classes` 不是对象，则整个权重段判为 `invalid_weights` 且该段不应用（段内原子，不做逐类跳过）；未知类条目不参与合法性判定 |
| `rationale_codes` | 否 | 字符串数组，供日志/前端展示；不得包含交易指令或下单参数 |
| `evidence_refs` | 否 | 上游文件锚点或 URL；V15 不抓取这些引用 |

`slot_group_quotas` 只调整**软配额**。下列字段不属于 v1 提案：

```text
MAX_CONCURRENT_POSITIONS（全局硬上限 5）
group_hard_caps / V15_SLOT_OVERFLOW_MAX
V15_MARGIN_TARGET_PCT（账户保证金总目标）
V15_COIN_MARGIN_CAP_PCT（单币硬顶）
budget_tier / risk_band 覆盖
杠杆、仓位张数、网格层数、TP/SL、入场 confidence/tier
白名单、交易开关、6T macro gate
```

周期判断若要影响风险档或宏观开关，应走既有 `martin_risk_policy` / 6T 覆盖契约或未来的 `v2` 参数契约，不能塞进 v1 的扩展字段被执行。未知字段可以保留，但消费方在同一主版本内忽略未知字段，避免扩展字段破坏旧版本。

## 4. Python 接口与生效模式

建议新增 `lib/class_parameter_provider.py`，保持 `asset_budget_policy.py` 为无 IO 的纯策略层。

```python
from typing import Mapping, Protocol

class ClassParameterProvider(Protocol):
    name: str
    def load(self) -> "ClassParameterProviderResult": ...

class NullClassParameterProvider:
    name = "none"
    def load(self) -> ClassParameterProviderResult:
        ...

class JsonFileClassParameterProvider:
    name = "file"
    def __init__(self, path: str, *, max_age_days: int = 100): ...
    def load(self) -> ClassParameterProviderResult:
        ...
```

结果对象至少包含：

```text
status: disabled | no_proposal | validated_shadow | validated_shadow_partial
        | applied | partial_applied | blocked_double_count
        | source_missing | bad_json | schema_mismatch
        | expired | not_yet_available
        | invalid_quota | invalid_weights | invalid_parameters | error
proposal: 规范化后的提案或 None
source_hash: sha256(raw_bytes) 或 None
source_idempotency_key: str | None
segments:
  slot_group_quotas: {present, valid, applied, value, errors}
  budget_weights:    {present, valid, applied, value, errors}
warnings: list[str]
loaded_at: ISO8601
```

`segments.*.applied` 表示在当前 `mode` 与安全门禁下是否真正进入 effective policy；shadow 模式即使段合法也必须为 `false`。`status` 是可直接展示的顶层聚合码，前端不需要根据 segments 再推导一次是否生效。

配置键：

```text
V15_CLASS_PARAM_PROVIDER = none | file     # 默认 none；未来可扩展 allocation_plan / http
V15_CLASS_PARAM_MODE = off | shadow | enforce  # 默认 shadow；provider=none 时不发生 IO
V15_CLASS_PARAM_PROPOSAL_PATH = <v15_class_parameters.v1.json 路径>
V15_CLASS_PARAM_MAX_AGE_DAYS = 100
V15_CLASS_PARAM_ALLOW_K_CLASS_OVERLAP = false  # 仅显式风险接受时置 true
```

生效优先级：

```text
内置默认
  ← 静态环境变量 V15_SLOT_GROUP_QUOTAS / V15_CLASS_BUDGET_WEIGHTS
  ← 仅当 provider=file 且 mode=enforce、提案有效时，由提案覆盖软配额与权重乘数
```

`shadow` 模式必须完成读取、校验、边界夹紧和审计，但返回的 effective policy 仍来自静态配置；合法段状态为 `validated_shadow`，存在被拒绝段时为 `validated_shadow_partial`。`off` 或 `provider=none` 时不得读取提案文件。任何 `expired/invalid/error` 都不得阻断交易主链路，未应用的段回退到静态配置，并在 `class_policy_snapshot.parameter_provider` 与日志中记录原因码。

状态聚合规则（避免“段级隔离”后单状态无法表达结果）：

- 隔离边界只有两个段：`slot_group_quotas` 与 `budget_weights`。每段内部采用原子校验：配额段任一组非法则整段拒绝；权重段任一已知类结构非法则整段拒绝。
- 提案级错误（`bad_json`、`schema_mismatch`、`expired`、`not_yet_available`）在段解析前失败，两段均不应用。
- 当两个段都出现且都非法时，顶层状态固定为 `invalid_parameters`，并在 `segments.*.errors` 保留各自的具体错误；只有配额段非法时用 `invalid_quota`，只有权重段非法时用 `invalid_weights`。若提案只含一个段，则另一个段 `present=false`，不视为“两段都非法”。

| 模式 | 全部存在段合法 | 仅一个段合法/可应用 | 全部存在段不可应用 |
|---|---|---|---|
| `shadow` | `validated_shadow`（所有段 `applied=false`） | `validated_shadow_partial`（所有段 `applied=false`，但 `valid` 按段区分） | 单段非法用 `invalid_quota` / `invalid_weights`；两段同坏用 `invalid_parameters` |
| `enforce` | `applied`（所有合法段 `applied=true`） | `partial_applied`（仅合法段 `applied=true`） | 单段非法用 `invalid_quota` / `invalid_weights`；两段同坏用 `invalid_parameters`；所有段 `applied=false` |
| enforce 但命中 §5 双计权门禁 | `blocked_double_count`，所有段 `applied=false` | 同左 | 同左 |

未知类被忽略并写 warning，但不会使已知类的权重段失败；数值越界采用夹紧而不是拒绝该字段。运行时硬顶、双计权开关和静态配额来源由 resolver（`resolve_effective_policy`）结合运行时配置裁决，文件 Provider 本身只负责读取和结构/时间/数值校验。

权重生效公式：

```text
effective_budget_weight[c] =
    base_budget_weight[c]
    × clamp(proposal.classes[c].budget_weight_multiplier, 0.7, 1.3)
```

软配额生效值必须先通过合计、`0..5` 与运行时硬顶校验；配额段失败时仅拒绝配额段，合法的权重段仍可单独生效，反之亦然。权重段内部原子接受/拒绝，不做逐类部分应用。段级结果与顶层 `partial_applied` / `validated_shadow_partial` 必须同时落审计，禁止只写一个 `invalid_quota` 而无法判断权重段是否生效。

## 5. 与现有 `k_class` 的关系

现有 `allocation_reader` 输出的 `k_class` 会在 `V15_SELECT_MODE=on` 且 `V15_CYCLE_ALLOC_ENABLED=true` 时进入每币预算乘数。新契约的 `budget_weight_multiplier` 会改变类别预算线和 `class_target`。

两者在未来同时启用时可能对同一周期信号重复计权。本期 `V15_CLASS_PARAM_PROVIDER=none`、`V15_CYCLE_ALLOC_ENABLED` 默认 false，不存在叠加。未来从 shadow 转 enforce 前，必须在接入 SPEC 中明确选择：

1. 周期类别信号只通过 `budget_weight_multiplier` 生效，并关闭/替代旧 `k_class` 预算乘数；或
2. 两者定义为正交因子（例如一个管槽位/预算池，一个管选币强度），给出乘积边界与回测证据。

在未完成上述定义和对照实验前，不得让同一个 `rel_delta` 同时放大两条预算路径。

运行时门禁采用**fail-closed**：当 `mode=enforce`、`V15_SELECT_MODE=on` 且 `V15_CYCLE_ALLOC_ENABLED=true` 同时成立，且未显式设置 `V15_CLASS_PARAM_ALLOW_K_CLASS_OVERLAP=true` 时，Provider 不得应用任何提案段，顶层状态为 `blocked_double_count`，warnings 包含 `CYCLE_DOUBLE_COUNT_RISK`，effective policy 全部沿用静态配置。`shadow` 模式不改变资金路径，可正常输出差异和 `CYCLE_DOUBLE_COUNT_RISK` 预警，但必须提示“切 enforce 会被阻断”。若用户显式设置 overlap 豁免，enforce 可继续，但审计 warnings 必须保留同一风险码，且启动日志为高优先级 WARN。

## 6. 审计与只读 API

`state.class_policy_snapshot.parameter_provider` 至少记录：

```text
name
mode
status
schema
as_of
generated_at
source_hash
source_idempotency_key
segments
static_quota_source
effective_slot_group_quotas
effective_budget_weights
proposed_slot_group_quotas
proposed_budget_weight_multipliers
warnings
evaluated_at
```

`source_hash` 是提案原始字节的 SHA-256，同时作为轮询幂等键；`source_idempotency_key` 仅用于携带上游提供的业务幂等标识。`static_quota_source` 保留 Provider 覆盖前的配额来源（`default|env_group_quotas|legacy_class_quotas_derived`）；当配额段真正应用时，API 顶层 `quota_source="provider_enforce"`，否则保持静态来源。

`GET /api/v15-ct/account-overview` 的 `parameter_provider` 字段原样透传该审计对象；API 不读取提案文件，也不重新计算映射。前端设计图新增 M5「周期参数提供方（预留）」：`none/off` 时显示“未接入”，`shadow` 时显示“影子校验中，不生效”，`enforce` 时显示“已生效 + as_of/source_hash”，异常时显示降级原因。

`entry_blocks` 不需要新增提案全文；如阻断发生，可引用 `parameter_provider_status` 与 `source_hash`，避免每个币的阻断块重复存储大对象。

## 7. 未来接入 `allocation_plan.v1` 的前置工作

未来真正接入周期模块时，建议按以下顺序推进，另立 SPEC 与回测：

1. **确定槽位映射函数**：把周期阶段、`target/rel_delta`、组合权重或趋势概率映射为和为 5 的组配额整数；定义切换频率、滞回和最短保持期，避免季度产物更新导致槽位频繁摆动。
2. **定义商品聚合**：明确 `COMM` 与 `GOLD`（以及未来能源/农产品）如何映射到 `commodity` 预算线；若贵金属和工业金属周期分化扩大，拆成 `precious_metal` / `industrial_metal` 两个类和独立预算线。
3. **影子对照**：至少积累一轮完整周期产物更新，比较固定 `3/2` 与提案配额下的候选、阻断、保证金利用率和成交；不得直接实盘 enforce。
4. **PIT 与时效核查**：使用 `generated_at/available_at`，防止读取尚未发布或过期产物；季度产物的 `ttl_seconds` 与现有 100 天读取窗口对齐。
5. **权重重复计权审查**：按第 5 节处理 `k_class` 与 `budget_weight_multiplier` 的关系。
6. **上线开关与回滚**：先 `provider=file,mode=shadow`，审计稳定后再单独评审切 `enforce`；回滚只需把 provider 设为 `none` 并重启，不迁移 state、不强平旧仓。

## 8. 本期验收

- `NullClassParameterProvider` 在默认配置下零文件 IO，effective quotas/weights 与静态配置一致。
- `JsonFileClassParameterProvider` 能读取合法 v1 提案；`shadow` 不改 effective policy，`enforce` 才改。
- 错误 JSON、错误 schema、过期、未到 `available_at`、配额和不为 5、配额超过运行时硬顶、乘数结构非法均有确定性状态码和 warning，且不抛到交易主循环；越界数值被夹紧并留 warning。
- 配额段非法而权重段合法时，enforce 状态为 `partial_applied`，且 `segments.slot_group_quotas.applied=false`、`segments.budget_weights.applied=true`；反向场景同理。
- 配额与权重两段同时出现且非法时，状态为 `invalid_parameters`；权重段内任一已知类结构错误会导致整段拒绝。
- 命中 `k_class` 双计权门禁且无显式豁免时，enforce 状态为 `blocked_double_count`，不得应用任一段。
- 同一文件内容生成相同 `source_hash` 与规范化结果；重复轮询幂等。
- trader 与 API 不 import 40/62 域的 `scripts/` 或内部模块。
- 前端设计图 M5 与本契约字段一致；本期不实现真实周期映射。
