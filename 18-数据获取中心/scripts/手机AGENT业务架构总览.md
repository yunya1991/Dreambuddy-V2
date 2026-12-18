# 手机 AGENT 业务 · 架构总览（唯一依据）

> 版本：v1.1
> 日期：2026-11-21
> 状态：**现行唯一架构依据（Canonical）**
> 适用范围：顺风车抢单、手机预约购买支付、跨 App 工具协作、千问知识能力
> 唯一主仓：`顺风车业务/`（旧目录 `手机AGENT业务/` 为只读备份，一致性确认后删除）
> 维护规则：架构变更必须先改本文档，再改代码；其他文档只能引用，不得另立架构口径。
> 本次升版：P0/P1/P2 已落地（组件版本 v0.14.0，schema_version=7），第 5/7/9/10 节按实现现状修订。

---

## 0. 阅读规则（给人和 AI）

1. 判断「系统怎么分层、模块归谁、链路怎么走、边界在哪」——**只读本文档**。
2. 需要能力台账或组件细节——读：
   - 能力清单（全量现状）：[能力清单.md](./能力清单.md)
   - 预约助手：[ENGINEERING_INDEX.md](../mobile-reservation-assist/docs/ENGINEERING_INDEX.md)
   - 预约助手操作手册：[SKILL.md](../mobile-reservation-assist/skill/SKILL.md)
   - 适配器规范：[adapters.md](../mobile-reservation-assist/skill/references/adapters.md)
   - 合规红线：[compliance.md](../mobile-reservation-assist/skill/references/compliance.md)
   - 故障处置：[agent-flow-runbook.md](../mobile-reservation-assist/skill/references/agent-flow-runbook.md)
3. `docs/archive/` 下的文档**一律视为历史资料**，不得作为实现依据。
4. `docs/手机Agent服务借鉴调研.md` 是**外部参考**，不是本系统架构。
5. 文档索引见 [INDEX.md](./INDEX.md)。

---

## 1. 业务定位

手机 AGENT 业务 = **确定性执行内核 + LLM 决策/验收 + 手机工具协作 + 知识咨询**。

两条能力线并列：

| 能力线 | 目标 | 约束 |
|---|---|---|
| 顺风车抢单 | 多平台订单采集、匹配、接单 | 秒级延迟、高频刷新、反检测 |
| 手机预约购买支付 | 演出/交通/医疗/政务预约，推进到支付前 | 状态敏感、幂等、对账、人工支付终态 |

典型业务圈：大兴机场 - 燕郊 - 大厂 - 北京市区 - 首都机场。

---

## 2. 架构原则

1. **确定性优先**：高频、可枚举的流程必须走确定性脚本/宏，LLM 不进入主链路。
2. **LLM 只做决策**：探索、规划、调度、诊断、验收；不直接点屏幕、不直接持有支付能力。
3. **工具协议化**：手机能力以「工具」暴露，统一入参/出参/副作用/风险等级；跨 App 由编排层调度。
4. **状态显式化**：作业状态机必须能区分「失败」「等人工」「结果未知」。
5. **人工终态**：支付、锁座、提交订单等不可逆动作默认交还人工。
6. **单一架构口径**：本文档是唯一依据，旧设计与调研文档只作参考。

---

## 3. 总体架构

