# DreamBuddy-V2 工程级架构评价报告

> **版本**: v1.0
> **评估日期**: 2026-11-26
> **评估基线**: commit `c3fb1f64cd`（branch `main`）
> **文档定位**: L2 工程评估报告。**不是**架构 SSoT，不覆盖系统设计口径；架构设计以 [SYSTEM_ARCHITECTURE_OVERVIEW.md](./SYSTEM_ARCHITECTURE_OVERVIEW.md) v4.2 为准。
> **评估方法**: 静态扫描 + 门禁实跑 + 文档对账 + 变更历史分析。**不含**人工访谈、主观问卷与交易正确性验证。
> **结论有效期**: 90 天（至 2027-02-24）。期间若 M1-M3 门禁达成，应重评。

---

## 0. 执行摘要

### 0.1 一句话结论

**架构蓝图达到 L4，代码约束落地停留在 L2。** 项目最稀缺的资产（架构 SSoT、认知闭环、REA 逆向解析、factor gate、三端治理）已经建成；但让这些资产真正生效的工程约束（包化、统一测试入口、阻断式门禁、单一实现副本）尚未落地。两者之间的落差，是当前最大的系统性风险。

### 0.2 评分

| 项 | 结果 |
|---|---|
| **加权总分** | **55.8 / 100** |
| **工程化成熟度** | **L2+（L3-）** |
| 设计层得分 | 78 / 100（架构、文档、自治理） |
| 执行层得分 | 47 / 100（包化、测试门禁、数据一致性、发布纪律） |
| 结论置信度 | 中高（关键结论均有可复现命令） |

与 [DEBT_INDEX.md](../DEBT_INDEX.md) 附录 A 的自评（L2+）一致；但本报告认为**不能进一步乐观**，因为自评中"文档体系 L3"成立，"测试体系 L2+"在门禁层面被高估了（见 E5）。

### 0.3 五个必须正视的硬伤

| # | 硬伤 | 量化证据 | 风险 |
|---|---|---|---|
| 1 | 23 万行文件的 3 个副本 | `ml_trade_service.py` 232,826 行 + 内嵌副本 232,637 行 + v2 986 行 | 一致性事故、修复无法收敛 |
| 2 | 模块边界靠文件系统 | 2,492 处 `sys.path.insert` / 1,999 个文件（占 38%） | 依赖不可分析、根目录测试不可收集 |
| 3 | 测试没有否决权 | [ci.yml](../.github/workflows/ci.yml) 8 处 `continue-on-error`，quality-gate 只卡 lint + frontend | 1,636 个测试文件的实际保护力接近 0 |
| 4 | 已配置的阻断门禁是红灯 | C10 直连棘轮本地实跑 **34 条违规，exit 1** | 治理规则失效，"只减不增"未执行 |
| 5 | 债务账本过期 | [DEBT_INDEX.md](../DEBT_INDEX.md) 最后更新 2026-10-11，滞后 45 天 | 103 项债务失去调度价值，P0 被遗忘 |

### 0.4 12 周路线图承诺（可机器判定）

| 里程碑 | 时间 | 机器可判定验收 |
|---|---|---|
| **M1 可收集** | 第 4 周末 | `pytest --collect-only -q` 退出码 0；新增 `sys.path.insert` = 0 |
| **M2 可阻断** | 第 8 周末 | 核心 5 模块测试 blocking 且绿；C10 = 0；coverage 非回归门禁生效 |
| **M3 可收敛** | 第 12 周末 | 巨文件单副本且 ≤50,000 行；DEBT 自动生成且新鲜度 ≤7 天；main 分支保护生效 |

---

## 1. 评估方法与口径

### 1.1 数据来源

1. **仓库静态扫描**：文件数、行数、`sys.path.insert`、`sqlite3.connect`、测试文件分布、文档规模。
2. **门禁实跑**：`pytest --collect-only`、`scripts/check_db_direct_imports.py --ratchet`。
3. **配置审阅**：`pyproject.toml`、`.pre-commit-config.yaml`、`.github/workflows/*.yml`。
4. **文档对账**：SSoT、DEBT_INDEX、README、文档地图的版本与日期。
5. **变更历史**：git 提交节奏、工作区漂移。

