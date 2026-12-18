# SPEC-20261126 — 包化骨架与逐域收编重构（Strangler Refactor）

**版本**: v1.0
**日期**: 2026-11-26
**作者**: Trae + User（方案 C 决策）
**状态**: **Draft（待用户评审）**
**关联**:
- [工程级架构评价报告 v1.0](./ASSESSMENT-20261126-ENGINEERING-MATURITY.md)（证据 E1-E15）
- [SYSTEM_ARCHITECTURE_OVERVIEW.md](./SYSTEM_ARCHITECTURE_OVERVIEW.md) v4.2（架构口径 SSoT，本 SPEC 不改其分层语义）
- [DEBT_INDEX.md](../DEBT_INDEX.md)（D029/D051/D068/D077/D079/D108 等关联债）
**决策**: 采用方案 C（骨架重构 + 逐域收编），以方案 A 的 W1-W4 为第 0 阶段；不采用全面重写（方案 B）。

---

## Executive Summary

本 SPEC 定义 DreamBuddy-V2 的**结构性重构**方案：在同一仓库内建立新包骨架 `packages/dreambuddy/`，将现有 62 个编号目录整体降级为 `legacy.*` 命名空间，用**边界门禁**阻止新代码继续制造隐性耦合，再按域、按灰度把实现逐个迁入新架构。

核心判断（来自评估报告）：

- 乱的根因不是目录命名，而是**缺少包边界与阻断式门禁**（2,492 处 `sys.path.insert`、8 处 `continue-on-error`、34 条 C10 违规）。
- 因此**重写领域逻辑**（方案 B）不可行：48 万行行为关键代码没有行为 oracle，重写等于用生产环境做回归。
- **重写骨架 + 保留领域实现**（方案 C）可行：新增 2 周骨架成本，换新增债务趋 0。

四个阶段、四个里程碑（M0-M3），全部验收**机器可判定**。12 周末达成：根目录可收集、核心 5 模块 CI 阻断、C10 生产口径归零、首 2 个域完成 shadow 切换、巨文件单副本且 ≤50,000 行。

---

## 1. 背景与问题

### 1.1 现状证据（引用评估报告，不重复采集）

| 编号 | 事实 | 量化 |
|---|---|---|
| E2 | 巨文件多副本 | 232,826 行 + 232,637 行 + 986 行 |
| E3 | 边界靠文件系统 | 2,492 处 `sys.path.insert` / 1,999 文件（38%） |
| E4 | 根目录不可收集 | 6 个 import error 中断 collect |
| E5 | 测试无否决权 | 8 处 `continue-on-error`，quality-gate 不检查测试 |
| E6 | 阻断门禁红灯 | C10 实跑 34 条违规，exit 1 |
| E7 | DAL 被绕过 | 329 处 `sqlite3.connect`，DAL 仅 86 文件 |
| E8 | 债务账本过期 | 滞后 45 天，期间 884 次提交 |
| E11 | 高频直推 main | 近 25 天约 35 次/天；46 个未提交变更 |

### 1.2 为什么不是"再整理一次目录"

A 方案（就地修补）可以把指标做绿，但不改变一个事实：**任何模块仍可 `sys.path` 进任何模块**。3 个月后新代码会把债务补回来。C 方案唯一多做的一件事，就是让"新增"这条路走不通。

### 1.3 为什么不是"全面重写"

| 约束 | 事实 |
|---|---|
| 行为 oracle 不足 | 1,636 个测试存在，但合并门禁不阻断，无法证明"新 == 旧" |
| 领域代码规模 | 非测试核心链路 ~72 万行（扣重复副本后 ~48 万行） |
| 运行时不可重写 | 34 service + 24 timer + 云端分层运行 |
| 数据不可重写 | 19-DAL 8.9G、4-MEMORY 4.4G，schema 变更属另一 SPEC |
| 经验参数不可再生 | checkpoint / 阈值 / 权重 / 模型产物 |

按 1,000 行/日有效代码估算，仅核心域就需 400+ 人日，且没有等价性证明。**否决方案 B。**

---

## 2. 目标与非目标

### 2.1 目标

