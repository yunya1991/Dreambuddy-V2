# PLAN — 周期预测引擎 E0–E4（v0.1）

> 对应 SPEC：[SPEC-62-周期预测引擎-v0.2](../SPEC-62-周期预测引擎-v0.1.md)
> 复审：[REVIEW2 v0.2](./REVIEW2-SPEC-62-周期预测引擎-v0.2.md)（P0 6/6、P1 11/11 关闭，允许进入 Plan）
> 设计图：[架构](./DESIGN-62-cycle-forecast-arch.md) · [数据](./DESIGN-62-cycle-forecast-data.md) · [前端](./DESIGN-62-cycle-forecast-frontend.html)
> 日期：2026-12-21　归属：62 定义 / 40 实现 / 3.1 展示 / deploy 调度
> 用户决策：新增季度 systemd timer；窗口 SOT 归引擎；P0+P1 全修后进 Plan（已完成）

---

## 〇 · 交付边界（一句话）

新增一个**只读组装器** `cycle_forecast.py`：读 62 规则台账 + 四层相位 + 嵌套 + 美林 + 配比，归一化窗口后写 `cycle_forecast.json`；新增一个季度 timer；新增一个只读 API 与 `curves` 第三子页；不改 λ、不改 SAA、不改 15、不接交易域。

**不做**：不动 `asset_alloc.py` 计算；不动 `p1b_theory_cycle.py`；不新增 Tab；不写 `macro_constraint.caps`；不产方向票/价格目标；不臆造改造美林规则。

---

## 一 · 阶段总览与依赖

```
E0（62 规则台账+schema+测试）
  └─ E1（40 引擎+产物+schema+测试+systemd 两文件）
       └─ E2（3.1 API+前端子页+窗口 SOT 迁移）
            └─ E3（下游治理复核：15 不接入、23/11 零引用）
E4（原书核对，独立研究线，不阻塞 E1–E3；只决定是否开 v2）
```

| 阶段 | 出口 | 可并行 |
|---|---|---|
| E0 | 规则台账 14 条过 schema；6 值枚举自洽 | 否（E1 依赖） |
| E1 | 当前实况跑通，`target` 与 allocation 零差异；E-AC1–6/9–11/13/14/16/17 | 否 |
| E2 | API/前端三态；E-AC7/12/15；旧窗口算术下线 | 否 |
| E3 | E-AC8 全绿；15/23/11 零引用 | 可与 E4 并行 |
| E4 | 研究结论：是否具备升级证据 | 可与 E1–E3 并行 |

---

## 二 · E0 — 规则台账与契约 schema（62）

| 任务 | 变更文件 | 实现要点 | 验收 |
|---|---|---|---|
| E0-T1 规则台账 | `62-周期理论研究/config/cycle_engine_rules.v1.json`（新建） | 14 条，字段 `id/statement/source_ref/evidence_level/engineering_status/landing_layer/surrogate/forbidden_uses/note`；6 值枚举；R06 `rejected`+`surrogate=L4.preregistered`；R05 无数值参数 | schema 通过；14 条 ID 唯一 |
| E0-T2 规则 schema | `62-周期理论研究/schemas/cycle_engine_rules.v1.schema.json`（新建） | 枚举固定；`rejected → landing_layer=null`；`surrogate` 仅允许 `L4.preregistered` 或 null | jsonschema |
| E0-T3 产物 schema | `62-周期理论研究/schemas/cycle_forecast.v1.schema.json`（新建） | 覆盖 §4 全部块；窗口条件约束（`historical_cluster` 用 `offset_days`，`from/to=null`）；`direction` 只允许 null | jsonschema |
| E0-T4 测试 | `62-周期理论研究/tests/test_cycle_engine_rules.py`（新建） | 14 条、枚举、surrogate、R05 无数字参数、R06 落层 null | `pytest -q` 全绿 |

**命令**

```bash
cd 62-周期理论研究 && python3 -m pytest tests/test_cycle_engine_rules.py -q
```

---

## 三 · E1 — 引擎与产物（40 + deploy）

### 3.1 文件清单