### 1.2 统计口径（重要）

- **代码行数**：排除 `.git`、`node_modules`、`.venv`/`venv`、`__pycache__`、`data/`。
- **`sqlite3.connect` 计数**：包含测试文件；生产代码口径需扣除 `tests/`（见 E7 备注）。
- **C10 违规计数**：脚本当前口径**包含测试与运维脚本**，这是门禁设计缺陷之一（见 6.2 反模式 R4）。
- **未评估**：GitHub Actions 线上实际运行状态（本地无法读取运行记录）、交易策略正确性、资金安全逻辑正确性。

### 1.3 评分的可推翻性

本报告所有扣分项都绑定可复现命令（附录 A）。任何一项证据被推翻，对应维度应重评。不接受"感觉改进了"作为关闭依据。

---

## 2. 评分卡

### 2.1 十维评分

| # | 维度 | 权重 | 得分 | 加权 | 主要依据 |
|---|---|---:|---:|---:|---|
| D1 | 架构分层与边界 | 12 | 60 | 7.2 | SSoT 完整；边界靠约定不靠机制 |
| D2 | 模块化与依赖管理 | 12 | 40 | 4.8 | 62 个编号域，无包化，2492 处 sys.path |
| D3 | 测试工程 | 10 | 55 | 5.5 | 1,636 个测试文件；无统一入口 |
| D4 | CI/CD 与门禁 | 10 | 50 | 5.0 | 20 个 workflow；核心测试非阻断 |
| D5 | 代码质量与安全 | 10 | 50 | 5.0 | secret-scan 已上；多副本/裸异常仍在 |
| D6 | 数据访问一致性 | 10 | 45 | 4.5 | DAL 存在；C10 红灯，329 处直连 |
| D7 | 文档与知识治理 | 8 | 70 | 5.6 | 3307 篇文档 + 元层中枢；入口陈旧 |
| D8 | 可观测与运维 | 8 | 65 | 5.2 | 34 service + 24 timer；入口冗余 |
| D9 | 交付与发布风险 | 10 | 45 | 4.5 | 25 天 884 次提交直推 main |
| D10 | 可演进 / 自治理 | 10 | 85 | 8.5 | 认知闭环 + REA + 45 评测 + factor gate |
| | **合计** | **100** | — | **55.8** | |

### 2.2 成熟度判定

对照 [DEBT_INDEX.md](../DEBT_INDEX.md) 附录 A：

| 等级 | 判定条件 | 本项目 |
|---|---|---|
| L2 基础级 | lint + 基本测试 + 手动构建 | ✅ 满足 |
| L3 规范级 | CI 完善 + 覆盖率 ≥60% + 代码审查常态化 | ❌ 覆盖率无门禁；测试非阻断；审查未强制 |
| L4 成熟级 | 覆盖率 ≥80% + 自动化门禁 + 定期债务评审 | ❌ |

**判定：L2+。** 关键差距不在"有没有工具"，而在"工具有没有否决权"。

---

## 3. 证据附录

> 每条证据包含：事实、复现命令、原始输出要点、工程影响。命令均在仓库根目录执行。

### E1 代码规模

**事实**：5,237 个 Python 文件，1,933,286 行（已排除数据与虚拟环境）。

```
find . -name "*.py" -not -path "./.git/*" -not -path "*/node_modules/*" \
  -not -path "*/.venv/*" -not -path "*/venv/*" -not -path "*/data/*" \
  -not -path "*/__pycache__/*" | wc -l          # 5237
```

**影响**：单仓百万行级 + 62 个顶层编号域，已超过"靠记忆维护"的临界点。没有包化与自动索引，新人/新 Agent 的进入成本会持续上升。

### E2 巨文件与多副本（最高风险）

**事实**：

| 文件 | 行数 |
|---|---:|
| [10-经典指标系统/ml_trade_service.py](../10-经典指标系统/ml_trade_service.py) | **232,826** |
| [9-基本面分析/backend/src/_embedded_ml_trade_service_source.py](../9-基本面分析/backend/src/_embedded_ml_trade_service_source.py) | **232,637** |
| [9-基本面分析/backend/src/ml_trade_service.py](../9-基本面分析/backend/src/ml_trade_service.py) | 948 |
| [9-基本面分析/ml_trade_service_v2.py](../9-基本面分析/ml_trade_service_v2.py) | 986 |