```
┌──────────────────────────────────────────────────────────────┐
│ 入口层                                                        │
│  Hermes Agent（微信/多平台） · FastAPI · mra CLI · 飞书通知     │
└───────────────────────────┬──────────────────────────────────┘
                            │ 意图 / 任务
┌───────────────────────────▼──────────────────────────────────┐
│ 决策层（LLM，不执行）                                          │
│  意图理解 · 任务规划 · 工具选择 · 异常诊断 · 结果验收            │
│  模型路由：fast / standard / strong（brain.py）                 │
│  知识咨询：knowledge.ask（只读，引用 + 置信度 + 缓存）             │
│  定位复核：locator.v1 本地小模型（只在给定下标内选择）             │
└───────────────────────────┬──────────────────────────────────┘
                            │ 计划 / 工具调用（白名单）
┌───────────────────────────▼──────────────────────────────────┐
│ 编排层（已落地）                                                │
│  顺风车业务编排：LangGraph（航班/订单/拼单/路线）                │
│  预约作业编排：ingest → jobs → executor → gateway              │
│  工具分层：L3 语义工具注册表（registry.py）→ L4 业务适配器       │
└───────────────────────────┬──────────────────────────────────┘
                            │ 指令 / 回执（mra.receipt.v1）
┌───────────────────────────▼──────────────────────────────────┐
│ 执行层（确定性内核）                                            │
│  手机端 Auto.js：顺风车 autojs/main.js + modules；              │
│                  reservation_agent.js（含定位/OCR 兜底）        │
│  平台适配器（L4）：damai/railway/bilibili/maoyan/medical/gov/   │
│                    qianwen/douyin/jianying/xiaohongshu/news/    │
│                    notes（12 个；顺风车仍走 autojs 独立链路）     │
│  能力：启动 App · 点击/输入/滑动 · 解析页面 · 截图 · 心跳          │
└───────────────────────────┬──────────────────────────────────┘
                            │ 数据 / 事件
┌───────────────────────────▼──────────────────────────────────┐
│ 数据与治理层                                                    │
│  SQLite schema 7（jobs/results/events/meta/devices/snapshots/   │
│  adapter_baselines/regression_cases/regression_runs）           │
│  业务 SQLite · 飞书多维表格 · 门禁 · 审计 · 脱敏 · 巡检          │
└──────────────────────────────────────────────────────────────┘
```

---

## 4. 四角色职责边界

| 角色 | 负责 | 不负责 | 当前实现 |
|---|---|---|---|
| 决策者（LLM） | 意图理解、任务拆解、工具选择、异常诊断、结果验收、生成适配器草案 | 点击屏幕、持有账号密码、发起支付 | `brain.py`（Qwen 路由 + 白名单计划 + 验收官） |
| 手脚（确定性内核） | 启动 App、导航、解析、点击、输入、刷新、回执 | 业务判断、跨 App 决策 | `autojs/*`、`agent/reservation_agent.js`、`phone_adapters/*` |
| 编排者 | 任务队列、状态机、超时/心跳、重试边界、跨 App 上下文传递 | 直接操作系统 UI | `executor.py`、`gateway.py`、`store.py`、LangGraph |
| 知识者（千问） | 平台规则、退改/实名/限购/放号时间咨询、页面语义解释 | 执行动作、提交订单、支付 | `knowledge.ask`（引用 + 置信度 + 缓存）+ `phone_adapters/qianwen.py`（只读咨询） |

**硬边界**：知识输出不得包含可执行动作；决策输出不得绕过工具白名单；执行层不得自行扩大动作集合。

---

## 5. 模块清单

### 5.1 入口层

| 模块 | 路径 | 职责 | 状态 |
|---|---|---|---|
| Hermes 适配 | `hermes_adapter/` | 技能注册、消息转换、统一 API | 现行 |
| Hermes 桥接 | `hermes_bridge/` | Hermes 与业务服务桥接 | 现行 |
| Hermes 运行时 | `hermes_runtime/` | 运行时依赖与执行环境 | 现行 |
| Web API | `src/api/` | FastAPI 路由（Agent/微信/桥接） | 现行 |
| 业务 Agent | `src/agents/` | LangGraph 图与节点（意图/航班/订单/拼单/帮助） | 现行 |
| 业务服务 | `src/services/` | 航班、订单、Tavily、Aviationstack、微信 | 现行 |
| 预约 CLI | `mobile-reservation-assist/skill/scripts/mra.py` | ingest/jobs/gateway/report/chat/ask/dispatch/patrol | 现行 |
| 飞书文档 | `docs/feishu/` | 飞书接入配置、API、工作流 | 现行 |

