---
name: dreambuddy-hotfix-forward-merge
description: 云端热修硬门禁：hotfix 只进 release/cloud，24h 内单向 forward merge 到 main，验证祖先关系并登记台账。
  Invoke when a bug must be fixed on the cloud release branch, when the user says
  hotfix/热修/紧急修复/云端修复, or when main and release/cloud have diverged.
version: 1.0.0
created: 2026-11-27
status: active
category: orchestration
triggers:
- hotfix
- 热修
- 紧急修复
- 云端修复
- 线上修复
- forward merge
- 前合
- release/cloud
- 分支分叉
depends_on:
- git
- dreambuddy-cloud-ops
- safe-service-restart
- dream-code-deploy-pipeline
provides:
- hotfix-forward-merge
- cloud-release-guard
- branch-divergence-check
---

## Autonomy Boundary

可自主执行：
- 创建 hotfix 分支、提交、合并、打 tag
- 运行测试、diff 检查、祖先关系校验
- 写台账与认知记录

需用户确认：
- 创建 `release/cloud`、修改云端拉取分支、修改 remote 权限
- 生产部署与回滚
- 修改薄壳白名单

禁止：
- force push、改写已发布历史
- 在 `release/cloud` 直接提交
- 反向合并（main → release/cloud）直到 P3 切流
- 跳过前合或伪造验证结果

---

# Dreambuddy Hotfix Forward Merge（云端热修单向合并）

> 解决：云端修 bug 之后，本地 `main`（新架构）被打乱。
> 机制：hotfix 只落 `release/cloud`，24h 内**单向**前合到 `main`，并用祖先关系验证，不靠人记。

---

## 一、何时调用

满足任一条件：

1. 生产/云端出现 bug，需要在 `release/cloud` 修复；
2. 用户说「热修」「hotfix」「紧急修复」「线上修复」；
3. 发现 `main` 与 `release/cloud` 已分叉，需要收口；
4. 部署前需要确认"这次修复是否会打乱本地新架构"。

**不触发**：
- 纯本地 bug（走 `dream-bugfix-workflow`）；
- 纯部署/回滚（走 `dream-code-deploy-pipeline`）；
- 新架构功能开发（走 `dream-feature-landing-workflow`）。

---

## 二、核心原则（四条）

| # | 原则 | 原因 |
|---|---|---|
| 1 | **单向**：`release/cloud → main` | 反向合并会把未验证的新架构带上生产 |
| 2 | **薄壳**：改旧代码只能动白名单 | 把冲突面压到 ≤5 个文件 |
| 3 | **24h**：hotfix 合并后一天内前合 | 超期分叉会指数级变难 |
| 4 | **tag**：每次云端部署打 tag | 10 分钟内可回滚 |

---

## 三、硬门禁流程（不可跳过、不可乱序）

### Step 0：判定是否真的必须修旧

先问三个问题：

1. 这个 bug 能否在 `main`（新架构）修？
2. 能否通过配置/开关绕过，不改代码？
3. 是否属于已迁移能力的缺陷？

> 任一为"是" → 不走 hotfix，走对应新架构流程。
> 只有"必须修 legacy 且线上受影响"才继续。

### Step 1：从 release/cloud 切分支

```bash
git fetch origin
git switch -c hotfix/$(date +%Y%m%d)-<slug> origin/release/cloud
```

**禁止**从 `main` 切 hotfix；禁止直接在 `release/cloud` 提交。

### Step 2：最小改动 + 验证

```bash
# 改动范围检查：只允许业务文件，不允许顺手重构
git diff --stat

# 跑该域测试（示例）
python3 -m pytest <相关测试> -q
```

要求：
- 单次 hotfix 改动文件数 ≤5（超过则拆）；
- 必须有一条能复现原 bug 的测试或明确的手工复现步骤；
- 不修改契约 schema（需改契约 → 走 49 的 ADR 流程）。

### Step 3：合回 release/cloud

```bash
git add -A && git commit -m "fix(<scope>): <一句话>"
git switch release/cloud
git merge --no-ff hotfix/<...>
git push origin release/cloud
```

### Step 4：打 tag + 部署 + 健康检查

```bash
git tag hotfix-$(date +%Y%m%d-%H%M) release/cloud
git push origin --tags
# 部署（云端）
# 健康检查：/health 必须返回 200 且 runtime=legacy
```

部署与重启必须走 `dream-code-deploy-pipeline` 与 `safe-service-restart`。

### Step 5：24h 内前合到 main

```bash
git switch main
git fetch origin
git merge --no-ff origin/release/cloud -m "chore: forward-merge release/cloud hotfix <sha>"
# 冲突时见 §五
git push origin main
```

### Step 6：机器验证（缺一不算完成）

```bash
# ① main 是否包含 hotfix
git merge-base --is-ancestor <hotfix_sha> main && echo "FORWARDED_OK"

# ② release/cloud 是否还有未前合的提交
git log --oneline main..origin/release/cloud

# ③ 新架构是否越界改 legacy
git diff --name-only main -- ':!packages/dreambuddy' ':!1-ARCHITECTURE' ':!0-系统文档管理'
```

判定：
- ① 必须输出 `FORWARDED_OK`；
- ② 必须为空（或有登记的例外）；
- ③ 只能出现白名单文件。

### Step 7：登记台账 + 认知

台账字段（追加到部署/热修记录）：

```text
ts | hotfix_sha | release_tag | 影响服务 | 复现用例 | 前合状态 | 白名单是否越界 | 操作人
```

认知写入（record）：

```text
[经验][hotfix] <域> <症状> → <修复>；前合 <sha>；耗时 <x>；是否暴露架构缺口 <是/否>
```

若暴露架构缺口（例如同一域反复热修），追加一条"该域迁移优先级上调"。

---

## 四、分叉收口（已发生分叉时）

```bash
# 看差多少
git log --oneline main..origin/release/cloud
git log --oneline origin/release/cloud..main

# 只在 release 上的修复，逐个 cherry-pick 或整体 merge
git switch main
git merge --no-ff origin/release/cloud
```

若冲突集中在 legacy 文件：**以 release/cloud 为准**（生产已验证），新架构侧改薄壳适配。

---

## 五、冲突处理原则

| 冲突位置 | 处理 |
|---|---|
| legacy 业务文件 | 以 `release/cloud` 为准，main 侧让路 |
| 薄壳文件（白名单） | 人工合并，保留双方意图，补测试 |
| 契约文件 | 停止合并，升级为 ADR 决策，不允许临时改 schema |
| `packages/dreambuddy/**` | 理论上不应冲突；若冲突说明有人越界改新架构，先查责任人 |

---

## 六、禁止清单

- ✗ 在 `release/cloud` 直接 commit
- ✗ 从 `main` 切 hotfix 分支
- ✗ 把 `main` 反向合进 `release/cloud`（P3 前）
- ✗ 超过 24h 不前合
- ✗ 无 tag 部署
- ✗ 用 `git push --force` 修历史
- ✗ 用"测试没跑但应该没问题"代替验证

---

## 七、验收

| 项 | 通过条件 |
|---|---|
| 分支来源 | hotfix 分支的父提交是 `release/cloud` |
| 改动范围 | ≤5 文件，且不触碰契约 |
| 部署 | 有 tag，`/health` 返回 `runtime=legacy` |
| 前合 | `merge-base --is-ancestor` 通过；`main..release/cloud` 为空 |
| 越界 | diff 只含白名单 |
| 记录 | 台账 + 认知各一条 |