```
wc -l 10-经典指标系统/ml_trade_service.py \
      9-基本面分析/backend/src/_embedded_ml_trade_service_source.py
# 232826 / 232637
```

**影响**：

1. 23 万行单文件已无法做有效代码审查（任何 diff 都被淹没）。
2. 两份 23 万行内容几乎相同的副本，意味着**同一 bug 要修两次**，且无法保证一致。
3. [DEBT_INDEX.md](../DEBT_INDEX.md) D068 登记为 P1（24h），但规模在登记后继续扩大——债务管理已失去约束力。

### E3 模块边界靠 `sys.path`

**事实**：2,492 处 `sys.path.insert`，分布在 1,999 个文件中（占全部 Python 文件的 38.2%）。

```
grep -rn "sys.path.insert" --include="*.py" . | grep -v "/.venv/" | wc -l   # 2492
grep -rln "sys.path.insert" --include="*.py" . | grep -v "/.venv/" | wc -l  # 1999
```

**影响**：

1. 依赖不是声明式的，Pytest / mypy / IDE / REA 都无法可靠解析。
2. 同一模块在不同 cwd 下行为不同，CI 必须 `cd` 到子目录才能跑测试。
3. 这是 D077/D079/D084 三项架构债的共同根因，不解决它，其他架构治理都是局部修补。

### E4 根目录测试不可收集

**事实**：仓库根目录执行 `pytest --collect-only -q`，6 个模块导入失败后中断。

```
cd <repo-root> && python -m pytest --collect-only -q
# ERROR 13-通用风控模块/tests/test_gate_factory.py
# ERROR 13-通用风控模块/tests/test_l1_ml_alert.py
# ERROR 13-通用风控模块/tests/test_risk_capital_import.py
# ERROR 13-通用风控模块/tests/test_risk_engine.py
# ERROR 12-三屏趋势系统/tests/test_core.py
# ERROR 10-经典指标系统/tests/test_data_provider.py
# ModuleNotFoundError: No module named 'tests.test_core'
# ModuleNotFoundError: No module named 'classic_pipeline.data'
# !!! Interrupted: 6 errors during collection !!!
```

**影响**：没有统一回归入口。CI 靠 6 段 `cd <subdir> && pytest` 拼接，新增模块容易漏接；本地开发者也无法一条命令跑全量。

### E5 CI 中的测试没有否决权

**事实**：[ci.yml](../.github/workflows/ci.yml) 共 8 处 `continue-on-error: true`，覆盖全部 pytest 步骤（6 个模块级测试 + coverage + engine similarity）。

```
grep -c "continue-on-error" .github/workflows/ci.yml   # 8
```

