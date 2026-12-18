# metrics/ · 护栏体系进化指标采集

> 量化《五层工程护栏体系》的单一目标：**prose ↓ / machine ↑**——prose 约束条数下降、可机器判定规则条数上升。
> 所有数字由 [`collect.py`](./collect.py) 程序实时采集，**无硬编码**，禁止臆造。

## 运行

```bash
make metrics                      # 全量采集，刷新 baseline_report.md
python3 metrics/collect.py        # 同上
python3 metrics/collect.py --check # make check 调用：只校验配置可解析，不写报告（exit 0）
```

## 采集口径（诚实标注）

| 指标 | 数据源 | 方法 | 性质 |
|---|---|---|---|
| 机器规则 active/draft/total | [`../GUARDRAIL_REGISTRY.md`](../GUARDRAIL_REGISTRY.md) | 解析 Markdown 台账表，按状态列计数（剥反引号防列错位） | 精确 |
| 原生 AST 规则模块/单测 | [`../rules/`](../rules/) | 数 `*.py` 与 `test_*.py` 中 `test_` 函数 | 精确 |
| ratchet 地板 | [`../ratchet/baselines.yaml`](../ratchet/baselines.yaml) | `yaml.safe_load` | 精确 |
| boundary 规则 | [`../boundary/boundaries.yaml`](../boundary/boundaries.yaml) | `yaml.safe_load` | 精确 |
| prose 约束行数 | 根 `CLAUDE.md` | 命中 {必须,禁止,不得,上限,下限,阈值} 的行数 | **代理指标**（非精确规则数） |
| B-003 存量违规 | 全仓 | 用 `rules/no_sys_path_insert.py` AST 实扫，扣 noqa 豁免 | 精确（AST 调用计数） |
| CI workflow | `.github/workflows/*.yml` | 文件数 + 含护栏关键词的文件数 | 精确 |
| SES 裁决拦截率（GR-F4） | `~/.local/share/oka-runtime/state/reverse/ses/eval_store.json` | reports 裁决分布，拦截=非 PASS（BLOCK+INCONCLUSIVE+OTHER） | 精确（运行态快照；文件缺失标 unavailable，fail-open） |
| 账本返工率（GR-F4） | `~/.local/share/oka-runtime/state/progress_ledger.json` | (rejected+blocked)/backlog 总数 + attempt 累计 | **代理指标**（状态占比≠精确返工次数；缺失标 unavailable） |
| 白名单递减（GR-F4/D2） | [`../rules/sys_path_whitelist.tsv`](../rules/sys_path_whitelist.tsv) | 非注释数据行数快照，只减不增，趋势靠历史报告对比 | 精确（当前值快照） |

## 产物

- [`baseline_report.md`](./baseline_report.md)：每次采集覆盖，作为趋势序列的数据点。首次生成即第一个数据点。

## 设计约束

- `--check` 模式**不跑全仓 AST 扫描**（~21s），只校验配置可解析，供 `make check` 快速通过。
- 默认模式才做全量采集（含 AST 实扫），用于刷新报告与趋势记录。
- 报告内每个数字都标注口径与来源；代理指标显式声明，不作 KPI 考核。