1. **目标 1 · 停止新增债务**：新代码只能进入 `packages/dreambuddy/`，边界违规即阻断。
2. **目标 2 · 恢复可验证性**：根目录一条命令可 collect、可跑核心 5 模块，CI 对核心模块有否决权。
3. **目标 3 · 建立可复制的迁移流水线**：每域迁移有固定 SOP、golden master、shadow、回滚。
4. **目标 4 · 收敛最大单点风险**：23 万行文件单副本，12 周内 ≤50,000 行。
5. **目标 5 · 云端零中断**：所有切换按域、灰度、可回滚，禁止 Big-Bang。

### 2.2 非目标（本 SPEC 明确不做）

| 不做 | 原因 / 归属 |
|---|---|
| 重写 10/11/12/14 的策略逻辑 | 行为关键、无 oracle；只做拆分与包装 |
| 变更数据库 schema | 另立 SPEC；本 SPEC 要求 schema 保持不变 |
| 改造云端部署形态 | 沿用现有 systemd + 分层暂停；只加健康检查门禁 |
| 重写认知记忆 / REA / 45 评测算法 | 属差异化资产，只做接口适配 |
| 一次性全量 lint/format 历史文件 | 已有 `force-exclude` 妥协，保持 |
| 删除 `legacy.*` 实现 | 迁移后仅 ARCHIVED，保留至少 30 天 |

---

## 3. 方案决策

### 3.1 三方案对比

| 维度 | A 修补 | B 全面重写 | **C 骨架重构 + 逐域收编（选定）** |
|---|---|---|---|
| 根因（无包边界） | 不解决 | 解决 | 解决 |
| 行为回归风险 | 低 | 极高 | 中低（逐域 shadow） |
| 周期 | 12 周 | 6-12 月+ | 4 周骨架 + 逐域 |
| 可逆性 | 高 | 不可逆 | 高（每域可回滚） |
| 12 个月后新增债务 | 继续增长 | 低 | 接近 0 |

### 3.2 决策与前提

**决策：采用 C，以 A 的 W1-W4 作为第 0 阶段。**

切换门：第 4 周末 M1 达成（`pytest --collect-only` exit 0 且新增 `sys.path.insert` = 0）后，才允许开始第 1 个域的迁移。M1 未达成 → 退回纯 A，C 顺延至下一季度。

### 3.3 ADR-001

```
ADR-001: 采用包化骨架 + Strangler 逐域迁移，否决全面重写
状态: Proposed（待评审）
背景: 1.93M 行 / 62 域 / 无包边界 / 测试无否决权 / 23 万行多副本
决策: 新包 + legacy 命名空间 + 边界门禁 + 逐域 shadow 迁移
理由: 根因是约束缺位而非布局；重写缺少行为 oracle 且规模不可承受
后果: 短期多 2-4 周指标转绿时间；长期新增债务趋 0
替代方案: A（仅清理，不换轨道）、B（不可逆、无 oracle）
回退条件: 见 §11 No-Go
```

---

## 4. 目标架构

### 4.1 目录结构

```
packages/
  dreambuddy/
    __init__.py
    core/                  # 领域无关基础设施（禁止 import domain/adapters/legacy）
      contracts.py         # 通用接口、Result、Error 基类
      config.py            # 配置加载（单一入口）
      clock.py / ids.py
    ports/                 # 端口定义（typing.Protocol），无实现
      store.py             # 数据访问端口（DAL 契约）
      exchange.py          # 交易所端口
      llm.py               # 模型调用端口
      notifier.py
    domain/                # 纯领域逻辑（禁止 IO、禁止 import legacy）
      evaluation/          # 45-评测
      risk/                # 13-风控
      execution/           # 22-执行
      memory/              # 4-MEMORY 适配层
    adapters/              # 端口实现（唯一允许临时 import legacy 的层）
      dal/                 # 19-DAL
      exchange/            # OKX 等
      llm/
    apps/                  # 组合根 / 入口装配
      trading_runtime/     # 新交易运行时入口
      cli/
      scheduler/
legacy/
  __init__.py
  loader.py                # 唯一允许 sys.path 的地方（集中注册 62 个模块根）
  modules/                 # 现有目录的命名空间视图（不移动原文件）
```

