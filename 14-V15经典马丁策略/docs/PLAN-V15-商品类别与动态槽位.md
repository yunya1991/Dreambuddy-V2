# PLAN：V15 商品类别 + 传统资产组动态槽位

> **For agentic workers:** REQUIRED SUB-SKILL: Use `test-driven-development` / `dream-tdd-dev-workflow` 按任务推进；步骤使用 `- [ ]` 跟踪。提交需用户明确授权。
> 日期：2027-01-01
> 来源 SPEC：[SPEC-V15-商品类别与动态槽位.md](./SPEC-V15-商品类别与动态槽位.md)
> 三图：[arch](./DESIGN-V15-商品类别与动态槽位-arch.md) / [data](./DESIGN-V15-商品类别与动态槽位-data.md) / [frontend](./DESIGN-V15-商品类别与动态槽位-frontend.html)
> 状态：**Task 1–7 本地实现与 V15 全量测试已完成（2027-01-02）**；Task 8 的精确提交、push、云端部署与重启验收仍需用户明确授权。
>
> 实现备注：API 的生效配额/权重以新鲜 `state.class_policy_snapshot.parameter_provider.effective_*` 为准；snapshot 缺失/过期时回退 API 静态配置且不应用 `effective_*`，但保留历史 Provider 审计。`.env.v15` 被 `.gitignore` 忽略，新增样例键保持注释，避免 config_loader 重载文件覆盖测试注入 env。
>
> 代码审查修订（2027-01-02）：已补齐旧 `V15_CLASS_SLOT_QUOTAS` → `budget_weights` 派生、全局槽 AND 与 `V15_CLASS_QUOTA_ENFORCE=false` 口径、snapshot 1800 秒 TTL 降级、`V15_ASSET_CLASS_OVERRIDES` 在 API/snapshot 汇总中的一致性、Provider 段 warnings/errors 分离与提案乘数扁平化。V15 全量 `pytest tests -q` 通过，B-001/B-003 与 diagnostics 通过。

**Goal：** 把 XAG/XCU 归入独立 `commodity` 预算类，与 `us_stock` 共享 `tradfi` 槽位组，并在全局 5 槽内支持受控闲置槽溢出。

**Architecture：** 纯策略层负责分类、组槽位、active/prospective 预算槽位和配置兼容；`class_parameter_provider` 提供版本化周期参数提案的文件读取、校验和 shadow/enforce 接缝；trader 负责接线、审计落块和 class policy snapshot；capital manager 接收 risk context 的候选态结果，不再用旧类配额二次裁决；v15-api 只读聚合 state、snapshot 与实时权益。前端本期只交付设计稿与 API 契约，不改监控页面。

**Tech Stack：** Python 3、pytest、OKX REST、`v15-trader.service` / `v15-api.service`、systemd EnvironmentFile。

---

## 文件结构

| 文件 | 责任 | 动作 |
|---|---|---|
| `lib/asset_tp_profile_provider.py` | 一级资产分类归一 | 修改 `commodity` 返回值 |
| `lib/asset_budget_policy.py` | 组映射、配额迁移、溢出裁决、预算权重、active/prospective、snapshot 纯函数 | 主要修改 |
| `lib/class_parameter_provider.py` | `v15_class_parameters.v1` 文件读取、TTL/hash/边界校验、none/file Provider、shadow/enforce 合并 | 新建 |
| `lib/capital_manager.py` | 默认值统一；接收组/预算槽位参数；构造候选态 class budget | 修改 |
| `core/v15_trader.py` | 多龙头聚合、risk context、全局槽阻断、`entry_blocks`、`class_policy_snapshot`、传参 | 主要修改 |
| `lib/v15_api_server.py` | `/api/v15-ct/account-overview` 增加只读 policy 对象与 stale 标记 | 修改 |
| `tests/test_v15_asset_budget_policy.py` | 分类、配额、溢出、预算槽位单测 | 修改/扩充 |
| `tests/test_v15_slot_group_wiring.py` | trader/capital/API 接线测试 | 新建 |
| `tests/test_class_parameter_provider.py` | 提案 schema、TTL、hash、shadow/enforce、失败降级测试 | 新建 |
| `tests/test_v15_account_policy_api.py` | 只读聚合 helper 与降级测试 | 新建 |
| `tests/test_capital_optimizer_tp_policy.py` | 更新 XAG/XCU 类别断言 | 修改 |
| `tests/test_entry_quality_gate_wiring.py` | 适配新增 context/字段与源码契约 | 修改 |
| `config/.env.v15`、`docs/CONFIGURATION_GUIDE.md`、`docs/API_SPEC.md` | 配置与接口文档 | 修改 |
| `docs/CONTRACT-V15-类别参数周期提供方-v1.md` | 周期参数提案版本化契约（已建） | 按实现结果校准示例 |
| `docs/DESIGN-V15-商品类别与动态槽位-{arch,data}.md`、`-frontend.html` | 已补 Provider/M5；实现后回填实际字段 | 小幅修订 |

> 不修改 `experiments/ab-trading/monitor.html`；其前端设计稿已定义未来观测卡片。若执行中决定同步实现页面，应另开任务并遵守“只渲染 API 字段、不重算”。

---

## Task 1：资产分类与纯槽位组策略（RED → GREEN）

**Files：**

- Modify: `lib/asset_tp_profile_provider.py`
- Modify: `lib/asset_budget_policy.py`
- Test: `tests/test_v15_asset_budget_policy.py`
- Test: `tests/test_capital_optimizer_tp_policy.py`

- [ ] **Step 1：先写失败测试——分类**

在 `tests/test_v15_asset_budget_policy.py` 增加：