| 任务 | 变更文件 | 说明 |
|---|---|---|
| E1-T1 主体 | `40-周期神经网络系统/scripts/cycle_forecast.py`（新建） | 单文件、无 `sys.path.insert`、无跨域 import；`__file__` 推导根 |
| E1-T2 测试 | `40-周期神经网络系统/tests/test_cycle_forecast.py`（新建） | 固定 fixture；不读真实 DAL/网络 |
| E1-T3 产物 | `40-周期神经网络系统/cycle_forecast.json`（生成并提交当期快照） | 原子写 |
| E1-T4 调度 | `deploy/systemd/dreambuddy-cycle-forecast.service`（新建） | 仿 alloc-drift-alert：`User=luke`、`venv-trading`、日志 `cycle-forecast.log` |
| E1-T5 调度 | `deploy/systemd/dreambuddy-cycle-forecast.timer`（新建） | `OnCalendar=*-01,04,07,10-01 08:40:00`、`Persistent=true` |

### 3.2 实现步骤（按函数拆分）

1. **CLI/IO**：`--as-of`（缺省取 `allocation_plan.as_of_quarter`）、`--write` / `--dry-run`（默认 dry-run）、`--now`（测试注入月份）；`load_json` + `atomic_write_json`（同目录 tmp + `os.replace`）。
2. **L1 phases**：读 `theory_cycle.json#cycles`；四层 + `halving` 分支；透传 `as_of_period` / `data_lag_months`；`direction` 恒 null；逐层 `degraded` 原样记录。
3. **L2 nesting**：读 `nesting_view`；缺失 → `status="unavailable"`；只透传白名单字段。
4. **L3 clock**：取最新 `runtime/merrill_dual_run_*.json`（按文件名排序最后）；`phase_tag` 取 `nesting.constraint`，`effect="tag_only"`；`modified_merrill.status="unresolved"`。
5. **L4 windows**：
   - KD：契约 `phase_table` 命中当前相位 → `from=f"{from}-01"`、`to=f"{to}-12"`、`granularity="year_to_month"`、`status` 由 `as_of_month` 判定；
   - 三层：`theory_cycle.cycles[key].projection.window` → `duration_window`，`note` 固定；
   - 减半：契约 `halving_time_window.params` → `offset_days`，`from/to=null`，`unit="day_offset"`；
   - 预注册：`40/config/windows.json` 存在才读，缺失 → `preregistered_available=false`；
   - 计算 `horizon_months` / `months_remaining` / `status`（仅 `from/to` 非空时）。
6. **L5 asset_map/gaps**：契约 `asset_mapping` 5 条 → `claim_origin`（原文）+ `class_mapping_origin="本仓映射"`；类归属走内置 5 条映射表（带注释，不读 `saa/lambda`）；`gaps` 6 条。
7. **L6 allocation**：完整透传 `saa/target/deltas/taa_raw/taa_neutral/constraints/band/turnover/...`；嵌入 `run_hash`；`kondratieff_constraint=null` + `_status="not_implemented"`。
8. **L7 组装**：`capability`（含 `modified_merrill="unavailable"`）、`rules{effective/unresolved/rejected}`、`status/degraded/stale_inputs/stale_reasons`、`as_of_month`、`data_cutoff=最旧 as_of_period`、`disclaimer`。
9. **降级**：任一缺失 → 对应块 degraded，`exit 0`；规则台账缺失 → `rules_missing`，不硬编码顶替；`--as-of` 与 allocation 冲突 → `degraded:as_of_conflict` 且不写 target 快照。

### 3.3 测试清单（E1-T2，≥16 例）

| # | 用例 | 对应 AC |
|---|---|---|
| 1 | 输出过 `cycle_forecast.v1` schema | E-AC1 |
| 2 | 禁止键 grep = 0；窗口必填字段齐全 | E-AC2 |
| 3 | `claim_origin` / `class_mapping_origin` 正确 | E-AC3 |
| 4 | `target/deltas/constraints` 与 fixture plan 差 ≤1e-9 | E-AC4 |
| 5 | `direction` 恒 null | E-AC5 |
| 6 | 缺 theory → phases=[]、exit 0 | E-AC6 |
| 7 | 缺规则台账 → `rules_missing`，不硬编码 | E-AC6 |
| 8 | 规则块与台账一致（effective/unresolved/rejected） | E-AC9 |
| 9 | 幂等：两次输出除 `generated_at` 全等 | E-AC10 |
| 10 | systemd 恰两个新文件（shell 校验，见 §五） | E-AC11 |
| 11 | `run_hash` 不一致 → `stale_reasons` | E-AC14 |
| 12 | 窗口 `open/expired`、`months_remaining` 边界（含已开始窗口） | E-AC16 |
| 13 | `horizon_months` 与月差自洽；减半 `offset_days` | E-AC16 |
| 14 | 相位 `as_of_period` / 基钦 `data_lag_months=2` | E-AC17 |
| 15 | KD 窗口来自 phase_table，`granularity=year_to_month` | E-AC2/16 |
| 16 | `--as-of` 冲突 → degraded 且不写快照 | SPEC §6 |