**关键约束：不移动现有文件。** `legacy.loader` 在进程启动时一次性注册现有目录，`legacy.modules.<name>` 指向原实现。迁移一个域 = 在新包写实现 + 把 `legacy` 引用替换为 `dreambuddy` 引用 + 旧实现标 ARCHIVED。

### 4.2 依赖方向（单向）

```
apps  →  adapters  →  ports  →  core
  ↓         ↓
domain ←────┘
  ✗  domain 不得 import adapters / legacy
  ✗  core 不得 import 任何上层
  ✗  packages 不得 import legacy（除 adapters 的迁移白名单，且只减不增）
  ✗  legacy 不得 import packages（禁止反向依赖）
```

### 4.3 双入口与运行时开关

| 入口 | 命令 | 状态 |
|---|---|---|
| legacy 入口 | 现有脚本 / systemd unit | 默认，云端现行 |
| 新入口 | `python -m dreambuddy.apps.trading_runtime` | 新增，仅本地与 shadow |
| 切换开关 | `DREAMBUDDY_RUNTIME=legacy\|shadow\|new` | 默认 `legacy` |

- `shadow`：新链路完整执行并落审计日志，但**不做真实下单/落库写**，结果与 legacy 对比；差异写 `artifacts/shadow_diff/<domain>.jsonl`。
- `new`：仅在 shadow 差异连续 7 天为 0 且回滚演练通过后启用。
- 非法值 **fail-closed**（拒绝启动），不允许静默降级为 legacy。

### 4.4 边界门禁

新增 `scripts/check_import_boundaries.py`，规则表 `0-系统文档管理/import_boundaries.tsv`（与 C10 白名单同模式）：

| 规则 | 判定 | 处置 |
|---|---|---|
| R-IMP-1 | `packages/dreambuddy` 的 `core` / `domain` 出现 `import legacy` | 阻断 |
| R-IMP-2 | `legacy/` 出现 `from dreambuddy` | 阻断 |
| R-IMP-3 | `packages/` 新增 `sys.path.insert` | 阻断 |
| R-IMP-4 | `adapters` 新增 `legacy` 引用超出白名单 | 阻断 |
| R-IMP-5 | 生产代码 `sqlite3/psycopg2/pg8000.connect` 不在 DAL | 阻断（复用 C10 棘轮） |

存量 white-list 只减不增，与 C10 相同的 ratchet 语义。

---

## 5. 实施计划

### 5.1 阶段总览

| 阶段 | 周 | 主题 | 里程碑 | 退出条件 |
|---|---|---|---|---|
| P0 | W1 | 止血与基线 | M0 | 基线入库；副本冻结；C10 口径可执行 |
| P1 | W2-W4 | 可收集 + 骨架 | **M1** | collect 0 error；新增 sys.path 0 |
| P2 | W5-W8 | 门禁硬化 + 首域 | **M2** | 核心 5 模块 blocking；C10 生产口径 0；45/13 完成 shadow |
| P3 | W9-W12 | DAL + 巨文件 + 账本 | **M3** | 巨文件单副本 ≤50k；DEBT 自动生成 |
| P4 | W13+ | 常态化逐域 | M4 | 每 2 周 1 域；新增债务 0 |

### 5.2 P0：止血与基线（W1）

| 任务 | 交付物 | 验收命令 |
|---|---|---|
| P0-1 全量基线快照 | `0-系统文档管理/baselines/engineering_baseline_20261126.json`（E1-E14 全字段） | 文件存在，字段数 ≥14 |
| P0-2 副本冻结 | 10- 主副本外标 `ARCHIVED`；`scripts/check_archived_copies.py` | 脚本 exit 0；改动副本即失败 |
| P0-3 C10 口径修正 | 区分 `production / tests / ops` 三类，测试不阻断 | `--ratchet --scope=production` exit 0 |
| P0-4 提交清理 | 未提交变更 ≤10，其余归档或提交 | `git status --porcelain` 行数 ≤10 |

### 5.3 P1：可收集与骨架（W2-W4）