```python
@pytest.mark.parametrize("symbol", ["XAG", "XCU", "XAU"])
def test_commodity_assets_canonicalize_to_commodity(symbol):
    assert abp.resolve_asset_class(symbol) == "commodity"


def test_tradfi_group_contains_us_stock_and_commodity():
    group_map = abp.parse_group_map(abp.DEFAULT_SLOT_GROUP_MAP_RAW)
    assert abp.resolve_slot_group("NVDA", group_map) == "tradfi"
    assert abp.resolve_slot_group("XAG", group_map) == "tradfi"
    assert abp.resolve_slot_group("BTC", group_map) == "crypto"
```

同时把 `tests/test_capital_optimizer_tp_policy.py` 中 XCU/XAG 的 `== "crypto"` 改为 `== "commodity"`，并保留“TP 参数仍等同原 crypto 动态参数”的断言。

- [ ] **Step 2：运行确认 RED**

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests/test_v15_asset_budget_policy.py tests/test_capital_optimizer_tp_policy.py -q
```

预期：`commodity` 相关断言失败，`parse_group_map` / `resolve_slot_group` 不存在。

- [ ] **Step 3：实现分类与默认常量**

在 `asset_tp_profile_provider.canonical_asset_class` 中，将 `commodity/precious_metal/industrial_metal` 分支从 `return "crypto"` 改为 `return "commodity"`；`build_asset_tp_profile` 增加显式 `commodity` 分支，参数与现有 crypto 动态 profile 完全一致，但 `"asset_class": "commodity"`。

在 `asset_budget_policy.py` 增加并导出：

```python
DEFAULT_TOTAL_SLOTS = 5
DEFAULT_SLOT_GROUP_MAP = {
    "crypto": "crypto",
    "us_stock": "tradfi",
    "commodity": "tradfi",
}
DEFAULT_GROUP_QUOTAS = {"crypto": 3, "tradfi": 2}
DEFAULT_SLOT_OVERFLOW_MAX = 1
DEFAULT_GROUP_HARD_CAPS = {"crypto": 4, "tradfi": 3}
DEFAULT_CLASS_BUDGET_WEIGHTS = {"crypto": 3, "us_stock": 2, "commodity": 1}
DEFAULT_BUDGET_LEADERS = {
    "crypto": "BTC",
    "us_stock": "SPY",
    "commodity": "XAU|XCU",
}
DEFAULT_BUDGET_TIER_MODE = "leader"
DEFAULT_BUDGET_TIER_FALLBACK = "defensive"
BUDGET_POLICY_SCHEMA_V2 = "class_budget_pool.v2"
CLASS_POLICY_SNAPSHOT_SCHEMA = "class_policy_snapshot.v1"
```

新增函数契约：

```python
def parse_group_map(raw: Any) -> dict[str, str]: ...
def resolve_slot_group(asset_class: str, group_map: Mapping[str, str]) -> str: ...
def parse_weight_map(raw: Any, defaults: Mapping[str, int]) -> dict[str, float]: ...
def derive_group_quotas(
    *,
    explicit_group_quotas: Any,
    legacy_class_quotas: Any,
    group_map: Mapping[str, str],
    total_slots: int = DEFAULT_TOTAL_SLOTS,
) -> tuple[dict[str, int], str, list[str]]:
    """返回 quotas、quota_source、warnings。

    优先级：
    1. explicit_group_quotas 非空 -> quota_source="env_group_quotas"，复用 normalize_class_quotas；
    2. legacy_class_quotas 非空 -> 按组取组内实际出现类别的 max quota；
       quota_source="legacy_class_quotas_derived"；
    3. 都为空 -> DEFAULT_GROUP_QUOTAS，quota_source="default"。
    """