### 5.2 执行层

| 模块 | 路径 | 职责 | 状态 |
|---|---|---|---|
| 顺风车主脚本 | `autojs/main.js` | 多平台轮询、采集、上传、悬浮窗、心跳 | 现行 |
| 滴滴模块 | `autojs/modules/didi.js` | 订单大厅识别与解析 | 现行 |
| 嘀嗒模块 | `autojs/modules/dida.js` | 车主 tab、订单解析 | 现行 |
| 哈啰模块 | `autojs/modules/hello.js` | 车主 tab、认证地址处理 | 现行 |
| 人类行为 | `autojs/modules/human_behavior.js` | 随机延迟、贝塞尔滑动、休息 | 现行 |
| OCR 辅助 | `autojs/modules/ocr_helper.js` | 文本兜底识别 | 现行 |
| 悬浮窗 | `autojs/modules/floaty_window.js` | 状态展示与控制 | 现行 |
| 预约 Agent | `agent/reservation_agent.js` | 拉指令、执行、回执、截图 | 现行 |
| 平台适配器 | `skill/scripts/phone_adapters/` | 12 个平台动作定义（damai/railway/bilibili/maoyan/medical/gov/qianwen/douyin/jianying/xiaohongshu/news/notes） | 现行（B 站最完整；无顺风车适配器） |

设备端部署路径：`/sdcard/脚本/顺风车助手/autojs/`（保留旧名以兼容已部署脚本）。

### 5.3 编排与数据

| 模块 | 路径 | 职责 |
|---|---|---|
| ingest | `skill/scripts/ingest.py` | 上游命中归一、去重入队 |
| store | `skill/scripts/store.py` | SQLite schema 7：jobs/results/events/meta/devices/snapshots/adapter_baselines/regression_cases/regression_runs |
| gateway | `skill/scripts/gateway.py` | 本地 HTTP：`/health`、`/commands`、`/results`、`/explore`、`/snapshots`、`/locate`、`/vision/locate` |
| locator | `skill/scripts/locator.py` | 选择器失效时按意图定位节点（规则打分 + 本地小模型复核） |
| vision | `skill/scripts/vision.py` | 无障碍树缺失时用 OCR 文本块定位（置信度过滤） |
| explore | `skill/scripts/explore.py` | 录制 → 适配器草案 → 基线 → 回放兼容门禁 |
| regression | `skill/scripts/regression.py` | 回归用例与批量执行（`regression.v1`） |
| knowledge | `skill/scripts/knowledge.py` | 千问知识问答标准化（引用 + 置信度 + 缓存） |
| executor | `skill/scripts/executor.py` | 作业→指令、门禁、回执状态映射 |
| security | `skill/scripts/security.py` | 脱敏、Token、容器判定、执行开关 |
| notify | `skill/scripts/notify.py` | 本地/飞书通知 |
| patrol | `mra.py patrol` | 巡检、超时验收、复位重派 |

---

## 6. 核心链路

### 6.1 顺风车抢单

```
Auto.js 定时刷新
  → 识别订单大厅（isOnOrderListPage：≥2 from_tv、≥2 to_tv、≥2 价格控件）
  → 列表页解析（from/to/price/time/distance/人数）
  → 本地过滤（价格、路线、时间）
  → 上传服务端 / 本地决策
  → 接单（人类行为模拟）
  → 心跳与日志
```

关键约束：列表页解析，不进详情页；价格用「¥ + 数字」类规则；单实例锁；主线程 `while(true)` 保活。

### 6.2 预约购买支付