| 周 | 任务 | 交付物 | 验收 |
|---|---|---|---|
| W2 | 修复根目录 collect（`pythonpath` / `import-mode` / 缺失 `__init__`） | pyproject 配置 | `pytest --collect-only -q` exit 0，0 error |
| W2 | 建立 `legacy.loader` 集中注册 | `legacy/loader.py` | 旧入口行为不变（冒烟通过） |
| W3 | `packages/dreambuddy/` 骨架 + `core/ports/domain/adapters/apps` 空实现 | 包骨架 | `import dreambuddy` 成功 |
| W3 | 边界门禁脚本 + CI job | `check_import_boundaries.py` + workflow | 故意违规 → exit 1 |
| W4 | sys.path 棘轮 | `scripts/check_syspath_ratchet.py` + pre-commit | 新增一处 → commit 失败 |
| W4 | `make test` 统一入口（marker/超时/并行） | Makefile target | 核心 5 模块可跑 |

**M1 验收（硬门）**

```bash
python -m pytest --collect-only -q                              # exit 0
python scripts/check_syspath_ratchet.py                         # exit 0，新增 0
python scripts/check_import_boundaries.py                       # exit 0
make test                                                       # 核心 5 模块全绿
```

### 5.4 P2：门禁硬化与首两域迁移（W5-W8）

| 周 | 任务 | 交付物 | 验收 |
|---|---|---|---|
| W5 | 核心 5 模块（12/13/14/19/23）连续 3 次全绿 | 修复 PR | 3 次连续绿 |
| W5 | 迁移试点域 **45-评测**（7.8k 行 / 35 测试） | `domain/evaluation` + 映射表 | golden master 通过 |
| W6 | 移除 5 模块 `continue-on-error`；coverage 非回归门禁 | ci.yml | 故意弄红 1 测试 → CI 红 |
| W6 | 45-评测 shadow 7 天，差异 0 后切 `new` | shadow 报告 | `shadow_diff/45.jsonl` 为空 |
| W7 | 迁移 **13-通用风控**（7.4k 行） | `domain/risk` | golden master + shadow 0 |
| W7 | 13 接入 `pre_trade_gate` 契约测试 | 契约测试 10+ | 全绿 |
| W8 | DAL 收编批次 1（前端 scripts + 15-监控） | 收编 PR | C10 生产违规 ≤10 |
| W8 | mypy 增量 + bandit 阻断（high） | CI 配置 | 分别故意失败 1 次验证 |

**M2 验收（硬门）**

```bash
# CI: 核心 5 模块 blocking 且绿
python scripts/check_db_direct_imports.py --ratchet --scope=production   # exit 0
python -m pytest packages/dreambuddy/domain/evaluation -q                # 绿
python -m pytest packages/dreambuddy/domain/risk -q                      # 绿
ls artifacts/shadow_diff/45.jsonl                                        # 不存在或空
```

### 5.5 P3：DAL、巨文件与账本（W9-W12）

| 周 | 任务 | 交付物 | 验收 |
|---|---|---|---|
| W9 | 巨文件 golden master（≥30 条固定输入→输出哈希） | `tests/golden/test_ml_trade_service.py` | 重构前后哈希一致 |
| W10 | 拆分一期：按域拆出 3-5 模块，主文件 ≤120,000 行，单副本 | 拆分 PR | 删除副本后全绿 |
| W10 | 迁移 **19-DAL** 端口化（`ports/store.py`） | adapter | 旧 DAL 调用兼容 |
| W11 | 迁移 **22-执行引擎**（13.4k） | `domain/execution` | shadow 7 天 0 差异 |
| W11 | `scripts/gen_debt_index.py` + 月度 job | 自动账本 | 抽检 10 项一致 |
| W12 | 主文件 ≤50,000 行或给出二期计划；main 分支保护 | 保护规则 + 计划 | 无 PR 直推被拒 |
| W12 | 回滚演练（45/13/19/22 各一次） | 演练记录 | 平均回滚 <10 分钟 |

**M3 验收（硬门）**

```bash
wc -l 10-经典指标系统/ml_trade_service.py          # ≤50000
find . -name "_embedded_ml_trade_service_source.py" | wc -l   # 0
python scripts/gen_debt_index.py --check            # 新鲜度 ≤7 天
git push origin main                                # 被分支保护拒绝
```

