---
name: cycle-assessment-provider
description: "校验已评审的 6T 周期结论源并原子发布 cycle_assessment.v1；源缺失、过期或非法时发布显式 unavailable envelope（gate_status=unavailable、martin_open_allowed=null、生产者 reason_codes 透传）。组件不生成牛熊顶底结论，不 import V15/6T 内部模块，仅供 systemd timer 或运维 CLI 使用。"
version: 0.1.0
---

# cycle-assessment-provider

## 定位

独立的 59 域通用组件，是 `cycle_assessment_source.v1`（人工/研究评审源）到
`cycle_assessment.v1`（发布契约）之间的**校验与发布器**：

- 只做 schema、时间、高低点关系、时间戳、布尔门禁、TTL 校验；
- 不生成、不猜测牛熊结论；
- 源缺失 / 过期 / 非法时写 **unavailable envelope**，消费端据此回退内置评估器；
- V15 只读取发布出的 JSON，不与本组件代码互相 import。

契约文件：

- [`../contracts/cycle_assessment_source.v1.json`](../contracts/cycle_assessment_source.v1.json)
- [`../contracts/cycle_assessment.v1.json`](../contracts/cycle_assessment.v1.json)
- 样例：[`../examples/cycle_assessment_source.example.json`](../examples/cycle_assessment_source.example.json)

## CLI

仅依赖 Python 标准库，可使用云端 `/home/luke/venv-trading/bin/python` 或系统 Python 3.12。

```bash
python3 skill/scripts/cycle_assessment_publisher.py \
  [--source PATH] [--output PATH] \
  [--asset-classes crypto] \
  [--ttl-hours-override HOURS] \
  [--check-only]
```

路径解析优先级：命令行参数 > 环境变量 > 当前用户家目录默认值。

| 参数 / 变量 | 默认值 |
|---|---|
| `--source` / `CYCLE_SOURCE_FILE` | `~/.dreambuddy/cycle-assessment/source/crypto_cycle_source.json` |
| `--output` / `CYCLE_OUTPUT_FILE` | `~/dreambuddy/14-V15经典马丁策略/data/cycle_assessment.json` |
| `--asset-classes` | `crypto`（逗号分隔；源自带 `asset_classes` 时以源为准） |
| `--ttl-hours-override` | 无；源 `ttl_hours` 缺省为 72 |
| `--check-only` | 只评估并打印 envelope，不创建目录、不写文件 |

正常发布（包括发布 unavailable envelope）退出码为 `0`；参数错误或输出目录不可写时
进程非零退出，由 systemd 记录失败。`--check-only` 是完整运行的干跑，源不可用时
仍打印 `gate_status=unavailable` 的 envelope，退出码为 `0`。

## 原因码

主分类：

- `CYCLE_SOURCE_MISSING`（细节：`CYCLE_SOURCE_FILE_NOT_FOUND` / `CYCLE_SOURCE_UNREADABLE`）
- `CYCLE_SOURCE_EXPIRED`（细节：`CYCLE_SOURCE_TTL_EXPIRED`）
- `CYCLE_SOURCE_INVALID`（细节：`..._SCHEMA/_TIME/_BOOL/_HIGH_LOW/_TS/_ASSET_CLASSES/...`、
  JSON 解析错误为 `CYCLE_SOURCE_INVALID_JSON`）

合法源的 `reason_codes` 取 `gate_reason`；未提供时按门禁为
`CYCLE_GATE_ALLOWED` / `CYCLE_GATE_BLOCKED`。

## 发布产物口径

- 合法：`gate_status` 为 `allowed`/`blocked`，保留源 `generated_at_ms` 作为
  `generated_at_ms` 与 `assessment_as_of_ms`，`valid_until_ms=评估时间+ttl_hours`。
- unavailable：`generated_at_ms` 为发布器当前时间，`assessment_as_of_ms=null`，
  `valid_until_ms=当前+1h`，`ttl_hours=1`，`martin_open_allowed=null`，
  `covered_asset_classes` 取 `--asset-classes`（默认 `["crypto"]`），
  不保留任何点位/阶段结论。
- 写盘：同目录临时文件 + `os.replace`，自动创建父目录，权限 `0644`。

## timer 安装（云端）

```bash
sudo bash deploy/install_cycle_provider_timer.sh
```

安装 `dreambuddy-cycle-assessment-provider.service/.timer`：每日 `00:40 UTC`、
`Persistent=true`、`RandomizedDelaySec=3min`、`User=luke`，
可选加载 `/home/luke/.v15-trader.env`，幂等执行 `daemon-reload` 与
`enable --now`，并在安装后立即发布一次。

仅安装 timer 且没有真实评审源时，产物始终是 unavailable；这不代表 6T 已给出牛熊判断
（SPEC §7.4）。
