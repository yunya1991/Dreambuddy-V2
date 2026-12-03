# SPEC — 29 密码学安全事件分类与摄取健康（v0.1）

> 日期：2026-12-03　状态：已落地（阶段二 P0 已实现；阶段三将 B2 排序 / B3 聚类从 P1 提升为本轮并实现；B1 新闻源扩展同步落地）
> 触发案例：2026-12-03 比特币大跌（Anthropic 格密码学论文 + 八家科技巨头联合声明 + BSI 风险提示）
> 关联：[SPEC-29二层门禁与新闻驱动-v0.1.md](./SPEC-29二层门禁与新闻驱动-v0.1.md)、[RESEARCH-事件类型与资产类别映射-v0.1.md](./RESEARCH-事件类型与资产类别映射-v0.1.md)

---

## 0. 案例复盘（为什么需要这份 SPEC）

| 时间线 | 事实 |
|---|---|
| 11-30 | Anthropic 发布 4 篇格密码学论文；内部模型提出理论上更快求解 ML-KEM/ML-DSA 部分难题的量子算法——**削弱 PQC 标准安全边际，不是攻破** |
| 12-03 | 美政府 + Amazon/Anthropic/Apple/Cloudflare/Google/Microsoft/OpenAI/Oracle 八家联合声明，呼吁加速抗量子迁移；德国 BSI 称无法排除现有密码技术风险 |
| 12-03 | BTC -8%~-11% 跌破 5.3 万美元，24h 爆仓 20.86 万人 / 17.61 亿美元；同期还有美联储下周加息预期 |

29 域当日实跑结论（代码事实）：

1. `hot_news.json` top50 无任何 crypto 条目（全量 1237 条中 `crypto_reg` 20 条被挤出热榜）。
2. top50 `corroboration` 50/50 全为 0.5（去重后 `source_count=1`），低于 `MIN_CORROBORATION=0.815` → news 轨 `targets={}`，静默 inactive。
3. 即使放开过滤，crypto 空头贡献全部来自 `monetary_policy.tightening` 宏观广播，密码学事件未进入分母。
4. 上游把该事件标为 `other.other` / `corporate.operations.product`，29 归一为 `unclassified` / `product_tech`，无法映射到 crypto。

结论：**加密与密码学强耦合，但现有分类体系没有这一类事件；且摄取层失效是静默的。**

---

## 1. 决策摘要

| # | 决策 | 结论 |
|---|---|---|
| D1 | 分类位置 | 作为 `crypto_specific` 下的**一等子类**（关键分类）：`cryptographic_risk` / `cryptographic_risk_systemic`，不新增顶层 canonical |
| D2 | 识别方式 | 标题强密码学术语优先于 39 原始 event_type，强制归 `crypto_specific` |
| D3 | 升级规则 | 单篇论文/单源 → 只收紧；「官方/多机构」且「多源或高重要性」→ 系统性利空 |
| D4 | 方向先验 | 叙事档：L1/L2 −1、L3/L4 −2；系统档：L1/L2 −2、L3/L4 −2、贵金属 +1 |
| D5 | 强度标定 | crypto 桶热力基准独立（`HEAT_REF_BY_BUCKET=1.2`），单一官方级事件可进 0.75 拦截档；平仓仍需 ≥0.85 |
| D6 | 摄取健康 | 全部条目被过滤时 **必须** `degraded=True` 并给原因，不允许静默 inactive |

**硬约束（阶段二）**：本次只改 29 域；39 热榜保留位与 cluster 级 corroboration 属上游任务（P0-1a），不得在 29 内伪造 `source_count`。

> **阶段三范围扩展（2026-12-03 当日确认提升）**：因 12-03 漏报的根因同时在上游（39 排序把密码学事件压出热榜、聚类恒单源）与采集层（crypto 新闻源未进 events.jsonl），用户确认将原 §10 P1 的 B2/B3 提升为本轮，并新增 B1 采集扩展。阶段三改动跨 18/39/29 三域，但 29 仍**不伪造** `source_count`——多源印证由 39 聚类真实合并产出。

---

## 2. 范围