### 5.6 P4：常态化（W13+）

每 2 周迁移 1 个域，顺序：18-数据获取 → 23-自进化 → 48-涌现 → 其余。每个域必须走 §6 SOP，不允许"顺手迁"。

---

## 6. 逐域迁移 SOP（强制）

### 6.1 选域标准

同时满足才可进入迁移队列：

1. 有可运行的现有测试（≥10 个用例）；
2. 对外接口可枚举（≤20 个公开函数/类）；
3. 不直接持有交易所客户端或资金写权限；
4. 不属于 10/11/12/14 策略核心。

### 6.2 八步流程

| 步 | 动作 | 产物 | 门禁 |
|---|---|---|---|
| 1 | 接口清点 | `migration/<domain>/interfaces.md` | 接口数确认 |
| 2 | 建 golden master | 固定输入集 → 输出快照 | 旧实现全通过 |
| 3 | 新包实现（可复用旧代码） | `packages/.../<domain>` | 单测全绿 |
| 4 | 契约测试 | ports 契约 + 行为断言 | 与旧实现同输入同输出 |
| 5 | shadow 双跑 ≥7 天 | `artifacts/shadow_diff/<domain>.jsonl` | 差异 0 |
| 6 | 灰度切换（仅本地/单实例） | 开关记录 | 健康检查通过 |
| 7 | 云端切该域，legacy 保留 | 部署记录 | 回滚命令可执行 |
| 8 | 旧实现标 `ARCHIVED`（不删） | 标记 + 到期日 | 30 天后可清理 |

### 6.3 回滚协议

- 回滚开关：`DREAMBUDDY_RUNTIME=legacy`（单域粒度用 `DREAMBUDDY_<DOMAIN>_MODE`）。
- 回滚必须 ≤3 条命令，且写进迁移 PR 描述；未写回滚命令的 PR 禁止合并。
- 回滚后 24 小时内产出根因记录，不允许直接重试。

---

## 7. 测试策略

| 层 | 范围 | 要求 |
|---|---|---|
| 单元测试 | `packages/dreambuddy/domain/**` | 新增代码覆盖率 ≥80% |
| 契约测试 | `ports` 与 `adapters` | 每个端口 ≥1 组契约 |
| Golden master | 迁移域 + 巨文件 | 输入/输出哈希快照入库 |
| Shadow 回归 | 迁移域 | 差异 0 才允许切换 |
| 端到端 | 交易链路 | 沿用现有 E2E，不新增框架 |
| 门禁自测 | 每个 CI 门禁 | 必须有一次"故意违规→红"的验证记录 |

**TDD 硬约束**：新包代码先写失败测试，再写实现；禁止"先实现后补测试"。

---

## 8. 门禁与 CI 设计

| 门禁 | 位置 | 阻断 | 说明 |
|---|---|---|---|
| G0 基线存在 | CI | 是 | 基线文件缺失/过期 → 红 |
| G1 根目录可收集 | CI | 是 | collect error >0 → 红 |
| G2 sys.path 棘轮 | pre-commit + CI | 是 | 新增 → 红 |
| G3 边界门禁 | CI | 是 | 违规 import → 红 |
| G4 C10 直连（生产口径） | l0-contracts | 是 | 已有，修口径后转绿 |
| G5 核心 5 模块测试 | ci.yml | 是 | 移除 continue-on-error |
| G6 覆盖率非回归 | ci.yml | 是 | 低于基线 -1% → 红 |
| G7 回滚可用 | 发布前检查 | 是 | 无回滚命令 → 禁止发布 |
| G8 云端健康检查 | 部署后 | 是 | 健康端点失败 → 自动回滚 |

**原则**：一次只硬一个门禁。任何门禁转 blocking 前，必须先在 report-only 模式稳定运行 1 周，且有一次"故意违规"验证。

---

## 9. 可观测性与运行保障

