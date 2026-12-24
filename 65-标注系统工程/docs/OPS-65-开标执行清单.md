# OPS-65 开标执行清单

> 用途：真实开标（1,500 条）的操作手册。平台侧已完成，本文只列「按顺序做什么、做到什么算过」。
> 依据：`REVIEW-65-收工评审` 的放行条件；`GUIDE-65` 是标注员视角，本文是组织者视角。

---

## 0. 一页速查

```bash
cd /Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/65-标注系统工程

# 1) 生成 token（只需一次；换人换 token）
python3 - <<'EOF'
import json, secrets
from pathlib import Path
Path("runtime/annotators.json").write_text(json.dumps({
    "annotators": {n: secrets.token_hex(16) for n in ("A","B","C","D")},
    "arbiters":  {"C": secrets.token_hex(16)},
}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
EOF

# 2) 启动（真实开标必须带 --auth）
python3 scripts/annotate.py serve --port 8098 --auth runtime/annotators.json

# 3) 自检（见 §3，四项全过才能开标）

# 4) 标注 → 仲裁 → 导出
python3 scripts/annotate.py audit
python3 scripts/annotate.py export --out runtime/export
```

---

## 1. token 准备

- **文件位置**：`runtime/annotators.json`（`runtime/` 已在 `.gitignore`，**不会入库**）
- **格式**：`{"annotators": {"姓名": "token"}, "arbiters": {"仲裁人": "token"}}`
- **纪律**：
  - token 只发给本人，不要贴群聊；泄露即重新生成该人的 token（不影响他人与其他数据）
  - 换人使用同一台电脑时，**必须清浏览器 localStorage**（`db65-token` / `db65-arb-token`），否则记录会记到上一个人名下 → α 失真
  - 标注人名建议用真实姓名缩写（A/B/C/D 也行），便于事后追责

## 2. 启动

```bash
python3 scripts/annotate.py serve --port 8098 --auth runtime/annotators.json
```

- 缺 `--auth` 时启动日志会明确提示「鉴权: 关闭（开发模式，勿用于真实开标）」
- auth 文件不存在 → 直接 exit 2，不会静默降级
- 不要用 `--host 0.0.0.0` 对外暴露；本工具定位是内网/本机

## 3. 开标前自检（四项）

| # | 检查 | 期望 |
|---|---|---|
| 1 | `curl -s localhost:8098/api/health` | `"auth_required": true` |
| 2 | 空 body 无 token POST | **401**（不是 422） |
| 3 | 错误 token POST | 401 |
| 4 | 正确 token + 完整 body POST | 200，且 `label_source` 未被 suggestion 改写 |

第 2 项最容易出问题：鉴权若晚于请求体校验，会先返回 422，把「没给 token」误报成「参数错误」。

## 4. 任务分配与切分

- `annotate.py gen` 配对：A↔B、C↔D（双盲），单条任务至少 2 人
- 任务只从 **train 桶**抽取（`G-leak` 硬门禁）；dev/test 不产生标注任务
- 1,500 条按 A/B 各 1,500 次标注量估算工时，分批开（建议每批 200 条，跑完就 `audit` 看 α 走势）

## 5. dev / test 纪律（硬规则）

| 规则 | 说明 | 违反后果 |
|---|---|---|
| ① prompt 调优**只准**用 `dev` 桶 | `sampler.split_events()` 产出的 `dev`，与 test 间隔 ≥48h | 调完再报 test = 泄漏，报告无效 |
| ② `test` 只用于**最终**评测报告 | 同一批 test 不得反复看了改、改了看 | F1 虚高，上线后回落到真实水平 |
| ③ 快照冻结后不修订 | `export()` 的 `snapshot_hash` 变化即视为新数据集，须重跑基线 | 新旧混比，结论不可比 |

实操：调 prompt 时用 `--split dev` 造 gold；报结果时用 `--split test`，两者 gold 文件不要混。

## 6. 开标中监控（四条红线）

| 指标 | 红线 | 处置 |
|---|---|---|
| `audit` 的 overall α | < 0.67 | **停止开标**，先补标注指南/做校准（拿 20 条一起标，对齐口径） |
| 某标注员 `off_rate` | > 30% | 单独复核该人的 20 条，判断是理解偏差还是敷衍 |
| `manifest.warnings` 命中敏感信息 | 任一 | 抽检命中样本，决定是否脱敏后再导出 |
| 前端频繁 422 | 出现 | 多半是理由没填满/超 120 字，检查前端提示是否可见 |

α 用 ordinal 口径看 `importance`，不要用 nominal 数值横向对比历史（`alpha_metric` 会写 mixed/nominal/ordinal）。

## 7. 收工

```bash
python3 scripts/annotate.py audit          # 四条门禁 + 长尾标记
python3 scripts/annotate.py export --out runtime/export
```

导出后确认四个产物同批齐全：

| 产物 | 关键检查 |
|---|---|
| `gold-*.jsonl` | 每条都有 `rationale` 三键 |
| `sft-*.jsonl` | 条数 = gold 条数；assistant 是合法 JSON |
| `manifest-*.json` | 过 `label_manifest.v1` 契约；含 `alpha_metric` / `kappa` |
| `DATASET-*.md` | 7 节齐全，含「已知偏差」「不可用于」 |

门禁未过时 `exit=3`：**manifest 会写出、gold 不写**——这是预期行为，不是故障，先看 checks 哪条没过（通常是 G-quota 样本不足）。

## 8. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 打开页面右下角无 token 输入框 | 服务端未启用鉴权 | 启动加 `--auth` |
| 提交报 401 | token 未填或不是本人的 | 重新填 token，别借用他人 |
| 提交报 403 | 拿了别人的 token 提交 | 换成自己的 token |
| 提交报 422 | 理由未填/超 120 字/标签未选全 | 见 GUIDE §6 |
| 仲裁报 409 | 任务还是 pending（未标） | 先完成双标再仲裁 |
| 列表只显示 100 条 | 正常分页 | 点「加载更多」 |
