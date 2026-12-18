# PLAN-20261127 — 新旧架构过渡：单仓双轨

> **角色**: PLAN（过渡执行方案）
> **版本**: v1.0
> **状态**: 已确认（2026-11-27）；**分支操作已执行（2026-11-28）**：`release/cloud` 与 tag `cloud-baseline-20261128` 均建于 `2bd3c56d`（= 当时 origin/main，不含任何未提交改动）并推送 origin；云端 `/home/luke/dreambuddy` 已 checkout `release/cloud` 并 track `origin/release/cloud`，健康检查通过。同日完成文档归属：新架构设计独立至 `v2/`，legacy SSoT 仅留指针。
> **Owner**: 架构
> **supersedes**: 无
> **关联**: [DESIGN-20261127](./DESIGN-20261127-ENGINEERING-ARCHITECTURE.md) · [AUDIT-20261127](./AUDIT-20261127-FOUR-MODULE-CODE-ALIGNMENT.md) · SKILL [`dreambuddy-hotfix-forward-merge`](./skills/dreambuddy-hotfix-forward-merge/SKILL.md)

---

## 0. 结论（D-27 / D-28 / D-29）

| ID | 决策 | 结论 |
|---|---|---|
| D-27 | 仓库形态 | **单仓双轨**：不建独立新仓库、不建独立文档系统 |
| D-28 | 分支模型 | **`release/cloud` 稳定 + `main` 演进**：不建长期 `arch/v2` |
| D-29 | canonical remote | **`origin`（Dreambuddy-V2）唯一可写**；`multiskill` 转只读镜像 |

理由：独立仓库会把"新旧对齐"变成"两系统同步"，契约、CI、修复都要双份；长期分支三个月不合就合不回来。单仓双轨把冲突面压缩到少数薄壳文件。

---

## 1. 新旧五维区分（机器可判定）

| 维度 | 旧（legacy） | 新（v2） | 判定方式 |
|---|---|---|---|
| 路径 | 顶层编号目录（18/19/22/34/49/54/56…） | `packages/dreambuddy/**` | import 扫描 / diff 路径 |
| 分支 | `release/cloud` | `main` | git 分支 |
| 运行时 | `DREAMBUDDY_RUNTIME=legacy` | `=new`（中间态 `shadow`） | 环境变量 + `/health` 返回 `runtime` |
| 数据 | 现有库 | 只读旧库副本；写 `v2_*` 新库 | 库名前缀 + 连接串 |
| 事件 | 无 runtime 字段 | `chain_event.runtime ∈ {legacy, v2}` | 台账字段 |

**硬规则**：`packages/dreambuddy/**` 不得 import legacy（除白名单 adapters）；legacy 不得 import 新包。由 import-linter 与 diff 门禁判定。

---

## 2. 分支模型

```
release/cloud  ──hotfix/*──►  release/cloud ──deploy──► 云端
      │                            │
      └──── 单向 forward merge ────► main（新架构，本地开发）
                                   ▲
                             packages/dreambuddy/
```

- `release/cloud`：云端唯一拉取目标，只接受 hotfix 与回滚。
- `main`：新架构演进主线，可自由重构 legacy 之外的部分。
- 单向合并：**只允许 `release/cloud → main`**，禁止反向，直到 P3 切流。

---

## 3. 四条纪律

1. **单向**：hotfix 只进 `release/cloud`，24h 内前合 `main`；反向合并需 P3 决策。
2. **薄壳白名单**：新架构需要改旧代码时，只允许改白名单文件（初始 5 个，见 §6），且必须同步登记。
3. **hotfix 分支命名**：`hotfix/<yyyyMMdd>-<slug>`；禁止在 `release/cloud` 直接提交。
4. **频率是信号**：同一域 30 天内 hotfix ≥3 次，该域迁移优先级上调；不允许"无限修旧"。

---

## 4. 过渡五阶段