1. **影子差异指标**：`shadow_diff_total{domain}`、`shadow_diff_rate{domain}`，差异率 >0 持续 1 小时告警。
2. **边界违规指标**：`import_boundary_violations`、`syspath_new_inserts`，纳入 15-监控告警系统。
3. **运行时开关审计**：`DREAMBUDDY_RUNTIME` / `<DOMAIN>_MODE` 每次变更写事件（沿用 chain_event 模式）。
4. **部署纪律**：云端按域切换，单次只切 1 域；切换窗口与交易时段隔离（避开开平仓高峰）。
5. **回滚演练**：每月 1 次随机域回滚，记录耗时；>10 分钟视为门禁失败。

---

## 10. 指标看板

| 指标 | 当前 | M1 (W4) | M2 (W8) | M3 (W12) | M4 (W24) |
|---|---:|---:|---:|---:|---:|
| 根目录 collect errors | 6 | **0** | 0 | 0 | 0 |
| 新增 `sys.path.insert` | 无约束 | **0** | 0 | 0 | 0 |
| `sys.path.insert` 总量 | 2,492 | ≤2,400 | ≤2,200 | ≤2,000 | ≤1,400 |
| 边界违规 | 未度量 | 0（新代码） | 0 | 0 | 0 |
| blocking 测试模块 | 0 | 5（本地） | **5（CI）** | 8 | 12 |
| CI `continue-on-error` | 8 | 8 | ≤3 | ≤2 | 0 |
| C10 生产违规 | 待分类 | ≤20 | **0** | 0 | 0 |
| `sqlite3.connect`（生产） | 待扣除测试 | ≤150 | ≤120 | ≤100 | ≤60 |
| 最大单文件行数 | 232,826 | 冻结 | 232,826 | **≤50,000** | ≤20,000 |
| 完成迁移域数 | 0 | 0 | 2 | 4 | 8 |
| DEBT 新鲜度 | 46 天 | ≤7 天 | ≤7 天 | ≤7 天 | ≤7 天 |
| 未提交变更 | 46 | ≤10 | ≤10 | ≤10 | ≤10 |

---

## 11. No-Go 与回退条件

| 触发条件 | 判定 | 动作 |
|---|---|---|
| 试点域迁移 >10 人日 | 耦合超预期 | 停止该域，粒度减半；连续 2 域失败 → 全案退回 A |
| shadow 差异经 2 轮修复仍 >0 | 行为不可等价 | 暂停切换，保留 legacy，另立专项 |
| 边界门禁导致开发效率下降 >20% 连续 2 周 | 约束过紧 | 转 report-only 2 周，再评估规则 |
| main 连续 2 周红 | 门禁失控 | 冻结新迁域，直到全绿 |
| 云端出现资金/订单异常 | 生产风险 | 立即 `legacy` 回滚，暂停全部迁移 |
| 第 4 周末 M1 未达成 | 前置不足 | 退回纯 A，C 顺延下一季度 |

**回退成本承诺**：任意单域回滚 ≤3 条命令、≤10 分钟；全案回退只需保留 legacy 入口，无数据迁移，故不需要数据回滚。

---

## 12. 风险登记册

| ID | 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|---|
| R1 | 双轨漂移（云端继续演进 legacy） | 高 | 高 | 单仓双入口；legacy 只修 P0；每域迁移前先 rebase |
| R2 | 无行为 oracle 导致"等价"误判 | 高 | 高 | golden master + shadow ≥7 天 + 契约测试 |
| R3 | 骨架迁移变成"搬文件" | 中 | 高 | 禁止移动原文件；只允许新包重写 + legacy 引用 |
| R4 | 门禁过严拖慢交付 | 中 | 中 | 一次只硬一个；先 report-only 1 周 |
| R5 | 巨文件拆分改变行为 | 中 | 高 | 先 golden master；拆分只搬运不改逻辑 |
| R6 | 迁移优先级被新功能挤占 | 高 | 中 | 路线图进 OKR；每周固定 2 天迁移窗口 |
| R7 | 37 个 service 入口未覆盖 | 中 | 中 | 迁移只改库层，不改入口；入口最后统一 |
| R8 | 权限/密钥在迁移中泄漏 | 低 | 高 | 复用 secret-scan；迁移不复制 `.env` |
| R9 | 文档再次滞后 | 高 | 中 | 每域迁移必须更新 ENGINEERING_INDEX + 本 SPEC 进度 |
| R10 | 评估指标被"刷绿" | 中 | 中 | 所有门禁必须有"故意违规→红"验证记录 |