```
上游命中（reservation-assist：report --json / watch list --json）
  → ingest（task_id + fingerprint 去重）
  → SQLite jobs（pending）
  → gateway GET /commands（原子置 dispatched，下发 trace_id，刷新设备心跳）
  → 手机 Agent 执行：打开官方 App → 定位目标（选择器 → 规则 → 小模型 → OCR）→ 进入下单页并预填
  → POST /results（ok / needs_human / takeover / order_unknown / captcha / risk / rejected）
  → executor.apply_result（done / pending_human / takeover / order_unknown / cooldown / failed）
  → order_unknown 进入对账（mra reconcile）→ 通知 + report（reservation.v1）
```

终态：**停在支付前，人工确认与支付**；有订单证据（`order_id`）绝不自动重派。

### 6.3 跨 App 工具协作（目标态）

```
Host（LLM）
  ├─ 计划：查演出 → 比价 → 购票 → 记日历
  ├─ AppAgent：大麦（只读查询）
  ├─ AppAgent：B 站会员购（执行到支付前）
  ├─ Knowledge：千问（规则咨询，只读）
  └─ AppAgent：日历（写入提醒）
共享上下文：日期、预算、观演人、订单号、证据
```

纪律：子 Agent 之间只传结构化上下文，不传截图；每个工具声明 `side_effect`（read/write/pay）与风险等级；跨 App 结果必须带证据。

---

## 7. 状态机与契约

### 7.1 作业状态（已实现，schema 7）

`pending → dispatched → done | failed | unknown | cooldown | pending_human | takeover | order_unknown`

| 类别 | 状态 |
|---|---|
| 可执行 | `pending` |
| 进行中 | `dispatched` |
| 终态 | `done` / `failed` / `unknown` / `cooldown` |
| 人工 | `pending_human`（到支付前 / 需登录实名） / `takeover`（验证码 / 风控 / 账号） |
| 对账 | `order_unknown`（下单响应不确定） |

回执映射（`executor.RESULT_STATE_MAP`）：

| 手机回执 | 作业状态 |
|---|---|
| ok / success / done | done |
| needs_human / pending_human | pending_human |
| takeover / needs_login / login | takeover |
| order_unknown | order_unknown |
| captcha / risk / blocked | cooldown |
| rejected / error / failed | failed；若 `detail.stage` 属下单阶段 → order_unknown |

阻塞态（终态 + 人工 + 对账）不可迁回 `pending`。

### 7.2 目标状态机（增量）

7.1 已覆盖 `PENDING_HUMAN / TAKEOVER / ORDER_UNKNOWN`；尚未实现的只有订单超时释放 `EXPIRED`。

```
DISCOVER → PREPARE → WAIT_OPEN → GRAB → ORDER_CREATED → AWAIT_PAY → PAID
                │         │          │            │              │
                └ 缺登录/实名 ─────────┴ 售罄/风控 ─┴ 超时释放 ────┴ EXPIRED
                                                      └ 响应不确定 → ORDER_UNKNOWN → 对账
```

| 状态 | 含义 | 责任方 | 现状 |
|---|---|---|---|
| `PENDING_HUMAN` | 等待人工确认（支付/提交/锁座） | 人工 | 已实现 |
| `TAKEOVER` | 登录/验证码/风控，人工接管 | 人工 | 已实现 |
| `ORDER_UNKNOWN` | 下单响应不确定，等待对账 | 对账任务 | 已实现 |
| `EXPIRED` | 订单超时释放 | 系统 | 未实现 |

### 7.3 指令与回执契约

指令（`Command`）：

```json
{
  "job_id": 1,
  "adapter": "bilibili",
  "app": "tv.danmaku.bili",
  "target": {"target_id": "周杰伦", "session": "2026-12-01", "price_tier": "内场"},
  "max_price": 1200,
  "steps": [
    {"action": "open_app", "app": "tv.danmaku.bili"},
    {"action": "search", "value": "周杰伦"},
    {"action": "goto_order_page"},
    {"action": "stop", "reason": "await_human_confirm"}
  ],
  "stop_before": "payment",
  "trace_id": "1-1a2b3c4d-1763712000000",
  "receipt": {"schema": "mra.receipt.v1", "required": ["trace_id", "stage", "screenshot", "page_text", "order_id"]}
}
```