- 本次实现（阶段二）：分类识别、矩阵行、升级规则、crypto 热力标定、摄取降级与健康指标、单测。
- 本次实现（阶段三，原 P1 提升）：
  - **B1 采集扩展（18 域）**：新增 `odaily_newsflash` + `cointelegraph_cn` + 英文 crypto RSS（coindesk/theblock/bitcoinmag/decrypt/cryptoslate）进入 `events.jsonl`；scheduler `_semantic_loop` 增加 env 门控的 crypto 采集轮。
  - **B2 排序修复（39 域）**：`importance()` 对 crypto topic / 密码学强术语加 boost（默认 +28 / +12，封顶 99）；top50 设 crypto 保留位（默认 5）。
  - **B3 聚类修复（39 域）**：crypto 条目跨 origin 同事件合并判据放宽（同主标的 + char-gram 扩展 Jaccard≥0.15 或 token-set Jaccard≥0.20），使 `source_count≥2` → `corroboration≥0.815`。
  - **E2E 链路回归**：真实 12-03 数据回放 + 注入 B1 多 origin 镜像，断言 29 产生 crypto short target strength≥0.75。
- 不在本次：15 域指标接线（P1）、阈值/半衰期回放标定（P1）、live 切换。

---

## 3. 分类与识别规则

### 3.1 强术语（命中即候选）

中文：`密码学`、`格密码`、`后量子`、`抗量子`、`pqc`、`ml-kem`、`ml-dsa`、`加密算法`、`密码技术`、`加密技术`
英文（B1 英文 RSS 源覆盖，Fix A）：`cryptographic`、`cryptography`、`post-quantum`、`postquantum`、`quantum-safe`、`quantum-resistant`、`encryption standard`

> 注意：名词 `cryptography` 不包含形容词 `cryptographic`，二者须分别列出——12-03 英文标题 "Post-Quantum Cryptography" 此前因缺名词项被判 `unclassified`，B1 英文源采集进来后 29 完全看不见。

### 3.2 组合术语（防误伤）

- 中文：`量子` 单独不触发（避免「量子计算概念股大涨」误判）；仅当同时出现 `密码` / `加密` / `安全` 之一才视为候选。
- 英文（Fix A，与中文对称）：`quantum` 单独不触发；仅当同时出现 `crypt` / `encrypt` / `security` / `safe` / `ecc` / `rsa` / `pqc` 之一才视为候选。

### 3.3 排除项

- 纯 `加密监管` / `加密ETF` / `加密市场行情` 不含强术语 → 仍走原有 `crypto_specific` 子类。
- `加密` 单词单独不触发（覆盖「加密货币」等常规新闻）。

### 3.4 canonical 优先级

`canonical_event_type` 内，标题命中 3.1/3.2 → 直接返回 `crypto_specific`，优先于 39 原始 `other.other` / `corporate.operations.product`。

---

## 4. 升级规则（三要素）

`infer_sub_type` 先按标题给出基线：

- 含升级标记 → `cryptographic_risk_systemic`
- 否则 → `cryptographic_risk`

升级标记：中文 `联合声明`、`政府`、`白宫`、`官方`、`监管机构`、`多国`、`八家`、`科技巨头`、`紧急声明`、`bsi`、`nist`、`国安`、`财政部`、`欧盟委员会`；英文（Fix A，仅在已判定为密码学风险的标题内触发，不会误伤普通新闻）`nsa`、`joint statement`、`federal`、`security agency`、`urged`、`white house`、`treasury`、`eu commission`、`central bank`、`tech giants`、`technology giants`、`consortium`。

`news_event_source` 再做二次升级（任一）：

1. 标题含升级标记 **且** `importance ≥ 85`；
2. 标题含升级标记 **且** `corroboration ≥ 0.815`；
3. `tags.actor` 属官方集合 **且**（多源或重要性 ≥85）。

未满足 → 降级为「只收紧」：写入 `tighten_event_ids`，不进方向分母、不平仓。

**单源豁免**：上游 39 去重后 `source_count` 普遍=1，若严格按 `corroboration≥0.815`，密码学事件会被静默丢弃。因此凡标题命中密码学术语且 `importance≥60`，豁免 corroboration 门槛进入分类；叙事档只进 tighten 审计，系统档仍需上表升级条件。

> 口径说明：当前「只收紧」= 记录 `tighten_event_ids` + 不产方向 + 不允许平仓；22 开仓门若要据此阻断新开仓，需在 P1 读取该字段（本次不改 22）。

---

## 5. 矩阵行（12 桶全覆盖）

| sub_type | crypto_l1l2 | crypto_l3l4 | precious_metal | 其他桶 |
|---|---|---|---|---|
| `cryptographic_risk` | −1 | −2 | 0 | 0 |
| `cryptographic_risk_systemic` | −2 | −2 | +1 | 0 |

说明：

- `us_stock` 不设方向：矩阵是桶级，不能把 COIN/MSTR 的个股冲击外溢到全部美股。
- `precious_metal=+1` 为系统档避险先验，待回放标定。
- 危机 regime 下沿用现有 `regime_matrix` 覆盖逻辑，不新增规则。