---

## 13. 验收标准（全局）

**M3 结束时全部满足才算本 SPEC 完成：**

```bash
# 1. 可收集 / 可运行
python -m pytest --collect-only -q                         # exit 0
make test                                                   # 核心 5 模块绿

# 2. 边界与耦合
python scripts/check_import_boundaries.py                   # exit 0
python scripts/check_syspath_ratchet.py                     # exit 0
python scripts/check_db_direct_imports.py --ratchet --scope=production   # exit 0

# 3. 门禁有效（需附证据）
# CI 中 5 个核心模块无 continue-on-error；故意弄红 1 个测试 → 流水线红

# 4. 迁移与回滚
python -m pytest packages/dreambuddy -q                     # 绿
测试 diff artifacts/shadow_diff/45.jsonl artifacts/shadow_diff/13.jsonl  # 空/不存在
# 回滚演练 4 次记录，平均 <10 分钟

# 5. 巨文件
wc -l 10-经典指标系统/ml_trade_service.py                   # ≤50000
# 全仓仅 1 份完整实现

# 6. 账本
python scripts/gen_debt_index.py --check                    # 新鲜度 ≤7 天
```

---

## 14. 附录

### 14.1 迁移队列（前 8 个）

| 顺序 | 域 | 现有规模 | 测试数 | 选它的理由 |
|---|---|---:|---:|---|
| 1 | 45-评测系统 | 7.8k 行 | 35 | 最小、边界清晰、无资金写 |
| 2 | 13-通用风控 | 7.4k 行 | 少 | 关键但小；先补契约测试 |
| 3 | 19-数据访问层 | 10.8k 行 | 有 | 端口化基础，其他域依赖 |
| 4 | 22-执行引擎 | 13.4k 行 | 有 | 交易链路入口，shadow 价值高 |
| 5 | 18-数据获取中心 | 29.8k 行 | 83 | 面广但逻辑线性 |
| 6 | 23-自进化 | 59k 行 | 209 | 核心域，最后迁 |
| 7 | 48-涌现 | 20.8k 行 | 42 | factor gate 资产，需谨慎 |
| 8 | 4-MEMORY 适配层 | — | 118 | 只做端口适配，不动算法 |

### 14.2 目录映射表（迁移时填写）

| legacy 模块 | 新位置 | 迁移状态 | ARCHIVED 到期 |
|---|---|---|---|
| `legacy.modules.45_evaluation` | `dreambuddy.domain.evaluation` | 待迁 | — |
| `legacy.modules.13_risk` | `dreambuddy.domain.risk` | 待迁 | — |
| `legacy.modules.19_dal` | `dreambuddy.adapters.dal` | 待迁 | — |
| `legacy.modules.22_exec` | `dreambuddy.domain.execution` | 待迁 | — |

### 14.3 新增脚本清单（本 SPEC 引入）

| 脚本 | 作用 | 门禁 |
|---|---|---|
| `scripts/check_archived_copies.py` | 检测巨文件副本漂移 | G0 |
| `scripts/check_import_boundaries.py` | 包边界与反向依赖 | G3 |
| `scripts/check_syspath_ratchet.py` | 禁止新增 sys.path | G2 |
| `scripts/gen_debt_index.py` | 自动生成 DEBT_INDEX | G0/月检 |
| `scripts/run_shadow_diff.py` | 双跑并输出差异 | G5（迁移期） |

### 14.4 与既有资产的关系

| 既有资产 | 本 SPEC 的处理 |
|---|---|
| `49-交易框架协议` | 作为 `ports/` 的契约来源之一，不重写 |
| `45-评测系统` | 首个迁移域，算法不动 |
| `48 factor_gate` | 保留，新增门禁复用其 `assert_gate` 模式 |
| 认知系统 recall/record | 每阶段结论回写；迁移失败案例落能力缺口工单 |
| 三端协作 G0-G5 | 本 SPEC 的 G1-G8 与之并存，不替换 |

---

## 15. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-11-26 | 首版：方案 C SPEC，含四阶段、四里程碑、迁移 SOP、门禁与 No-Go |
