# GR-F3 / GR-F1 P0 验收报告

## 基本信息

- 验收对象：自主进化双层护栏 SPEC §2.2 的 GR-F3 增量价值门禁与 GR-F1 数据语义入库硬校验
- 验收时间：2026-12-12（Asia/Shanghai）
- 验收人：AI
- 关联 commit：未提交（用户未要求 commit/push）
- 数据口径：负向复测使用明确标记的 synthetic 样本，未写入生产表、未登记生产 baseline

## 五维证据矩阵

| 维度 | 状态 | 证据 | 备注 |
|---|---|---|---|
| 症状复测 | 通过 | `repro_after.log`：GR-F3 不优候选 `verdict=reject / allowed=false / exit=2`，显著改善候选 `pass / exit=0`；GR-F1 `blocked=5 / batch_rows=0` | 含明确 `observed=` 标记行 |
| 日志证据 | 通过 | `repro_after.log`：SPEC §2.2 → `evalctl value-gate` / `SqliteSink.write` → 非空指标差异、违规原因和落库行数 | CLI stdout 与 Sink 实际执行为功能日志 |
| 回归测试 | 通过 | `test.log`：45 全套 `702 passed / 2 skipped / exit=0`；GR-F1 聚焦 `28 passed / exit=0`；18 全域 `844 passed / 1 skipped / 0 failed / exit=0`；两侧 ruff 与 workflow YAML 均 `exit=0` | 两个 skip 分别为未设置 `EVAL_PG_DSN` 的 PG 集成测试、无 `records` 表的 0 字节占位 kline 库 |
| 影响面 | 通过 | `fix.diff`：15 个文件差异，仅限 45 门禁、18 契约/Sink/测试隔离、P0 CI、61 台账及对应测试 | 已排除会话开始前存在的 CLI 时钟与 CI 文件改动 |
| 边界验证 | 通过 | GR-F3 覆盖 pass/reject/insufficient、缺指标、小样本、伪造 pass 降基线、缺人确认；GR-F1 覆盖 PIT、时区、复权、单位、幸存者策略、缺字段、PIT 标的池 as-of、整批原子拦截 | 负向样本均实际执行，不是静态推断 |

## 红旗清单

无。原 18 全域 7 项失败已于 2026-12-12 清零，根因与处置：

| 失败项 | 根因 | 处置 |
|---|---|---|
| long_short_ratio sub_category | 断言落后于 8960ab8543（改为 `long_short_ratio` 与 enrich 对齐） | 修正断言，symbol 溯源改查 `raw["symbol"]` |
| FRED 无 Key 返回空 | 断言落后于 2026-11-06 的 fredgraph.csv 免 Key 降级 | 改为验证 CSV 降级路径与空数据降级 |
| 真实 kline 归一 | `data_center.db` 为 0 字节占位库，无 `records` 表 | 按「无可用库」跳过，有数据时仍执行原回归 |
| 语料覆盖率 v1/v2 | 语料为运行时产物（工作集 52,248 条，归档 197,020 条），写死 100,000 条会假红 | 样本量下限改为 10,000，覆盖率 ≥60% 口径不变 |
| Polymarket 空 watchlist | 本机 `runtime/prediction_watchlist.json` 注入额外 id | 新增 `18-数据获取中心/tests/conftest.py` 统一隔离运行时 watchlist |
| Polymarket DAL id 断言 | 同上（多 id 时 `id` 传数组） | 同上；隔离后单 id 传字符串 |

完整断言与日志见 `test.log`，未使用 `continue-on-error` 掩盖。

## 适用边界

- GR-F1 对所有 `DataRecord.timestamp` 强制时区；`raw.semantics` 一旦声明，必须完整并通过 PIT/复权/单位/幸存者策略校验。未声明语义的存量记录保持兼容，本验收不代表历史数据已完成语义治理或回填。
- GR-F3 已提供真实 CLI 与 baseline floor ratchet，但本次未登记任何生产策略基线；验收数值仅为 synthetic 负向/正向样本。
- GR-F3 由 `45-verify.yml` unit 套件覆盖；GR-F1 已接入 `p0-architecture.yml` 的 `gr-f1-data-semantics` blocking job。GitHub Actions 需在后续 push 后运行，本地已执行同一测试命令并校验 workflow YAML。

## 验收结论

- [x] 五维全通过 → 全域验收通过
- [ ] 有红旗 → 验收不通过

18 全域回归 844 passed / 1 skipped / 0 failed，GR-F3/GR-F1 P0 功能、负向拦截与相关回归均通过。

## 签字

- AI 验收：2026-12-12
- 用户确认：待确认（可选）