`steps[].action` 必须来自 L3 注册表（`phone_tools/registry.py`）：`open_app / dismiss_consent / goto / search / select_session / select_tier / fill_identity / goto_order_page / stop`；`pay / submit_order / lock_seat` 永不入列。

回执（`mra.receipt.v1`）：

```json
{
  "job_id": 1,
  "device_id": "xiaomi-mra-01",
  "state": "needs_human",
  "trace_id": "1-1a2b3c4d-1763712000000",
  "detail": {
    "stage": "order_confirm",
    "screenshot": "agent_debug/1.png",
    "page_text": "确认订单 | 实付 380 元",
    "order_id": ""
  }
}
```

必备字段：`trace_id / stage / screenshot / page_text / order_id`（服务端 `normalize_receipt()` 补齐，`page_text` 截断 2000 字）。
约束：`(task_id, fingerprint)` 唯一；回执幂等键 `(trace_id, 归一状态)`；阻塞态拒绝重复入队。

---

## 8. 安全与合规

| 门禁 | 条件 | 失败行为 |
|---|---|---|
| 执行开关 | `MRA_ALLOW_EXECUTE != "0"` 且非容器 | 不下发 |
| 全局暂停 | 未 `pause` | 不下发 |
| 一次性 | 无终态记录 | 拒绝重复 |
| 无支付 | 动作/关键词含支付、锁座、占座、代抢、破解、验证码 | 构建即拒绝 |
| 风控冷却 | captcha / risk / blocked | `cooldown`，不自动重试 |
| 人工终态 | 到达支付页 | 暂停并通知 |
| 订单证据 | 已有 `order_id` 或下单阶段响应不确定 | 不重派；置 `order_unknown` 待对账 |
| 设备掉线 | 心跳超过 90s | 回收重派；`attempts ≥ 2` 置 `failed` |

红线：不代抢、不转售、不破解验证码、不锁座占座、不托管支付；敏感信息不发群聊/云端，密钥仅本地。

---

## 9. 能力矩阵

| 能力 | 现状 | 目标 |
|---|---|---|
| 多平台订单采集 | 滴滴/嘀嗒/哈啰（`autojs/`） | 保持 |
| 反检测 | 随机延迟、贝塞尔滑动、休息 | 保持，补行为指标监控 |
| 预约命中接入 | 上游 CLI 只读消费 | 稳定 |
| 手机指令下发 | HTTP + Token + 轮询 | MCP 工具化 |
| 平台适配 | 12 个 L4 适配器；顺风车仍走 `autojs/` 独立链路 | 顺风车接入 L4 编排 |
| 工具分层 | L3 注册表 + L4 编排已落地 | 保持 |
| LLM 自然语言入口 | chat/ask/dispatch + 三档路由 + 白名单 | 补跨 App 规划 |
| 巡检与验收 | patrol + 心跳/超时/重派 + 回执验收 | 保持 |
| 支付 | 默认关闭，停在支付前 | 保持人工终态 + 订单对账 |
| 千问知识 | `knowledge.ask`（引用 + 置信度 + 缓存） | 已落地 |
| 跨 App 协作 | 未实现 | Host + AppAgent + 共享上下文 |
| 页面快照/回放 | `explore` 草案 + 基线 + 兼容门禁 | 已落地 |
| 定位兜底 | `locator.v1`（规则 + 本地小模型） | 真机验证 |
| 视觉兜底 | `vision.v1`（OCR 置信度过滤） | 真机验证 |
| 多设备并发 | `devices` 心跳 + 亲和 + 掉线回收 | 真机验证 |
| 回归任务集 | `regression.v1` | 保持 |

---

## 10. 演进路线

