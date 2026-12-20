---
name: dream-spec-three-diagrams
description: "SPEC 三图门禁 SKILL：任何 SPEC 定稿后、评审前，必须产出架构链路图（Mermaid）+ 数据消费图（Mermaid）+ 前端设计图（单文件 HTML），并围绕三图与 SPEC 做评审；命中强制清单即不可跳过，未命中须先询问用户。触发词独占：仅「三图 / three-diagrams」（以及开工SKILL Stage 3.5 调度调用），不响应 设计图/架构图/前端图 等泛词。默认名: 三图SKILL。"
version: 1.0.1
created: 2026-12-20
updated: 2026-12-20
license: Internal
status: active
category: orchestration
triggers: [三图, three-diagrams]
depends_on: [dream-arch-research-orchestrator, dream-science-peer-review]
provides: [spec-diagram-gate, arch-link-diagram, data-consumption-diagram, frontend-design-prototype]
---

## Autonomy Boundary

可自主执行：读 SPEC / 读代码抽取节点、出三图、自检、落盘。

需用户确认：
- 是否豁免（未命中强制清单时必须先问，**默认询问**，不得自行跳过）；
- 三图评审后是否进入 Plan。

禁止：
- 命中强制清单仍跳过三图；
- 图里写实现细节（文件:行、函数体），那只属于 Plan；
- 用图替代 SPEC（图与 SPEC 冲突时以 SPEC 为准，并记 P0）。

---

# SPEC 三图门禁 — 三图SKILL

> 硬约束（宪章层）：**SPEC → 三图 → 三图 + SPEC 评审 → Plan → 落地**。图不是可选附件，是评审输入。

## 一 · 强制清单（命中任一 → 必须出三图）

1. 新增 / 修改**产物键**（JSON schema、契约字段）；
2. 新增 / 修改 **API 路由**或响应白名单；
3. 新增 / 修改**前端 Tab、子页、模块编号**；
4. **跨域调用**（新 import 其他域的 scripts / 内部模块 / 新 IPC）；
5. 新增**外部数据源或采集链路**；
6. 修改**契约**（如 `theory_contract.v1.json`）或**计权逻辑**；
7. 新增**定时任务 / 服务 / 进程**。

未命中 → **先问用户**「本次改动未命中强制清单，是否跳过三图？（默认建议：≤2 文件且不动接口可跳过）」，得到明确同意才可跳过，并在提交信息里写 `diagrams: skipped (user-approved)`。

## 二 · 三张图（缺一不可，形式固定）

### A · 架构链路图（Mermaid `flowchart`）

必含：入口（cron / CLI / HTTP）→ 模块 → 调用方向 → 进程/域边界 → 写盘产物。
必标：**不动的东西**（用 `subgraph` 或虚线标"本次不改"），以及越界点（谁不该读谁）。
禁止：文件:行、函数实现、参数细节。

### B · 数据消费图（Mermaid `flowchart LR`）

必含：数据源 → 采集 → 存储表 → 产物键 → API → 前端消费点。
必标：每段的 **producer / consumer / owner**；字段契约（名称与单位）；是否有双源；前端是否重算（应零重算）。
必画：降级 / fail-open / `not_run` 分支。

### C · 前端设计图（单文件 HTML）

必含：Tab 清单（标总数，红线不得变）、子页、模块编号（M1/M2…）、空态与降级态、免责块、单位标注。
必须能在浏览器直接打开审核；数值标"示例 / 实测"，示例值不得伪装为产物。

## 三 · 出图步骤

1. 读 SPEC 全文，抽三类节点：**调用链节点**、**数据键节点**、**界面模块节点**；
2. 按 A/B/C 出图，落盘到 SPEC 同目录：
   - `docs/DESIGN-<域号>-<主题>-arch.md`（Mermaid）
   - `docs/DESIGN-<域号>-<主题>-data.md`（Mermaid）
   - `docs/DESIGN-<域号>-<主题>-frontend.html`（单文件）
3. **自检交叉表**（三行，逐项打勾后才交评审）：
   | 检查 | 判据 |
   |---|---|
   | 链路图 ↔ SPEC | SPEC 提到的每个模块/入口/产物都在图里，图里没有 SPEC 未授权的调用 |
   | 数据图 ↔ SPEC | 每个产物键都有 producer 与 consumer；无"前端重算"路径；降级分支存在 |
   | 前端图 ↔ SPEC | Tab 数、模块编号、免责块、空态与 SPEC 条款一一对应 |
4. 交评审：评审报告必须**逐图**给 P0/P1/P2，并单列"图 ↔ SPEC 不一致"清单；缺此项视为评审无效。

## 四 · 反模式（禁止）

- 小改动强行三图，拖慢交付（应走豁免询问）；
- 图里塞代码细节，导致图与代码双向脱钩；
- 先画前端图再定数据消费（顺序必须是 SPEC → 链路 → 数据 → 前端）；
- 图与 SPEC 冲突时改图不改 SPEC（应以 SPEC 为准并记 P0）；
- 三图画完不复用：后续实现与图不一致却不更新图（落地后必须回填图或标注偏差）。

## 五 · 与开工SKILL 的关系

`dream-arch-research-orchestrator` 的 Stage 3.5 调用本 SKILL；产出图作为 Stage 4 评审的**并列输入**（SPEC + 三图），Stage 5 Plan 必须引用三图的路径。