---

## 6. 强度与阈值

- `HEAT_REF_BY_BUCKET = {"crypto_l1l2": 1.2, "crypto_l3l4": 1.2}`；其余桶沿用 `heat_ref=3.0`。
- 单条 importance=95、corroboration=1.0 的系统档事件：heat≈0.79 → 可进 0.75 拦截档；单事件无法到 0.85 平仓档。
- `crypto_specific` 半衰期补为 12h（研究初值）。
- 快慢轨：`strength < close_on(0.85)` 只拦反向开仓；平仓仍由 `close_intent` 的 `DEFAULT_CLOSE_ON` 控制，不新增旁路。

---

## 7. 摄取健康与降级

1. `_corroboration` 回退顺序：`parts.corroboration` → `source_count` → `dup_count`（≥2→1.0，=1→0.815）→ 0.5。
2. `min_corroboration` 支持环境变量 `EVENT_NEWS_MIN_CORROBORATION` 覆盖（默认不变 0.815）。
3. `items` 非空但全部被过滤 → `NewsTrack.degraded=True`，`degraded_reason="news_all_filtered:<原因>"`。
4. 新增 `news_ingest_health(payload, now=None)`：返回 top 数、importance 均值、corroboration 分布、过滤比例、crypto 条目数与 top50 覆盖率。
5. 15 域 `news_metrics` 增加 `news_top_crypto_count` / `news_corroboration_mean` / `news_filtered_ratio` 三项（P1 接线告警阈值）。

---

## 8. 工程落点

| 文件 | 改动 |
|---|---|
| `event_driven/event_asset_matrix.py` | 术语表、`canonical_event_type` 优先级、`infer_sub_type`、矩阵两行 |
| `event_driven/news_event_source.py` | 升级规则、crypto 热力、corroboration 回退、全过滤降级、`news_ingest_health` |
| `event_driven/event_gate_runner.py` | `components.news` 增加 `degraded/degraded_reason/ingest_stats` |
| `event_driven/direction_strength.py` | `crypto_specific: 12h` |
| `15-监控告警系统/exporter/business_metrics_exporter.py` | 三项新闻摄取指标 |
| `tests/test_cryptography_risk.py` | 新增 RED→GREEN 用例 |

---

## 9. 验收标准

1. `canonical_event_type("other.other", title="德国BSI：无法排除密码技术风险") == "crypto_specific"`。
2. 单篇论文标题 → `cryptographic_risk` 且被降级为只收紧（`tighten_event_ids` 含 event_id，targets 无 crypto 方向）。
3. 八巨头联合声明（importance 90、corroboration 0.5）→ `cryptographic_risk_systemic`，crypto 桶 short。
4. `sign("crypto_specific","cryptographic_risk_systemic","crypto_l1l2") == -2`。
5. top50 全过滤 → `degraded=True` 且原因以 `news_all_filtered` 开头。
6. 29 全量测试通过，基线行为（空 items → `degraded=False`）不变。
7. **B2**：密码学术语事件 `importance()` 出现 `crypto_boost>0` 且进入 top50（`EVENT_NEWS_CRYPTO_RESERVED` 保留位生效）。
8. **B3**：同 crypto 主标的、跨 origin 措辞相近的事件合并为一簇，`source_count≥2` → `corroboration≥0.815`；distinct 事件不合并。
9. **B1**：`collect_events --source crypto` 可出数，新源写入 `events.jsonl`（`source`/`origin` 区分正确），单源异常 fail-open 不崩。
10. **E2E**：真实 12-03 语义数据 + B1 多 origin 镜像 → `build_hot_news` → `NewsEventSource().aggregate()` 产生 `crypto_l1l2`/`crypto_l3l4` short 且 `strength≥0.75`、`degraded=False`（回归用例 `tests/test_e2e_crypto_chain_1203.py`）。
11. **Fix A**：英文标题 "NSA Urges Immediate Switch to Post-Quantum Cryptography" → `canonical_event_type` 归 `crypto_specific`、`infer_sub_type` 归 `cryptographic_risk_systemic`；英文 "Quantum computing stock IonQ surges" 无密码语境时不得误归（`tests/test_cryptography_risk.py`）。
12. **Fix B**：systemic 密码学事件在 `scope=multi/single` 且符号锚定个股（非 MACRO、非 crypto 桶）时，`aggregate` 仍须产 `crypto_l1l2`/`crypto_l3l4` short（`tests/test_cryptography_risk.py::test_systemic_crypto_with_multi_scope_produces_short`）。

---

## 10. 后续（P1）