```

- [ ] **Step 4：实现组用量与槽位裁决**

```python
def summarize_group_usage(
    class_usage: Mapping[str, Mapping[str, Any]],
    group_map: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    """每组返回 {group, positions, classes, overflow_used}。"""


def evaluate_slot_group(
    *,
    asset_class: str,
    class_positions: int,
    total_positions: int,
    group_map: Mapping[str, str],
    group_quotas: Mapping[str, int],
    group_hard_caps: Mapping[str, int],
    overflow_max: int = 1,
    quota_enforce: bool = True,
) -> dict[str, Any]:
    """返回 SPEC §3.3/§6.1 的组槽位字段与 reason/warning codes。"""
```

裁决顺序必须是：

1. 解析 group；`group_positions` 由调用方传入或从 `group_usage` 取。
2. `group_positions >= hard_cap` → `SLOT_GROUP_HARD_CAP_EXCEEDED`，`slot_overflow_allowed=False`，`budget_slots_prospective=None`。
3. `group_positions < soft_quota` → 基础槽允许，`overflow=False`，`slot_donor_group=None`。
4. 已用溢出总数 `sum(max(0, positions[g]-soft[g])) >= overflow_max`、无 donor 或 `total_positions >= total_slots` → `SLOT_OVERFLOW_UNAVAILABLE`。
5. 其他组存在 `positions[d] < quota[d]` → 允许溢出；donor 按“缺口最大、组名字典序”稳定选择，写 `slot_donor_group`。
6. `quota_enforce=False` 时组码进入 `warning_codes`，`allowed=True`；全局槽门不受影响。

- [ ] **Step 5：写槽位裁决参数化测试**

至少覆盖 SPEC §7.1 的 2、6、7、8、12、13：

```python
@pytest.mark.parametrize(
    "klass,positions,quotas,expected_group",
    [("NVDA", 1, {"crypto": 3, "tradfi": 2}, "tradfi"),
     ("XAG", 0, {"crypto": 3, "tradfi": 2}, "tradfi")],
)
def test_tradfi_group_usage(...): ...


def test_crypto_can_borrow_tradfi_idle_slot():
    decision = abp.evaluate_slot_group(
        asset_class="crypto", class_positions=3, total_positions=4,
        group_map={"crypto": "crypto", "us_stock": "tradfi", "commodity": "tradfi"},
        group_quotas={"crypto": 3, "tradfi": 2},
        group_hard_caps={"crypto": 4, "tradfi": 3},
    )
    assert decision["allowed"] is True
    assert decision["slot_overflow_allowed"] is True
    assert decision["slot_donor_group"] == "tradfi"


def test_group_hard_cap_blocks_even_with_global_slot():
    decision = abp.evaluate_slot_group(
        asset_class="crypto", class_positions=4, total_positions=4,
        group_quotas={"crypto": 3, "tradfi": 2},
        group_hard_caps={"crypto": 4, "tradfi": 3},
    )
    assert decision["allowed"] is False
    assert "SLOT_GROUP_HARD_CAP_EXCEEDED" in decision["reason_codes"]
```

另写：旧 `V15_CLASS_SLOT_QUOTAS=crypto:3,us_stock:2` 派生 `tradfi=2`；`V15_CLASS_QUOTA_ENFORCE=false` 时 `allowed=True` 且组码在 `warning_codes`。

- [ ] **Step 6：实现 active/prospective 预算槽位**

```python
def budget_slots_for_class(
    *,
    asset_class: str,
    class_positions: int,
    budget_weights: Mapping[str, float],
    group_map: Mapping[str, str],
    group_hard_caps: Mapping[str, int],
    slot_allowed: bool,
) -> tuple[int, int | None]:
    """active = min(hard_cap, max(weight, positions))；
    prospective 仅在 slot_allowed=True 时为
    min(hard_cap, max(weight, positions + 1))，否则 None。
    """
```

更新 `build_class_budget` / `build_all_class_budgets`：

- 增加 `budget_weight`、`budget_slots_active`、`budget_slots_prospective`、`slot_group`、`group_positions`、`group_soft_quota`、`group_hard_cap`、`slot_overflow_allowed`、`slot_donor_group`。
- target 公式使用显式传入的 `budget_slots`；保留 `slot_quota` 作为兼容入参/输出别名。
- 槽位阻断不再由 `positions >= quota` 在预算函数内独立决定；若传入 `slot_decision`，合并其 `allowed/reason_codes/warning_codes`。未传时保留旧调用方兼容行为。
- `aggregate_target_*` 不再宣称等于账户 80% 目标；新增 `budget_weights_sum` 与 `weights_are_class_lines_not_additive_account_cap=True`。

- [ ] **Step 7：运行策略测试至 GREEN**

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests/test_v15_asset_budget_policy.py tests/test_capital_optimizer_tp_policy.py -q
```

预期：全部通过。若旧测试断言 `aggregate_target_pct == global_pct`，按新口径改为断言各类 target、`budget_weights_sum=6` 与“不可加总”标志，不恢复旧总和语义。

---

## Task 2：龙头风险聚合与 policy snapshot 纯函数

**Files：**

- Modify: `lib/asset_budget_policy.py`
- Test: `tests/test_v15_asset_budget_policy.py`
- Test: `tests/test_v15_account_policy_api.py`

- [ ] **Step 1：先写多龙头聚合测试**

```python
def test_aggregate_leader_risks_takes_most_conservative_tier():
    agg = abp.aggregate_leader_risks({
        "XAU": {"risk_band": "low"},
        "XCU": {"risk_band": "middle"},
    })
    assert agg["budget_tier"] == "neutral"
    assert agg["leader_status"] == "ok"


def test_aggregate_leader_risks_partial_failure():
    agg = abp.aggregate_leader_risks({
        "XAU": {"risk_band": "low"},
        "XCU": None,
    })
    assert agg["budget_tier"] == "risk_on"
    assert agg["leader_status"] == "partial"
```

全失败时返回 `budget_tier=None`、`leader_status="unavailable"`，由调用方套 `V15_BUDGET_TIER_DEFAULT=defensive`。

- [ ] **Step 2：实现 `aggregate_leader_risks` 与 `build_policy_snapshot_payload`**

snapshot 结构按 SPEC §6.3 扩展，至少包含：

```python
{
  "schema": "class_policy_snapshot.v1",
  "evaluated_at_ms": int,
  "quota_source": str,
  "config_warnings": list[str],
  "groups": {...},
  "classes": {
      "commodity": {
          "budget_tier": "neutral",
          "leader": "XAU|XCU",
          "leader_status": "ok",
          "leader_risk_bands": {"XAU": "low", "XCU": "middle"},
      }
  },
}
```

纯函数只负责序列化和合并；行情请求仍在 `v15_trader._evaluate_class_leader_risk`。

- [ ] **Step 3：新增 stale block helper 测试**

```python
def test_entry_block_is_stale_only_before_latest_poll_window():
    assert abp.is_entry_block_stale(
        block_ts=1_700_000_000, last_poll_iso="2023-11-15T00:10:00+00:00"
    ) is True
```

实现 `is_entry_block_stale(block_ts, last_poll_iso, current_ts=None, window_sec=1800)`。采用“最近一轮扫描窗口”而不是简单比较时间先后，因为 `last_poll` 在轮询结束时写入，必然晚于轮内 block 时间。

- [ ] **Step 4：运行测试**

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests/test_v15_asset_budget_policy.py -q
```

---

## Task 2B：周期参数 Provider seam（本期默认不生效）

**Files：**

- Create: `lib/class_parameter_provider.py`
- Create: `tests/test_class_parameter_provider.py`
- Modify: `lib/asset_budget_policy.py`（仅在需要 effective policy 纯合并函数时）

- [ ] **Step 1：先写契约测试**

按 [CONTRACT-V15-类别参数周期提供方-v1.md](./CONTRACT-V15-类别参数周期提供方-v1.md) 构造临时 JSON，覆盖：

1. `NullClassParameterProvider.load()` 返回 `status="disabled"`，且不接收路径、不读文件。
2. 合法 `v15_class_parameters.v1` 在 `mode="shadow"` 下返回 `status="validated_shadow"`、规范化 proposal、`source_hash`，但 `resolve_effective_policy(...)` 的 quotas/weights 仍等于静态值。
3. 同一提案在 `mode="enforce"` 下把 `crypto/tradfi` 软配额与 `budget_weight_multipliers` 合并为 effective weights。
4. 配额和不为 5、组缺失、配额超过运行时 hard cap、权重段结构非法、schema 不匹配、JSON 损坏、`generated_at` 过期、`available_at` 在未来，分别得到契约中的 status；配额段非法时不影响合法权重段，enforce 顶层状态为 `partial_applied`，并断言 `segments.*.applied`。
5. 权重段内任一已知类值类型错误时整段拒绝（不逐类跳过）；配额与权重两段同时非法时状态固定为 `invalid_parameters`，具体错误保留在 `segments.*.errors`。
6. 乘数越界采用夹紧并写 warning，不应判为权重段非法。
7. `mode="off"` 或 `provider="none"` 时零 IO；未知 provider 回退 none 并产生 warning。
8. 同一文件内容两次读取的 `source_hash` 与 `proposal` 相同。
9. `enforce + SELECT_MODE=on + CYCLE_ALLOC_ENABLED=true` 默认得到 `blocked_double_count` 且零段应用；设置 `ALLOW_K_CLASS_OVERLAP=true` 后可应用但保留 `CYCLE_DOUBLE_COUNT_RISK` warning。

测试示例：

```python
def test_shadow_proposal_does_not_change_effective_quota(tmp_path):
    path = tmp_path / "params.json"
    path.write_text(json.dumps({
        "schema": "v15_class_parameters.v1",
        "generated_at": "2027-01-01T00:00:00+00:00",
        "slot_group_quotas": {"crypto": 4, "tradfi": 1},
        "classes": {"commodity": {"budget_weight_multiplier": 1.2}},
    }), encoding="utf-8")
    result = JsonFileClassParameterProvider(str(path)).load(now=NOW)
    effective = resolve_effective_policy(
        base_group_quotas={"crypto": 3, "tradfi": 2},
        base_budget_weights={"crypto": 3, "us_stock": 2, "commodity": 1},
        result=result, mode="shadow",
        group_hard_caps={"crypto": 4, "tradfi": 3},
    )
    assert effective.group_quotas == {"crypto": 3, "tradfi": 2}
    assert effective.budget_weights["commodity"] == 1.0
    assert result.status == "validated_shadow"
    assert result.segments["slot_group_quotas"]["applied"] is False
```

- [ ] **Step 2：运行确认 RED**

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests/test_class_parameter_provider.py -q
```

- [ ] **Step 3：实现 Provider 与校验**

`ClassParameterProvider` Protocol、`ProviderResult` dataclass、`NullClassParameterProvider`、`JsonFileClassParameterProvider`。文件读取必须只读；解析 `generated_at`、`available_at`、`ttl_seconds` / `V15_CLASS_PARAM_MAX_AGE_DAYS`；hash 使用原始字节 `hashlib.sha256(...).hexdigest()`。

`resolve_effective_policy(...)` 必须接收 `mode`、`group_hard_caps`、`k_class_overlap_active`（或等价的运行时开关快照）与 `allow_k_class_overlap`，输出：

```text
group_quotas
budget_weights
quota_source
static_quota_source
applied_segments
proposed_group_quotas
proposed_budget_weight_multipliers
status
segments
warnings
source_hash
source_idempotency_key
```

乘数夹紧 `[V15_CLASS_BOUND_MIN=0.7, V15_CLASS_BOUND_MAX=1.3]`；effective weight = base weight × clamped multiplier，保留小数，不把预算槽等价物强转 int。组配额必须为 `0..5` 整数、两组齐全、和为 5，且 `quota <= group_hard_caps[group]`；不合法则只拒绝配额段并给 `invalid_quota`。当配额段实际应用时 `quota_source="provider_enforce"`，否则保持传入的静态来源并写到 `static_quota_source`。Provider 不得返回或修改硬顶、全局槽、margin target、tier。

- [ ] **Step 4：运行 GREEN**

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests/test_class_parameter_provider.py tests/test_v15_asset_budget_policy.py -q
```

---

## Task 3：capital manager 接线与默认值收敛

**Files：**

- Modify: `lib/capital_manager.py`
- Test: `tests/test_v15_margin_envelope.py`
- Test: `tests/test_v15_asset_budget_policy.py` 或新建 `tests/test_v15_slot_group_wiring.py`

- [ ] **Step 1：先写资金层透传测试**

新建 `tests/test_v15_slot_group_wiring.py`，用 monkeypatch 固定 `_resolve_capital_budget` 与 OKX 请求，调用 `calculate_per_coin_allocation`，断言：

1. 传入 `budget_slots_prospective=1`、`class_used_margin=0`、`budget_tier="neutral"` 时，class budget target ≈ `equity×0.4×1/5`，且 `class_room` 进入 envelope 夹紧。
2. 传入 `slot_decision={"allowed": False, "reason_codes": [...]}` 时，返回体保留组字段和原因码（最终是否在 trader 层提前拦截由 Task 4 验证）。
3. 资金层不得重新读取 `V15_CLASS_SLOT_QUOTAS` 并把 `commodity` 当 0 配额；通过 monkeypatch 设置旧 env 后，传入的 prospective 槽位仍生效。

- [ ] **Step 2：运行确认 RED**

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests/test_v15_slot_group_wiring.py -q
```

- [ ] **Step 3：修改默认值与函数签名**

在 `capital_manager.py`：

- 从 `asset_budget_policy` import `DEFAULT_TOTAL_SLOTS`、`DEFAULT_MARGIN_TARGET_PCT`（如策略模块无常量则在本任务统一放到 `asset_budget_policy.py`）、`DEFAULT_BUDGET_TIER_MODE`、`DEFAULT_BUDGET_TIER_FALLBACK`、`parse_weight_map`、`derive_group_quotas`。
- `MAX_CONCURRENT_POSITIONS = get_config_int("MAX_CONCURRENT_POSITIONS", DEFAULT_TOTAL_SLOTS)`。
- `V15_MARGIN_TARGET_PCT` 默认 `0.80`。
- `V15_BUDGET_TIER_MODE` 默认 `leader`。
- `V15_BUDGET_TIER_DEFAULT` 默认 `defensive`。
- `calculate_per_coin_allocation(...)` 新增可选参数：

```python
slot_decision: dict | None = None,
budget_slots_active: int | None = None,
budget_slots_prospective: int | None = None,
slot_group: str | None = None,
group_positions: int | None = None,
group_soft_quota: int | None = None,
group_hard_cap: int | None = None,
slot_overflow_allowed: bool | None = None,
slot_donor_group: str | None = None,
budget_weight: float | None = None,
```

- `_build_runtime_class_budget` 接收这些参数，并把 `budget_slots_prospective` 作为 target/remaining 口径；`slot_quota` 输出为同一候选槽位的兼容别名。删除该函数内部对旧 `V15_CLASS_SLOT_QUOTAS` 的独立归一裁决，改为使用 Task 4 从 risk context 传入的组配置；直接调用资金函数且未传参时，才用 `derive_group_quotas` + `budget_slots_for_class` 生成兜底值。

- [ ] **Step 4：确保 envelope 与返回字段一致**

`_compute_margin_envelope` 已使用 `class_budget.class_budget_remaining_usd` 作为 `class_room`；不要新写第二套扣减。返回 alloc 中补充：

```text
slot_group, group_positions, group_soft_quota, group_hard_cap,
slot_overflow_allowed, slot_donor_group,
budget_weight, budget_slots_active, budget_slots_prospective
```

- [ ] **Step 5：更新受默认值影响的旧测试**

若旧测试依赖 `V15_MARGIN_TARGET_PCT=0` 或 `MAX_CONCURRENT_POSITIONS=6`，在测试内显式 `monkeypatch.setenv(...)`，不要为了兼容测试保留生产代码旧默认。运行：

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests/test_v15_margin_envelope.py tests/test_capital_budget_multiplier.py tests/test_v15_asset_budget_policy.py -q
```

---

## Task 4：trader 风险上下文、全局槽门与审计接线

**Files：**

- Modify: `core/v15_trader.py`
- Test: `tests/test_v15_slot_group_wiring.py`
- Modify: `tests/test_entry_quality_gate_wiring.py`

- [ ] **Step 1：先写 risk context 商品独立预算测试**

在 `tests/test_v15_slot_group_wiring.py` mock K 线、龙头评估与 `summarize_class_usage`，调用 `_build_entry_risk_context("XAG", ...)`，断言：

- `asset_class == "commodity"`、`slot_group == "tradfi"`；
- `class_used_margin == 0`（NVDA envelope 不计入商品）；
- `slot_decision.allowed is True`（tradfi 1/2）；
- `budget_slots_active == 1`、`budget_slots_prospective == 1`；
- `budget_tier == "neutral"`（XAU/XCU 最保守档）；
- 当 `group_positions["tradfi"]=2` 且 crypto 也满时，`slot_decision.allowed is False`，`budget_slots_prospective is None`。

- [ ] **Step 2：扩展 `_evaluate_class_leader_risk`**

保持函数名与缓存兼容；当 `leaders_map[klass]` 含 `|` 时：

1. 拆分多个龙头；
2. 逐个复用现有 K 线/评估逻辑（可抽取 `_evaluate_single_leader_risk`）；
3. 用 `aggregate_leader_risks` 合并；
4. 缓存 key 使用完整映射值（如 `commodity:XAU|XCU`）；
5. 全部失败时返回 `None`，由调用方套用 defensive 默认；部分失败返回聚合结果与 `leader_status=partial`。

`leaders_map` 必须按类合并默认值：以 `DEFAULT_BUDGET_LEADERS` 为底，再 `update(parse_class_value_map(get_config("V15_BUDGET_LEADERS", "")))`。空配置也必须保留 commodity 默认。

- [ ] **Step 3：在 `_build_entry_risk_context` 计算组槽位与双态预算**

用 `summarize_class_usage` + `summarize_group_usage` + `evaluate_slot_group` 生成 `slot_decision`；用 `budget_slots_for_class(slot_allowed=...)` 生成 active/prospective。context 增加：

```text
slot_decision
slot_group
group_positions / group_soft_quota / group_hard_cap
slot_overflow_allowed / slot_donor_group
budget_weight / budget_slots_active / budget_slots_prospective
class_policy_snapshot（按类别合并 tier/leader/status/usage 的可落盘对象）
```

`decision` 仍保持现有风险策略语义；类别预算由 capital manager 用 prospective target 裁决，不要在 risk policy 里重复实现资金公式。

- [ ] **Step 4：在 `execute_open_position` 中接线**

在现有 `_risk_decision.allowed` 检查之后、`calculate_per_coin_allocation` 之前增加组槽位拦截：

- `slot_decision.allowed is False` 时：写 `state.entry_blocks[coin]`，`source="slot_group"`，合并 `slot_decision.reason_codes/warning_codes` 与 SPEC §6.1 字段，记录日志，并调用现有通知函数（若适用），`return False`。
- 通过时把 Task 3 的新参数全部传入 `calculate_per_coin_allocation`。
- allocation 被预算/资金拒绝时，在现有 `entry_blocks[coin]` 中补齐 `slot_group`、`group_*`、`slot_donor_group`、`budget_slots_active/prospective`、`used_source`。
- 开仓成功并写入 `state.positions[coin]` 后，执行 `state.setdefault("entry_blocks", {}).pop(coin, None)`。

- [ ] **Step 5：补全局 5 槽阻断块**

定位轮询循环中的 `pos_count >= MAX_CONCURRENT_POSITIONS` 分支（当前只 `_log` + `_mark_outcome`）。在该分支增加：

```python
state.setdefault("entry_blocks", {})[coin] = {
    "reason": "GLOBAL_SLOT_CAP_EXCEEDED",
    "reason_codes": ["GLOBAL_SLOT_CAP_EXCEEDED"],
    "source": "global_slots",
    "global_positions": pos_count,
    "global_cap": MAX_CONCURRENT_POSITIONS,
    "ts": int(time.time()),
}
```

不新增即时 `save_state`，复用轮询末尾统一保存；若该分支后续 `continue` 跳过保存，需确认最终 `save_state(state)` 仍执行。

- [ ] **Step 6：接入 parameter provider 并写 class policy snapshot**

在轮询配置初始化处构造 provider：`V15_CLASS_PARAM_PROVIDER` 默认 `none`，`V15_CLASS_PARAM_MODE` 默认 `shadow`。每轮（或按文件 mtime/TTL 缓存）调用一次 `load()` 与 `resolve_effective_policy(...)`，把 `parameter_provider` 审计对象放入 `state["class_policy_snapshot"]`。

- `shadow/off/none`：effective quotas/weights 必须仍来自静态配置；proposal 只写入审计对象。
- `enforce` 且参数段有效：仅用 `segments.*.applied=true` 的 effective quotas/weights 覆盖传入 `evaluate_slot_group`、`budget_slots_for_class` 和资金层的配置。
- provider 错误不得抛出轮询；状态写入 snapshot 与日志。
- 若 `V15_SELECT_MODE=on` 且 `V15_CYCLE_ALLOC_ENABLED=true` 与 provider enforce 同时出现，默认 `blocked_double_count` 且不应用任何段；仅当 `V15_CLASS_PARAM_ALLOW_K_CLASS_OVERLAP=true` 时显式放行，并在 snapshot `warnings` 与启动高优先级日志保留 `CYCLE_DOUBLE_COUNT_RISK`。本期云端默认不满足该条件，且 provider=none。

snapshot 还需合并最近一次各类别的 tier、leader、status、组配额与时间戳。若全局槽门导致未调用 risk context，保留上一轮 snapshot，不清空；API 将其视为可能过期的 tier 来源。

- [ ] **Step 7：补充接线源码契约测试**

更新 `tests/test_entry_quality_gate_wiring.py` 中依赖 context 键数量或旧默认值的断言；新增 AST/源码契约测试，确保：

- `calculate_per_coin_allocation(` 调用包含 `budget_slots_prospective=`；
- 全局满分支包含 `GLOBAL_SLOT_CAP_EXCEEDED`；
- `V15_CLASS_SLOT_QUOTAS` 不再作为 trader/capital 运行时唯一配额源。

运行：

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests/test_v15_slot_group_wiring.py tests/test_entry_quality_gate_wiring.py -q
```

---

## Task 5：account-overview 只读 API 与 stale 阻断块

**Files：**

- Modify: `lib/v15_api_server.py`
- Create/Test: `tests/test_v15_account_policy_api.py`

- [ ] **Step 1：先写纯聚合测试**

新建测试，构造固定 `v15_state.json` 字典、权益 `3071.0`、`live_ok=True`、`exchange_positions=[...]` 和 `class_policy_snapshot`，调用新 helper（建议放 `asset_budget_policy.build_account_policy_view` 或新建 `lib/slot_accounting.py`），断言：

```text
slot_accounting.global_positions == 4
slot_accounting.global_cap == 5
slot_groups["tradfi"].positions == 1
class_budget_lines["commodity"].used_margin_usd == 0
class_budget_lines["commodity"].active_target_margin_usd ≈ 245.7
class_budget_lines["us_stock"].used_margin_usd ≈ 600.72
budget_policy_schema == "class_budget_pool.v2"
budget_weights_are_class_lines_not_additive_account_cap is True
```

并覆盖：OKX 失败时金额为 `None` 但槽位仍可算；state 缺失时 `slot_accounting=None + budget_error`；旧 state 无 `class_policy_snapshot` 时 `leader_status="unavailable"`、tier 使用保守配置默认。

- [ ] **Step 2：运行确认 RED**

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests/test_v15_account_policy_api.py -q
```

- [ ] **Step 3：实现聚合 helper 并接入 handler**

在 `_handle_account_overview` 已有 `v15_state`、`current_okx_eq`、`positions`（OKX/本地回退）基础上调用 helper，并把以下键加入成功响应：

```text
slot_accounting
slot_groups
class_budget_lines
budget_policy_schema
quota_source
config_warnings
account_margin_target_pct
budget_weights_are_class_lines_not_additive_account_cap
budget_error
parameter_provider
```

`parameter_provider` 直接取 `state.class_policy_snapshot.parameter_provider`；旧 state 缺失时返回 `name="none", mode="off", status="disabled", segments={...applied:false}` 的兼容对象，而不是 `null`，方便前端稳定渲染 M5。顶层 `quota_source` 与 `static_quota_source` 按 Provider 结果输出。API 不读取提案文件。

`exchange_positions` 仅在 `live_ok` 时填实际 OKX 仓位数；否则为 `None`。`state_updated_at` 取 `_load_v15_state_snapshot()` 对应文件的 `Path.stat().st_mtime` ISO 时间；不新增 state 键。

对 `entry_blocks` 每个 block 增加只读 `stale` 字段（不写回 state），用 `is_entry_block_stale` 与 `state.last_poll` 计算。不得删除或修改原始 block。

- [ ] **Step 4：API 源码契约测试**

在 `tests/test_v15_account_policy_api.py` 或现有 wiring 测试中断言 handler 源码包含 `"slot_accounting"`、`"class_budget_lines"`，且仍保留原 `"entry_blocks": entry_blocks` 与 `"positions_detail"`。

- [ ] **Step 5：运行 API 相关测试**

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests/test_v15_account_policy_api.py tests/test_entry_quality_gate_wiring.py -q
```

---

## Task 6：配置、文档与三图回填

**Files：**

- Modify: `config/.env.v15`
- Modify: `docs/CONFIGURATION_GUIDE.md`
- Modify: `docs/API_SPEC.md`
- Modify: `docs/SPEC-V15-商品类别与动态槽位.md`
- Modify: `docs/DESIGN-V15-商品类别与动态槽位-arch.md`
- Modify: `docs/DESIGN-V15-商品类别与动态槽位-data.md`

- [ ] **Step 1：补充本地配置样例（不改 V15_COINS）**

在 `config/.env.v15` 增加注释化或显式键（保持现有交易币白名单不动；Provider 默认 none，不配置提案路径）：

```dotenv
MAX_CONCURRENT_POSITIONS=5
V15_SLOT_GROUP_MAP=crypto:crypto,us_stock:tradfi,commodity:tradfi
V15_SLOT_GROUP_QUOTAS=crypto:3,tradfi:2
V15_SLOT_GROUP_HARD_CAPS=crypto:4,tradfi:3
V15_SLOT_OVERFLOW_MAX=1
V15_CLASS_BUDGET_WEIGHTS=crypto:3,us_stock:2,commodity:1
V15_BUDGET_LEADERS=crypto:BTC,us_stock:SPY,commodity:XAU|XCU
V15_BUDGET_TIER_MODE=leader
V15_BUDGET_TIER_DEFAULT=defensive
V15_CLASS_PARAM_PROVIDER=none
V15_CLASS_PARAM_MODE=shadow
# V15_CLASS_PARAM_PROPOSAL_PATH=/path/to/v15_class_parameters.v1.json
# V15_CLASS_PARAM_MAX_AGE_DAYS=100
# V15_CLASS_PARAM_ALLOW_K_CLASS_OVERLAP=false
```

- [ ] **Step 2：配置指南写清两层口径**

在 `CONFIGURATION_GUIDE.md` 的类别预算段落补充：组槽位与预算权重分离、旧 `V15_CLASS_SLOT_QUOTAS` 兼容派生、`V15_CLASS_QUOTA_ENFORCE=false` 只降级槽位强制、账户 80% 总保证金仍是共享门、预算权重和 6 不可加总；另说明 `V15_CLASS_PARAM_PROVIDER=none|file` 与 `off|shadow|enforce` 的区别，以及周期提案当前默认不生效。

- [ ] **Step 3：API 文档增加响应示例**

在 `API_SPEC.md` 的 `/api/v15-ct/account-overview` 增加 `slot_accounting`、`slot_groups`、`class_budget_lines`、`parameter_provider`、`quota_source`、`stale` 的字段表和“金额为保证金口径、state 为槽位口径、前端不重算、shadow 提案不是生效值”说明。

- [ ] **Step 4：回填三图与 SPEC**

数据图和架构图已补 `class_policy_snapshot` 与 Provider seam；实现完成后回填真实字段名并校准 M5。SPEC 状态从“草案/待评审”改为“已评审，实现中”，并在 §6.3 标明 tier/parameter_provider 来源为 `state.class_policy_snapshot`，缺失时 defensive/config fallback。保持图中无文件行号。

---

## Task 7：全量回归与本地证据

**Files：** 无新增。

- [ ] **Step 1：运行 V15 全量测试**

```bash
cd "14-V15经典马丁策略"
python3 -m pytest tests -q
```

预期：全绿。若有与本次无关的既有失败（工作区存在大量其他模块改动），只记录失败测试名与原因，不得通过删除断言或 `xfail` 掩盖本次回归。

- [ ] **Step 2：护栏检查**

```bash
cd /Users/zhangjiangtao/WorkBuddy/dreambuddy-v2
pre-commit run g61-sys-path --files \
  "14-V15经典马丁策略/lib/asset_budget_policy.py" \
  "14-V15经典马丁策略/lib/class_parameter_provider.py" \
  "14-V15经典马丁策略/lib/capital_manager.py" \
  "14-V15经典马丁策略/core/v15_trader.py" \
  "14-V15经典马丁策略/lib/v15_api_server.py"
```

不得新增跨域 `scripts/` import；测试中的 `sys.path.insert` 沿用现有 `# noqa: guard-sys-path`。

- [ ] **Step 3：本地只读冒烟（不下单）**

用 python import 纯策略和 helper，传入当前云端 state 的本地只读副本或构造样本，确认：`commodity remaining>0`、`us_stock remaining=0`、`tradfi group 1/2`、全局 `4/5`。不得在本地写云端/生产 state，不得连接下单接口。

- [ ] **Step 4：GetDiagnostics 检查改动文件**

确认无语法/类型明显错误；检查 git diff 只包含本需求文件，不暂存工作区中其他无关改动。

---

## Task 8：提交与云端部署（需用户单独确认部署/提交）

> 全局规则：只在用户明确要求时 commit/push；代码上云必须走 GitHub → 云端 `git pull --ff-only`，禁止 rsync/scp 代码。重启服务遵循 safe-service-restart。

- [ ] **Step 1：精确提交**

```bash
git add \
  "14-V15经典马丁策略/lib/asset_tp_profile_provider.py" \
  "14-V15经典马丁策略/lib/asset_budget_policy.py" \
  "14-V15经典马丁策略/lib/class_parameter_provider.py" \
  "14-V15经典马丁策略/lib/capital_manager.py" \
  "14-V15经典马丁策略/core/v15_trader.py" \
  "14-V15经典马丁策略/lib/v15_api_server.py" \
  "14-V15经典马丁策略/tests/test_v15_asset_budget_policy.py" \
  "14-V15经典马丁策略/tests/test_class_parameter_provider.py" \
  "14-V15经典马丁策略/tests/test_v15_slot_group_wiring.py" \
  "14-V15经典马丁策略/tests/test_v15_account_policy_api.py" \
  "14-V15经典马丁策略/tests/test_capital_optimizer_tp_policy.py" \
  "14-V15经典马丁策略/tests/test_entry_quality_gate_wiring.py" \
  "14-V15经典马丁策略/config/.env.v15" \
  "14-V15经典马丁策略/docs/CONFIGURATION_GUIDE.md" \
  "14-V15经典马丁策略/docs/API_SPEC.md" \
  "14-V15经典马丁策略/docs/CONTRACT-V15-类别参数周期提供方-v1.md" \
  "14-V15经典马丁策略/docs/SPEC-V15-商品类别与动态槽位.md" \
  "14-V15经典马丁策略/docs/DESIGN-V15-商品类别与动态槽位-arch.md" \
  "14-V15经典马丁策略/docs/DESIGN-V15-商品类别与动态槽位-data.md" \
  "14-V15经典马丁策略/docs/DESIGN-V15-商品类别与动态槽位-frontend.html" \
  "14-V15经典马丁策略/docs/PLAN-V15-商品类别与动态槽位.md"

git commit -m "feat(v15): add commodity slot group and dynamic quotas"
git push origin main
```

- [ ] **Step 2：云端备份与配置**

```bash
ssh dreambuddy-remote 'sudo -n cp -a /home/luke/.v15-trader.env /home/luke/.v15-trader.env.bak-$(date +%Y%m%d-%H%M%S); sudo -n -u luke -H cp -a "/home/luke/dreambuddy/14-V15经典马丁策略/data/v15_state.json" "/home/luke/dreambuddy/14-V15经典马丁策略/data/v15_state.json.bak-$(date +%Y%m%d-%H%M%S)"'
```

在 `/home/luke/.v15-trader.env` 追加/更新 Task 6 Step 1 的生产键；不要改 `V15_COINS`（白名单已含 XAG/XCU）。

- [ ] **Step 3：云端拉代码与测试**

```bash
ssh dreambuddy-remote 'sudo -n -u luke -H git -C /home/luke/dreambuddy pull --ff-only origin main'
ssh dreambuddy-remote 'cd "/home/luke/dreambuddy/14-V15经典马丁策略" && /home/luke/venv-trading/bin/python -m pytest tests/test_v15_asset_budget_policy.py tests/test_class_parameter_provider.py tests/test_v15_slot_group_wiring.py tests/test_v15_account_policy_api.py -q'
```

若云端工作树有运行期产物分叉，按项目规则 `git stash push -u → pull → stash pop`，不得强制覆盖。

- [ ] **Step 4：重启与证据验收**

```bash
ssh dreambuddy-remote 'sudo -n systemctl restart v15-trader v15-api'
ssh dreambuddy-remote 'systemctl is-active v15-trader v15-api'
ssh dreambuddy-remote 'journalctl -u v15-trader --since "3 min ago" --no-pager | tail -120'
ssh dreambuddy-remote 'curl -s http://127.0.0.1:8771/api/v15-ct/account-overview'
```

验收：日志和 API 显示 `quota_source=env_group_quotas`、`tradfi 1/2(hard3)`、`commodity used=0`、`tier=neutral`、全局 `4/5`、`parameter_provider.name=none/status=disabled`；XAG/XCU 是否入场由信号门决定。确认现有 BTC/UNI/AAVE/NVDA 持仓、网格 algo 单仍正常管理。本期云端 env 只加 `V15_CLASS_PARAM_PROVIDER=none` 与 `V15_CLASS_PARAM_MODE=shadow`，不配置上游提案路径。

- [ ] **Step 5：回滚**

代码 `git revert <commit>` 或 reset 到上一已部署 commit 后重启；env 从 `.bak-*` 恢复；state 不回滚、不迁移。注意新版开仓可能在 state 写入 `asset_class=commodity`，旧代码会将其预算桶归一到 crypto，标签与桶存在回滚期差异。

---

## Self-Review

### SPEC 覆盖

| SPEC 要求 | 任务 |
|---|---|
| commodity 分类、TP 标签不变参数 | Task 1 |
| tradfi 组、软/硬配额、溢出、donor | Task 1 |
| 新旧配额兼容与单一运行时入口 | Task 1 + Task 3 + Task 4 |
| 预算权重 1、active/prospective、不可加总 | Task 1 + Task 3 |
| 多龙头 XAU/XCU、部分失败、defensive 兜底、按类 merge | Task 2 + Task 4 |
| 全局槽阻断落块、成功开仓清块、stale | Task 4 + Task 5 |
| API `slot_accounting/groups/lines/parameter_provider`、state vs OKX 口径 | Task 5 |
| 周期参数契约、none/file Provider、shadow/enforce、hash/TTL/降级 | Task 2B + Task 4 + Task 5 |
| 配置/API 文档、三图回填 | Task 6 |
| 全量测试、护栏、云端验收/回滚 | Task 7 + Task 8 |
| 前端设计图 M1–M5 | 已完成；页面实现不在本期 |
| `allocation_plan.v1 → 槽位/权重` 正式映射、估值驱动 | 明确非目标；契约与未来接入步骤已文档化 |

### 待执行时注意

- `class_policy_snapshot` 是对 SPEC §6.3 的实现细化：tier 与 provider 审计由 trader 周期评估并落 state，API 不主动请求 OKX K 线或提案文件；Task 6 校准字段名。
- Provider 已固定为段级隔离：必须通过 `segments` 与 `partial_applied` / `validated_shadow_partial` 明确每段是否应用；实现不得退回只有单一 `status` 而无法判断权重段状态。
- 若实现中发现 API 进程已有可复用的 risk evaluator 缓存，可改为共享 service，但不得让 `/account-overview` 同步发起大量 K 线请求而无缓存。
- 账户级可用保证金/挂单冻结仍可能拦截商品；验收措辞必须区分“类别预算线”和“账户共享资金门”。