**命令**

```bash
cd 40-周期神经网络系统
python3 -m pytest tests/test_cycle_forecast.py tests/test_asset_alloc.py -q
python3 scripts/cycle_forecast.py --as-of 2026-Q4 --dry-run
python3 scripts/cycle_forecast.py --as-of 2026-Q4 --write
```

### 3.4 调度实现（E1-T4/T5）

```ini
# dreambuddy-cycle-forecast.timer
[Unit]
Description=Dreambuddy cycle forecast timer (quarterly 08:40 Asia/Shanghai)

[Timer]
OnCalendar=*-01,04,07,10-01 08:40:00
Persistent=true
Unit=dreambuddy-cycle-forecast.service

[Install]
WantedBy=timers.target
```

- `service` 以 `User=luke`、`WorkingDirectory=/home/luke/dreambuddy/40-周期神经网络系统`、`ExecStart=/home/luke/venv-trading/bin/python .../cycle_forecast.py --write` 运行，日志 `append:/home/luke/logs/datacenter/cycle-forecast.log`。
- **C1 验证**：云端 `systemd-analyze calendar '*-01,04,07,10-01 08:40:00'`；语法不符则改 `*-1,4,7,10-1 08:40:00`。
- 若 allocation 未刷新，引擎写 `status="stale"`，不阻断；不反向触发 allocation。

---

## 四 · E2 — API 与前端（3.1）

### 4.1 文件清单

| 任务 | 变更文件 | 说明 |
|---|---|---|
| E2-T1 白名单 | `3.1-FRONTEND/src/lib/cycle-data.ts`（改） | `CYCLE_ARTIFACT_FILES` 增 `cycle_forecast.json` |
| E2-T2 拾取层 | `3.1-FRONTEND/src/lib/cycle-forecast.ts`（新建） | `pickForecast()` 字段白名单；`validateRunHash()` 读 `allocation_plan.json` 比对 |
| E2-T3 路由 | `3.1-FRONTEND/src/app/api/cycle/forecast/route.ts`（新建） | `runtime='nodejs'`；缺失/坏 schema → `not_ready`；hash 不一致 → `stale` |
| E2-T4 测试 | `3.1-FRONTEND/src/app/api/cycle/forecast/__tests__/route.test.ts`（新建） | 白名单、not_ready、stale |
| E2-T5 Hook | `3.1-FRONTEND/src/components/features/cycle/useForecast.ts`（新建） | react-query，`retry:false` |
| E2-T6 视图 | `3.1-FRONTEND/src/components/features/cycle/CycleForecast.tsx`（新建） | M1–M5，三态 |
| E2-T7 测试 | `3.1-FRONTEND/src/components/features/cycle/CycleForecast.test.tsx`（新建） | M1 徽标/ M2 状态 / M3 类归属 / M4 数值 / 空态 |
| E2-T8 子页 | `3.1-FRONTEND/src/components/features/cycle/CycleWorkspace.tsx`（改） | `CycleSub` 增 `'engine'`；`SUBS.curves` 增第三项；render 分支 |
| E2-T9 SOT 迁移 | `3.1-FRONTEND/src/lib/cycle-window.ts` + `CycleAllocation.tsx`（改） | 删除从 `projection.window` 推导；窗口卡改消费 `/api/cycle/forecast`；仅保留布局裁剪 |

### 4.2 关键实现点