1. ~~39 热榜对 `crypto_reg/tech_ai` 安全类事件设保留位；cluster 级多源合并回填 corroboration。~~ → **已实现（阶段三 B2/B3）**。
2. ~~B1 多 origin 真实数据云端验证：commit 后经 GitHub 同步到 `43.160.201.117`，重启 scheduler，确认 `odaily_newsflash` / `cointelegraph_cn` / crypto RSS 真实流入 `events.jsonl` → `semantic_events.jsonl` → `hot_news.json`，B3 在真实多 origin 上产生 `source_count≥2`。~~ → **已完成**；验证中发现 29 侧两个新瓶颈（Fix A / Fix B，见 §11），已修复并在真实数据上复测产出 crypto short 1.0。
3. 12-03 案例做事件研究 CAR，标定 `cryptographic_risk` 半衰期与阈值。
4. 15 域告警阈值接线；shadow→live 前置：news 非空率 > 0。

---

## 11. 阶段三云端全链路验证：29 侧两个瓶颈与修复（Fix A / Fix B）

> 2026-12-03 当日，B1/B2/B3 上线后，用云端**真实** `semantic_events.jsonl`（含 21:12 新一轮 gen 产出的 coindesk/decrypt/theblock/bitcoinmag 行）跑 `build_hot_news → NewsEventSource().aggregate()`，发现 29 在真实数据上 `targets` 为空（`degraded=False`，12 条进 tighten-only）。定位到两个此前被合成测试掩盖的瓶颈。

### 11.1 瓶颈 A：英文密码学事件不可见（`is_cryptography_risk` 缺英文）

- **现象**：B1 英文源的 "NSA Urges Immediate Switch to Post-Quantum Cryptography"（正是 12-03 漏报类型）被判 `canonical_event_type = unclassified`，完全不进 crypto 方向分母。
- **根因**：`_CRYPTOGRAPHY_TERMS` 英文只有 `"cryptographic"`（形容词），匹配不到 `"cryptography"`（名词）；`"量子"` 是中文，英文 `"quantum"` 无对称语境分支；升级词也缺 `nsa` / `joint statement` 等英文官方词。
- **修复**（`event_asset_matrix.py`）：扩展英文强术语（`cryptography`/`post-quantum`/`quantum-safe` 等）、英文官方升级词，并补 `quantum + 英文密码语境` 分支。升级词仅在已判定为密码学风险的标题内触发，不会误伤普通新闻。
- **真实数据效果**：修复后该英文标题归 `crypto_specific + cryptographic_risk_systemic`；top50 中 crypto 条目 48/50。

### 11.2 瓶颈 B：systemic 事件非 broadcast 时 crypto 桶方向丢失

- **现象**：2 条成功升级为 `cryptographic_risk_systemic` 的中文事件（「马斯克…联合声明」「Anthropic/OpenAI 巨头联合声明」）`scope=multi`，符号锚定 AAPL/MSFT 等个股 → 走 single-symbol 路径，`regime_sign` 对 `us_stock` 桶返回 0 → 矩阵里 `crypto_l1l2/l3l4 = -2` 的方向**根本没被应用**。
- **根因**：矩阵整行方向只在 `is_broadcast` 路径经 `regime_class_directions` 生效；而 `is_broadcast` 只认 `scope∈{macro,broadcast}` 或空 scope 含 `MACRO` 符号。现有测试默认 `scope="macro"`，掩盖了此分支——E2E 靠合成行 `symbol="MACRO"` 侥幸通过，真实数据不成立。
- **修复**（`news_event_source.py`）：`crypto_specific + cryptographic_risk_systemic` 是全市场级冲击，**强制走 broadcast 路径**应用矩阵整行，不受 scope / 符号锚定影响。
- **真实数据效果**（修复后，12-03 真实 semantic_events）：`crypto_l1l2 short 1.0`、`crypto_l3l4 short 1.0`、`precious_metal long 0.5`，`degraded=False`。

### 11.3 验证与回归

- 29 全量测试绿；新增永久回归：英文 NSA 标题分类 systemic（Fix A）、systemic + multi-scope 产 short（Fix B）。
- 部署：经 `本地 → GitHub → 云端` 三段式同步（commit `a57198959`），云端 ff-only pull 后 HEAD 对齐；重启 `dreambuddy-entry23` / `dreambuddy-l1-loop` 加载新代码。
- `cointelegraph_cn` 长期 0 条：HTTP 410 + Scrapling adaptive parse 缺 playwright 浏览器，fail-open 不崩，可接受降级；英文 RSS 四源已充分覆盖该语义。