### P0（稳定性与安全）— 已完成

1. ✅ 工具分层：`phone_adapters` 拆为 L3 语义工具 + L4 业务编排
2. ✅ 状态机补 `PENDING_HUMAN / TAKEOVER / ORDER_UNKNOWN`
3. ✅ 订单对账 + 幂等，禁止「响应不确定就重试」
4. ✅ 回执结构化：`trace_id / stage / screenshot / page_text / order_id`

### P1（效率与体验）— 已完成

5. ✅ 探索录制：`mra explore` → 适配器草案
6. ✅ 千问问答标准化：`knowledge.ask` + 引用 + 置信度
7. ✅ 回放兼容门禁：页面签名不匹配才降级

### P2（规模化）— 已完成（单测级）

8. ✅ 本地小模型元素定位兜底（`locator.v1`）
9. ✅ 视觉兜底（`vision.v1`）
10. ✅ 多设备并发 + 回归任务集（`devices` / `regression.v1`）

### P3（真机与业务闭环）— 未开始

11. 真机烟雾验证：本地小模型、AutoJs6 OCR、多设备心跳
12. 顺风车抢单接入 L4：把 `autojs/` 采集与接单动作登记为 L3 工具 + L4 适配器
13. `EXPIRED` 状态与订单超时释放

---

## 11. 文档治理

| 规则 | 内容 |
|---|---|
| 唯一依据 | 本文档；架构变更先改这里 |
| 索引 | [INDEX.md](./INDEX.md)；新增/移动文档必须更新索引 |
| 归档 | 旧设计统一移入 `docs/archive/`，并在归档 README 标注「已弃用」 |
| 新文档要求 | 必须标注：状态、日期、范围、与本文档的关系 |
| AI 阅读顺序 | 本文档 → 组件 ENGINEERING_INDEX → SKILL.md → 归档（仅追溯历史） |
| 根规范文档 | `docs/OpenAPI契约.md`、`数据字典.md`、`服务算法说明.md`、`配置字典.md`、`设备配置schema.md`、`mra_agent.schema.json` |
| 禁止 | 新建与本文档冲突的架构描述；在多个文档重复维护同一份架构图 |

---

## 12. 术语

| 术语 | 含义 |
|---|---|
| 确定性内核 | 不依赖 LLM、可重复执行的手机操作与解析逻辑 |
| 工具 | 带 schema、副作用、风险等级的可调用能力 |
| 适配器 | 单个平台的业务编排（L4） |
| 宏 / Shortcut | 固化的动作序列，带前置/后置条件 |
| 知识工具 | 只读咨询能力（千问），不产生副作用 |
| 人工终态 | 必须由人确认的不可逆节点（支付/提交） |

---

## 13. 仓库与文档集

| 项 | 内容 |
|---|---|
| 唯一主仓 | `/Users/zhangjiangtao/Documents/顺风车业务` |
| 旧目录 | `/Users/zhangjiangtao/Documents/手机AGENT业务`（只读备份，待新旧一致性确认后删除） |
| 根文档集 | 本总览、`INDEX.md`、`能力清单.md`、`手机Agent服务借鉴调研.md`、`archive/`、`feishu/`、`OpenAPI契约.md`、`数据字典.md`、`服务算法说明.md`、`配置字典.md`、`设备配置schema.md`、`mra_agent.schema.json` |
| 组件文档集 | `mobile-reservation-assist/component.yaml`、`skill/SKILL.md`、`docs/{ENGINEERING_INDEX,TECHNICAL_DESIGN,API_SPEC,CHANGELOG}.md`、`skill/references/*` |
| 代码分区 | 顺风车：`autojs/`、`src/`、`hermes_*`、`web/`、`scripts/`；预约助手：`mobile-reservation-assist/` |
| 不入库 | `venv/`、`hermes_runtime/`、`.env`、`carpool_phone_package.zip`（运行时/密钥/构建产物） |