1. **API 白名单**：严格按 SPEC §5；不返回输入绝对路径、`source_digest`。
2. **读时校验**：`forecast.allocation.run_hash` vs `allocation_plan.json#run_hash`；不等 → `degraded:true, status:'stale', stale_reasons:['allocation_hash_mismatch']`。
3. **前端零重算**：`CycleForecast` 只格式化；`months_remaining/status` 若 API 未重算，则页面显式显示 `as_of_month`（C2）。
4. **窗口 SOT**：`CycleAllocation` 的 `WindowCard` 改为从 `useForecast` 取 windows；`buildTimeline` 只接收标准化窗口做布局，不再读 `projection`。先做一致性对照（同窗口两处数值相等），通过后删旧路径。
5. **Tab 红线**：`TABS` 仍 6 项；只加 `curves` 子页。

### 4.3 测试与验收

```bash
cd 3.1-FRONTEND
npx tsc --noEmit
npm test -- --runInBand CycleForecast
npm test -- --runInBand cycle-window
```

浏览器验证（E2 完成后）：周期工作台 `?tab=curves&sub=engine`，检查 M1–M5、空态、降级态、免责块、单位。

---

## 五 · E3 — 下游治理复核（零代码改动）

| 任务 | 内容 | 验收 |
|---|---|---|
| E3-T1 消费边界测试 | `62-周期理论研究/tests/test_forecast_consumer_boundary.py`（新建） | 扫描 `23-*`、`11-*`、`15-*` 对 `cycle_forecast` 的 import/读取 = 0；`macro_constraint.caps` 写入 = 0 |
| E3-T2 15 保持现状 | 不改 `15-监控告警系统/scripts/alloc_drift_alert.py` | `git diff` 为空；其测试全绿 |
| E3-T3 42/43/50 只读检查 | grep 禁止直接读 `cycle_forecast` | 0 命中（或仅为文档引用） |

```bash
cd 62-周期理论研究 && python3 -m pytest tests/test_forecast_consumer_boundary.py -q
cd 15-监控告警系统 && python3 -m pytest tests/test_alloc_drift_alert.py -q
```

---

## 六 · E4 — 原书核对（研究线，不阻塞）

| 任务 | 产出 | 出口 |
|---|---|---|
| E4-T1 改造美林规则 | `62-周期理论研究/docs/RESEARCH-原书核对-改造美林与地产-v0.1.md` | 有原文规则 → 评估 `cycle_forecast.v2`；无 → 保持 `unresolved` |
| E4-T2 地产判定方法 | 同上 | 决定 R08 能否从 `partial` 升级 |
| E4-T3 作者局限声明 | 同上 | 补 `known_limits` 到契约/SPEC |

> E4 不得用二手转述替代原文；无原文时结论固定为「未取得」。

---

## 七 · 文件变更总表

| 类型 | 路径 |
|---|---|
| 新建（62） | `config/cycle_engine_rules.v1.json`、`schemas/cycle_engine_rules.v1.schema.json`、`schemas/cycle_forecast.v1.schema.json`、`tests/test_cycle_engine_rules.py`、`tests/test_forecast_consumer_boundary.py`、`docs/RESEARCH-原书核对-改造美林与地产-v0.1.md` |
| 新建（40） | `scripts/cycle_forecast.py`、`tests/test_cycle_forecast.py`、`cycle_forecast.json`（产物） |
| 新建（deploy） | `deploy/systemd/dreambuddy-cycle-forecast.service`、`.timer` |
| 新建（3.1） | `app/api/cycle/forecast/route.ts`、`app/api/cycle/forecast/__tests__/route.test.ts`、`lib/cycle-forecast.ts`、`components/features/cycle/useForecast.ts`、`components/features/cycle/CycleForecast.tsx`、`components/features/cycle/CycleForecast.test.tsx` |
| 修改（3.1） | `lib/cycle-data.ts`（白名单）、`lib/cycle-window.ts`（SOT）、`components/features/cycle/CycleAllocation.tsx`（窗口卡）、`CycleWorkspace.tsx`（子页） |
| 明确不改 | `asset_alloc.py`、`p1b_theory_cycle.py`、`15/scripts/alloc_drift_alert.py`、`TABS` 六项、`macro_constraint` |

---

## 八 · 验收矩阵（E-AC → 任务）