| 阶段 | 云端 | 本地/新架构 | 流量 | 回退方式 |
|---|---|---|---|---|
| P0 并存 | `release/cloud` 跑旧 | `main` 建空骨架 + 门禁 | 100% 旧 | 无需 |
| P1 影子 | 旧 | shadow 只读跑，输出比对 | 100% 旧 | 关 `DREAMBUDDY_RUNTIME` |
| P2 灰度 | 新旧并行（不同端口） | 新接少量能力 | 5%→50%→100% | 切回旧端口 |
| P3 切换 | 新为主 | 观察 + 修缺陷 | 100% 新 | 旧只读保底 1–2 迭代 |
| P4 退役 | 新 | 删除 legacy | — | tag 留档 |

**P1 之前新架构不接真实流量**——这是"本地错了可以再拉"成立的前提。

---

## 5. Hotfix SOP（摘要）

完整流程见 SKILL [`dreambuddy-hotfix-forward-merge`](./skills/dreambuddy-hotfix-forward-merge/SKILL.md)。

```
判定必须修旧 → 从 release/cloud 切 hotfix/* → 最小改动 + 测试
→ 合回 release/cloud + tag + 部署 + healthcheck
→ 24h 内 forward merge 到 main → 验证祖先关系 → 记录台账
```

三步验证（缺一不算完成）：

```bash
# 1. main 是否包含 hotfix 提交
git merge-base --is-ancestor <hotfix_sha> main && echo FORWARDED

# 2. release/cloud 是否领先 main
git log --oneline main..release/cloud

# 3. 新架构是否越界改了 legacy
git diff --name-only main -- ':!packages/dreambuddy' ':!1-ARCHITECTURE' ':!0-系统文档管理'
```

---

## 6. 薄壳白名单（初始）

| 文件 | 用途 | 允许的改动 |
|---|---|---|
| `dreambuddy_l0/__init__.py` | L0 门面薄壳 | 仅 re-export / 转发 |
| `54-L1架构能力聚合层/l1agg/__init__.py` | L1 能力入口 | 仅转发 |
| `56-L2架构能力聚合层/runtime/__init__.py` | L2 边界入口 | 仅转发 |
| `59-通用组件管理/components/registry.py` | 组件注册 | 仅新增注册项 |
| `49-交易框架协议/contracts/contract_manifest.v1.json` | 契约清单 | 仅新增条目 |

白名单变更必须在本文件登记，并由 diff 门禁校验。

---

## 7. 双 remote 治理

| Remote | 地址 | 权限 | 用途 |
|---|---|---|---|
| `origin` | `github.com:yunya1991/Dreambuddy-V2.git` | 读写 | **唯一 canonical** |
| `multiskill` | `github.com:yunya1991/dream-multiskill-v2.git` | **只读** | 历史镜像 |

规则：所有 CI、云端拉取、部署脚本只认 `origin`；向 `multiskill` 推送视为违规。切换为只读需在 GitHub 仓库设置中执行（需用户授权，本次未做）。

---

## 8. 初始化命令（需授权后执行，本次未执行）

```bash
# 1) 用当前 main 建立云端稳定分支
git branch release/cloud main
git push origin release/cloud

# 2) 打基线 tag，回滚用
git tag cloud-baseline-20261127 main
git push origin cloud-baseline-20261127

# 3) 云端更新拉取目标（在云端执行，属部署变更）
#    update.sh / webhook 中的 branch: main → release/cloud
```

> 未创建 `release/cloud` 之前，不得开始任何 hotfix 流程。

---

## 9. 验收判据

| 判据 | 通过条件 |
|---|---|
| 新旧可区分 | 五维中至少路径、分支、运行时三维可机器判定 |
| hotfix 不打乱本地 | 每次 hotfix 后 `main` 能 fast/merge 前合，无长期分叉 |
| 前合不漏 | CI 检查 `main..release/cloud` 为空或已声明例外 |
| 越界可控 | 新架构对 legacy 的改动只落在白名单 |
| 可回退 | 每次云端部署有 tag，10 分钟内可回滚 |