[quality-gate](../.github/workflows/ci.yml#L215-L236) 只检查 `lint` 与 `frontend` 两个 job 的结果，测试 job 的结果不参与放行。

**影响**：

1. 1,636 个测试文件（E10）是真实资产，但在合并门禁上等于 0。
2. 覆盖率 job 同样 `continue-on-error`，且无阈值断言。
3. "测试通过"目前是声明，不是事实。

**公平性说明**：`l0-contracts.yml` 是真正的阻断 job（L0 契约测试 + MCP 壳 + C10 棘轮），说明团队知道怎么做阻断，只是没有推广到核心交易模块。

### E6 已配置的阻断门禁当前是红灯

**事实**：C10 直连棘轮在 [l0-contracts.yml](../.github/workflows/l0-contracts.yml#L59-L61) 中是 blocking step（无 `continue-on-error`）。本地实跑：

```
python3 scripts/check_db_direct_imports.py --ratchet
# exit=1
# 违规 34 条（new_file 31 条/30 个文件 + count_exceeded 3 条）
```

节选：

```
[new_file] 11-易经推理系统/scripts/memory_l4/winrate_guard.py [sqlite3] 当前 1 处 / 登记 0 处
[new_file] 15-监控告警系统/exporter/business_metrics_exporter.py [sqlite3] 当前 2 处 / 登记 0 处
[new_file] 23-四层闭环自进化交易架构/.../adapters/data_center.py [psycopg2] 当前 1 处 / 登记 0 处
[count_exceeded] 19-数据访问层/tests/test_mm_metric_vintage_write.py [sqlite3] 当前 8 处 / 登记 5 处
```

**影响**：要么 main 长期红，要么该 workflow 实际未执行/被忽略。两种情况下，"存量只减不增"的棘轮都名存实亡。

### E7 DAL 之外的数据库直连

**事实**：全仓 329 处 `sqlite3.connect`；`19-数据访问层` 只有 86 个 Python 文件。

```
grep -rn "sqlite3.connect" --include="*.py" . | grep -v "/.venv/" | wc -l   # 329
find 19-数据访问层 -name "*.py" | wc -l                                     # 86
```

**备注**：329 包含测试代码。C10 报告的历史基线为「179 处 / 85 文件，约 92% 在存储层之外」，与当前量级一致，说明直连没有收敛。

**影响**：换库、加审计、加多租户隔离都无从下手；数据一致性只能靠各模块自觉。

### E8 债务账本滞后与失真

**事实**：

- [DEBT_INDEX.md](../DEBT_INDEX.md#L3) 头部：版本 v2.5，更新日期 **2026-10-11**，维护原则写「债务状态变更即时更新」。
- 评估日 2026-11-26，滞后 **46 天**。
- 同期提交量：2026-11-01 至今 **884 次**。
- 账本登记 103 项，其中 P0 11 项；D051/D060/D061 仍未关闭，D068 规模恶化。

**影响**：账本不再具备调度价值。债务清单一旦失真，团队会重新回到"凭印象修 bug"。

### E9 文档规模与入口陈旧

**事实**：

| 指标 | 数量 |
|---|---:|
| Markdown 文件 | 3,307 |
| SPEC 文档 | 222 |
| 编号顶层模块 | 62 |
| 有 ENGINEERING_INDEX 的模块 | 27 |
| 架构 SSoT | 2,539 行，v4.2，2026-11-08 ✅ |

**反例**：

- [README.md](../README.md#L33) 写 `3-FRONTEND/dream-universal-gateway`，实际目录是 `3.1-FRONTEND`，`3-FRONTEND` 不存在。
- [README.md](../README.md#L54) 写「架构 SSoT v3.0」，实际 v4.2。
- [1-ARCHITECTURE/README.md](./README.md) 已归档但仍与现行文档同目录。

**影响**：SSoT 机制是对的，但"入口层"没有跟随。AI/新人从 README 进入会拿到过期路径，这在本项目（大量 Agent 协作）里成本很高。

### E10 测试分布

**事实**：1,636 个 `test_*.py`，22 个 `conftest.py`。分布（Top）：

| 模块 | 测试文件数 |
|---|---:|
| 11-易经推理系统 | 241 |
| 23-四层闭环自进化交易架构 | 209 |
| 1-ARCHITECTURE | 131 |
| 4-MEMORY | 118 |
| 34-前端应用训练系统 | 108 |
| 18-数据获取中心 | 83 |
| 54-L1架构能力聚合层 | 79 |
| 33-REA逆向解析工程 | 77 |
| 59-通用组件管理 | 76 |

**正面**：测试资产规模真实且集中在核心域，远超同类个人项目。
**负面**：分布碎片化（15+ 位置），无统一入口，且未与门禁绑定（E4/E5）。

### E11 提交节奏与工作区漂移

**事实**：

```
git log --reverse --format="%ad" --date=short | head -1   # 2026-06-09（首提交）
git log --oneline | wc -l                                  # 1578
git log --since="2026-11-01" --oneline | wc -l             # 884（25 天）
git log --since="2026-09-01" --oneline | wc -l             # 1274
git status --porcelain | awk '{print $1}' | sort | uniq -c # 30 M / 16 ??
```

**推算**：全生命周期约 9.3 次/天，最近 25 天约 **35 次/天**，加速近 4 倍；81% 的提交发生在最近 3 个月。

**影响**：

1. 高频直推 `main` + 无 PR 强制 + 测试非阻断 = 回归只能靠事后发现。
2. 工作区同时存在 30 个修改 + 16 个未跟踪文件，说明"未完成变更"与"已提交变更"长期并存，`git bisect` 与回滚都会失真。

### E12 重复实现

**事实**：31 个 `*okx*.py` 客户端相关文件；14 份分散的 `requirements*.txt`；13+ 个 `.env`。

**影响**：与 E2 同源——"复制粘贴即可用"的路径太短，缺少公共库（D029）与包化约束。

### E13 依赖管理

**事实**：[pyproject.toml](../pyproject.toml) 只有 `optional-dependencies` 分组，**无锁定版本、无统一 requirements**；[D108](../DEBT_INDEX.md) 记录 `pyyaml` 等未声明。

**影响**：环境不可复现；CI 与本地、本地与云端三套环境存在版本漂移风险。

### E14 运维单元规模

**事实**：仓库内 34 个 `.service` + 24 个 `.timer`。

**影响**：与 D098/D099 呼应——调度入口重叠。云端已做分层暂停（认知库 VM-1997236990），但仓库侧单元未收敛。

### E15 正面证据（必须记录）

| 资产 | 证据 | 价值 |
|---|---|---|
| 架构 SSoT | [SYSTEM_ARCHITECTURE_OVERVIEW.md](./SYSTEM_ARCHITECTURE_OVERVIEW.md) v4.2，2539 行，2026-11-08 | 设计口径统一，旧文档有归档横幅 |
| 文档元层 | `0-系统文档管理/`（规范/地图/治理/工具） | 文档本身被当工程对象管理 |
| CI 覆盖面 | 20 个 workflow，含 lint/typecheck/jest/boundary/l0-contracts/docs-link | 门禁意识强 |
| 安全前置 | `.pre-commit-config.yaml` 含 secret-scan | 凭证泄漏有第一道拦截 |
| 评测门禁 | factor_gate 七步短路 + 45-评测系统 | 罕见：把统计纪律写成代码 |
| 自治理 | 认知记忆 + 33-REA + post-commit 架构审计 | 具备"越用越聪明"的机制基础 |
| 三端协同 | 44-三端协作架构系统 + G0-G5 门禁 | 组织级工程约束 |

**评价**：这些不是"文档写得漂亮"，而是**有代码、有 CI、有测试**的机器化约束。它们是本项目真正的差异化资产，不应为了"整洁"而拆除。

---

## 4. 根因分析

### 4.1 因果链

```
无包化（E3）
   ↓
模块只能靠 sys.path 定位 → 依赖不可分析
   ↓
统一测试入口无法建立（E4）
   ↓
CI 只能用 cd + continue-on-error 拼接（E5）
   ↓
测试失去否决权 → 回归成本下降
   ↓
"先合并再修"成为默认策略 → 工作区漂移（E11）
   ↓
债务账本跟不上（E8）→ 门禁红灯被无视（E6）
   ↓
回到无包化继续加文件（E2/E12）
```

这是一个**负反馈闭环**：约束越弱，交付越快；交付越快，约束越难补。

### 4.2 为什么"设计超前、执行滞后"

| 角色 | 行为特征 | 产物 |
|---|---|---|
| 架构人格 | 长周期、结构化、追求闭环 | SSoT、SACG、认知系统、评测门禁 |
| 施工人格 | 短周期、目标驱动、复制优先 | 23 万行单文件、2492 处 sys.path、多副本 |

两者不是矛盾，而是**缺少一个把设计翻译成施工约束的中间层**。这个中间层就是：包边界、测试入口、阻断门禁、单一实现。路线图的全部内容就是补这一层。

---

## 5. 12 周路线图

### 5.0 总原则

1. **先止血，再治理**：第 1 周不追求改进，只追求"现状可测量、红灯可解释"。
2. **一次只硬一个门禁**：全量 blocking 会立刻堵死交付，必须按模块推进。
3. **所有验收必须机器可判定**：命令 + 退出码 + 数字，不接受截图与口头确认。
4. **存量豁免、增量禁止**：棘轮（ratchet）优先于一次性清理。
5. **不为整洁拆资产**：认知/评测/REA 不动，只让它们参与约束执行。

### 5.1 阶段 0：止血与基线冻结（第 1 周）

| 任务 | 动作 | 交付物 | 验收命令 |
|---|---|---|---|
| 0.1 冻结巨文件副本 | 10- 主副本外，其余标 `ARCHIVED`；CI 校验副本 hash 漂移即告警 | 冻结说明 + 校验脚本 | `python scripts/check_archived_copies.py` 退出码 0 |
| 0.2 建立工程基线 | 把 E1-E14 指标写入 JSON 快照 | `0-系统文档管理/baselines/engineering_baseline_20261126.json` | 文件存在且字段齐全 |
| 0.3 修正 C10 口径 | 门禁区分「生产代码 / 测试 / 运维脚本」三类；测试不阻断 | 脚本参数 + 白名单分类 | `--ratchet` 在测试口径下退出码 0 |
| 0.4 恢复 C10 绿灯 | 生产代码存量登记，新增即阻断 | 白名单 v2 | `--ratchet` 退出码 0 |

**阶段验收**：l0-contracts 的 C10 step 变绿，且新增一条生产直连能被拦住（用临时文件验证后删除）。

### 5.2 阶段 1：统一测试入口与包化骨架（第 2-4 周）

| 周 | 任务 | 交付物 | 验收 |
|---|---|---|---|
| W2 | 修复根目录 collect：`pythonpath` + `import-mode` + 缺失 `__init__.py` | `pytest.ini`/`pyproject` 配置 | `pytest --collect-only -q` 退出码 0，error 数 0 |
| W3 | 建 `packages/` 骨架 + 顶层包 `dreambuddy.*`；旧路径以 shim 兼容 | 包骨架 + 迁移映射表 | 新代码可 `import dreambuddy.xxx` |
| W3 | pre-commit 新增「禁止新增 sys.path.insert」棘轮 | hook + 白名单 | 新增一处即 commit 失败 |
| W4 | 统一入口 `make test`（分层 marker + 超时 + 并行） | Makefile target | `make test` 可跑核心 5 模块 |
| W4 | 生成 import 依赖快照，纳入架构审计 | `artifacts/import_graph.json` | 快照可 diff |

**里程碑 M1（第 4 周末）**：

```bash
python -m pytest --collect-only -q   # exit 0
git diff --name-only | xargs grep -c "sys.path.insert"   # 新增 0
make test                            # 核心 5 模块全绿
```

### 5.3 阶段 2：门禁硬化与 DAL 收编（第 5-8 周）

| 周 | 任务 | 交付物 | 验收 |
|---|---|---|---|
| W5 | 核心 5 模块（12/13/14/19/23）修红，先本地稳定 3 天 | 修复记录 | 5 模块连续 3 次全绿 |
| W6 | 移除这 5 个模块的 `continue-on-error` | ci.yml 改动 | PR 故意弄红一个测试 → CI 变红 |
| W6 | 覆盖率基线 + 非回归阈值（不低于基线 -1%） | 覆盖率门禁脚本 | 覆盖率下降 2% → CI 失败 |
| W7 | DAL 收编批次 1：前端 scripts + 15-监控 | 收编 PR + C10 报告 | C10 生产直连违规 ≤10 |
| W8 | 收编批次 2：22/23 adapters；mypy 增量 + bandit 阻断 | 门禁配置 | C10 = 0；bandit high ≥1 → CI 失败 |

**里程碑 M2（第 8 周末）**：

```bash
python3 scripts/check_db_direct_imports.py --ratchet   # exit 0
# CI: 核心 5 模块 blocking；coverage 阈值生效；mypy/bandit 在流水线内
```

### 5.4 阶段 3：巨文件拆解与账本自动化（第 9-12 周）

| 周 | 任务 | 交付物 | 验收 |
|---|---|---|---|
| W9 | 为 ml_trade_service 建特征化测试（golden master：固定输入 → 输出哈希） | 基线用例 ≥30 条 | 重构前后哈希一致 |
| W10 | 按域拆出 3-5 个模块，主文件 ≤120,000 行，只保留单一副本 | 拆分 PR | 删除副本后全量测试绿 |
| W11 | DEBT 自动生成：扫描行数/直连/`continue-on-error`/裸异常/重复 hash | `scripts/gen_debt_index.py` + 月度 job | 生成结果与人工抽检一致 |
| W12 | 主文件 ≤50,000 行（或给出二期拆分计划）；分支保护 + PR 模板 | 二期计划 / 保护规则 | `main` 直推被拒；PR 必过 3 个检查 |
| W12 | 复盘并重评 | 本报告 v1.1 | 附录 A 全部命令重跑 |

**里程碑 M3（第 12 周末）**：

```bash
wc -l 10-经典指标系统/ml_trade_service.py     # ≤50000，且全仓仅 1 份完整实现
python scripts/gen_debt_index.py --check      # 新鲜度 ≤7 天
git push origin main                          # 被分支保护拒绝（无 PR）
```

### 5.5 指标看板

| 指标 | 当前 | W4 | W8 | W12 |
|---|---:|---:|---:|---:|
| 根目录 pytest collect errors | 6 | **0** | 0 | 0 |
| 新增 `sys.path.insert` | 无约束 | **0** | 0 | 0 |
| `sys.path.insert` 总量 | 2,492 | ≤2,400 | ≤2,200 | ≤2,000 |
| blocking 测试模块数 | 0 | 5（本地） | **5（CI）** | 8 |
| CI `continue-on-error` 数 | 8 | 8 | ≤3 | ≤2 |
| C10 违规（生产口径） | 待分类 | ≤20 | **0** | 0 |
| `sqlite3.connect`（生产口径） | 待扣除测试 | ≤150 | ≤120 | ≤100 |
| 最大单文件行数 | 232,826 | 冻结 | 232,826 | **≤50,000** |
| DEBT 新鲜度 | 46 天 | ≤7 天 | ≤7 天 | **≤7 天** |
| 未提交变更数 | 46 | ≤20 | ≤10 | ≤10 |

---

## 6. 风险与反模式

### 6.1 实施风险

| 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|
| 包化一次性搬迁 5,000 文件导致全仓红 | 高 | 高 | 只建骨架 + shim，不搬迁存量；新代码走新包 |
| 核心测试转 blocking 后发现大量历史失败 | 高 | 中 | 先修 collect，再按模块逐个转；允许"已知失败清单"限时豁免 |
| 拆 23 万行文件改变行为 | 中 | 高 | 先建 golden master，重构只做搬运不改逻辑 |
| 门禁再次被 `continue-on-error` 绕过 | 中 | 高 | 门禁配置变更需 CODEOWNERS 审批；每月对账 |
| 债务账本自动生成后被当成"已完成" | 中 | 中 | 自动生成只解决新鲜度，不解决偿还；偿还率单独考核 |

### 6.2 反模式清单（禁止）

- **R1**：不要"一口气全量 blocking"。会立刻堵死交付，然后被整体关掉。
- **R2**：不要一次性把全部代码搬进 `packages/`。先建壳，再增量迁移。
- **R3**：不要在没有 golden master 的情况下拆 23 万行文件。
- **R4**：不要把测试脚手架算进生产门禁。C10 当前就把 `tests/` 计数，导致门禁看起来永远红。
- **R5**：不要用 `--write-whitelist` 无限刷新白名单。白名单只允许"存量登记一次 + 只减不增"。
- **R6**：不要为了通过 lint 而全量格式化历史文件。已有多处 `force-exclude` 是合理妥协，保持。

---

## 7. 结论

1. **这不是一个"架构失败"的项目，而是一个"约束缺位"的项目。** 设计资产的质量高于绝大多数同类项目，问题集中在落地机制。
2. **最高优先级不是写新功能，而是让已有测试与门禁产生否决权。** 只需 12 周、五个里程碑，就能把 L2+ 推到 L3。
3. **不要拆掉自治理资产。** 认知闭环、REA、45-评测、factor gate 是本项目最难复制的部分；正确做法是让它们成为约束的执行者（例如用同一套 `assert_gate` 模式实现 import/DAL/门禁自身的门禁）。
4. **报告可被推翻。** 附录 A 的每条命令都可重跑；任何一条证据失效，对应维度重评。

---

## 附录 A：可复现命令清单

```bash
# E1 规模
find . -name "*.py" -not -path "./.git/*" -not -path "*/node_modules/*" \
  -not -path "*/.venv/*" -not -path "*/venv/*" -not -path "*/data/*" \
  -not -path "*/__pycache__/*" | wc -l
find . -name "*.py" -not -path "./.git/*" -not -path "*/node_modules/*" \
  -not -path "*/.venv/*" -not -path "*/venv/*" -not -path "*/data/*" \
  -not -path "*/__pycache__/*" -print0 | xargs -0 cat 2>/dev/null | wc -l

# E2 巨文件
wc -l 10-经典指标系统/ml_trade_service.py \
      9-基本面分析/backend/src/_embedded_ml_trade_service_source.py

# E3 sys.path
grep -rn "sys.path.insert" --include="*.py" . | grep -v "/.venv/" | wc -l
grep -rln "sys.path.insert" --include="*.py" . | grep -v "/.venv/" | wc -l

# E4 根目录可收集性
python -m pytest --collect-only -q

# E5 CI 非阻断
grep -c "continue-on-error" .github/workflows/ci.yml

# E6/E7 DAL 门禁与直连
python3 scripts/check_db_direct_imports.py --ratchet; echo "exit=$?"
grep -rn "sqlite3.connect" --include="*.py" . | grep -v "/.venv/" | wc -l
find 19-数据访问层 -name "*.py" | wc -l

# E8 债务账本
head -5 DEBT_INDEX.md
git log --since="2026-11-01" --oneline | wc -l

# E9 文档
find . -name "*.md" -not -path "./.git/*" -not -path "*/node_modules/*" | wc -l
find . -name "SPEC*.md" -not -path "./.git/*" | wc -l
find . -name "ENGINEERING_INDEX.md" -not -path "./.git/*" | wc -l

# E10 测试
find . -name "test_*.py" -not -path "*/node_modules/*" -not -path "*/.venv/*" | wc -l

# E11 提交与漂移
git log --reverse --format="%ad" --date=short | head -1
git log --oneline | wc -l
git log --since="2026-11-01" --oneline | wc -l
git status --porcelain | awk '{print $1}' | sort | uniq -c

# E12 重复实现
find . -name "*okx*.py" -not -path "./.git/*" -not -path "*/.venv/*" | wc -l
find . -name "requirements*.txt" -not -path "./.git/*" -not -path "*/.venv/*" | wc -l

# E14 运维单元
find . -name "*.service" -not -path "./.git/*" | wc -l
find . -name "*.timer" -not -path "./.git/*" | wc -l
```

---

## 附录 B：术语与口径

| 术语 | 含义 |
|---|---|
| **SSoT** | Single Source of Truth，唯一事实源 |
| **C10 棘轮** | 直连门禁：白名单外新增 `sqlite3/psycopg2/pg8000` 直连即阻断；白名单内只减不增 |
| **blocking** | CI 中失败即导致流水线红、禁止合并 |
| **golden master** | 特征化测试基线：固定输入集合 → 输出快照/哈希，用于重构等价验证 |
| **生产口径** | 扣除 `tests/`、运维脚本后的统计数据；本报告 E7 已标注未扣除 |
| **L2+** | 介于「基础级」与「规范级」之间：工具齐备，但门禁未形成否决权 |

---

## 附录 C：评估局限

1. 未执行全量测试（预计耗时长且依赖外部服务），因此"测试是否全绿"不在本次结论内。
2. 未读取 GitHub Actions 线上运行记录，C10 红灯基于本地实跑，不能排除云端已单独修复。
3. 未审计交易策略与资金安全逻辑的正确性——本报告只评工程约束，不评交易有效性。
4. 统计均为 grep/wc 级近似，允许 ±3% 误差；趋势判断不受影响。

---

## 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-11-26 | 首版：十维评分、15 条证据、12 周路线图、反模式清单 |