| AC | 任务 | 方式 |
|---|---|---|
| E-AC1 | E0-T3 / E1-T1 / T2 | jsonschema |
| E-AC2 | E1-T1 | grep + 单测 |
| E-AC3 | E1-T1 | 单测 |
| E-AC4 | E1-T1 | 单测（fixture 对照） |
| E-AC5 | E1-T1 | 单测 |
| E-AC6 | E1-T1 | 缺文件注入 |
| E-AC7 | E2-T2/T3 | 集成测试 |
| E-AC8 | E3-T1/T2 | grep + pytest |
| E-AC9 | E0-T1/T4 | jsonschema + 枚举 |
| E-AC10 | E1-T1 | 幂等 |
| E-AC11 | E1-T4/T5 | `git diff --stat deploy/systemd` |
| E-AC12 | E2-T6/T7 | 渲染测试 |
| E-AC13 | E1-T1 / E2-T6 | 断言 |
| E-AC14 | E1-T1 / E2-T2 | 篡改注入 |
| E-AC15 | E2-T9 | grep + 单测 |
| E-AC16 | E1-T1 | 单测 |
| E-AC17 | E1-T1 | 单测 |

---

## 九 · 部署与同步（三段式，禁止直传）

1. 本地：按 E0→E1→E2→E3 提交**精确文件**，conventional commit。
2. `git push origin <branch>`。
3. 云端：`sudo -n -u luke -H git -C /home/luke/dreambuddy pull --ff-only origin <branch>`；若有运行期产物分叉，`git stash push -u → pull → stash pop`。
4. 云端：`sudo systemctl daemon-reload && sudo systemctl enable --now dreambuddy-cycle-forecast.timer`；`systemd-analyze calendar` 验证；`sudo systemctl start dreambuddy-cycle-forecast.service` 跑一次；检查 `cycle_forecast.json` mtime 与日志。
5. 云端 API 冒烟：`curl -s localhost:<port>/api/cycle/forecast | jq '.status, .capability.point_turn'`（端口按现有反代）。
6. 回滚：`systemctl disable --now dreambuddy-cycle-forecast.timer`，删除产物即回到现状；前端 fail-open 显示「未就绪」。

> 遵循硬约束：代码只走 `本地 → GitHub → 云端 pull`；`rsync` 仅用于数据镜像，不用于代码目录。

---

## 十 · 风险与缓解

| # | 风险 | 缓解 |
|---|---|---|
| R1 | timer 先于 allocation 刷新 | 产物 `stale` + `run_hash` 校验；季度初人工先跑 allocation；不反向触发 |
| R2 | `OnCalendar` 语法在 systemd 不成立 | E1 第一项做 `systemd-analyze calendar`；备选语法写入 Plan |
| R3 | 窗口 SOT 迁移导致旧页数值变化 | 先一致性对照（同窗口两处相等），再删旧算术；灰测 |
| R4 | 引擎与 allocation 双份 target 漂移 | 只读透传 + E-AC4 + API `run_hash` 校验 |
| R5 | 前端测试运行器差异（vitest/jest） | 按 `3.1-FRONTEND/package.json` 现有脚本执行，不新增测试框架 |
| R6 | 云端 pull 冲突（运行期产物） | `stash push -u → pull --ff-only → stash pop`；冲突不自动解 |
| R7 | 规则台账与代码漂移 | `rule_set_version` + E-AC9；改规则必须升版本 |

---

## 十一 · 执行顺序（建议）

```
1. E0-T2 schema → E0-T1 台账 → E0-T4 测试
2. E1-T1 引擎（先 dry-run）→ E1-T2 测试 → E1-T3 产物
3. E1-T4/T5 systemd → 云端 C1 验证
4. E2-T1/T2/T3 API → E2-T4 测试
5. E2-T5/T6/T7 前端 → E2-T8 子页 → E2-T9 SOT 迁移 → tsc/测试/浏览器
6. E3 边界测试 + 15 零改动确认
7. E4 研究（可与 3–6 并行）
8. 三段式提交/部署；云端启 timer 并跑一次
```

---

## 十二 · 变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| v0.1 | 2026-12-21 | 按 SPEC v0.2 + REVIEW2 出 E0–E4 Plan：E0 规则台账/schema；E1 引擎+产物+systemd 两文件+16 测试；E2 API+前端子页+窗口 SOT 迁移；E3 下游治理；E4 原书核对；含文件清单、验收矩阵、部署与回滚 |
