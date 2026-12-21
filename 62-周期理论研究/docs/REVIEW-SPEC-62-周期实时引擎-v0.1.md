# 评审：SPEC-62-周期实时引擎 v0.1（含三图）

> 评审对象：`62-周期理论研究/SPEC-62-周期实时引擎-v0.1.md`（v0.1，2026-12-21）
> 配套三图：`docs/DESIGN-62-cycle-realtime-arch.md`、`docs/DESIGN-62-cycle-realtime-data.md`、`docs/DESIGN-62-cycle-realtime-frontend.html`
> 评审日期：2026-12-21　评审立场：Devil's Advocate（独立评审，只出结论，不改 SPEC）
> 评审输入含既存事实核对：`40/scripts/p1b_theory_cycle.py`、`40/theory_cycle.json`、`40/cycle_forecast.json`、`40/scripts/cycle_forecast.py`、`SPEC-62-周期预测引擎-v0.1.md`（v0.2 冻结）、`40/config/theory_cycle_params.json`、`62/theory_contract.v1.json`、`3.1/src/lib/cycle-data.ts`、`3.1/src/lib/cycle-window.ts`、`3.1/src/components/features/cycle/CycleWorkspace.tsx`、`19/data/dreambuddy_core.db`（只读查询）

## 结论

**P0 未清零，禁止进入 Plan。**

SPEC 的「不新增理论结论、只把相位改成可被推翻的状态机」这一立论成立，方法选型（MODWT 优于 DWT/FFT）与伪 vintage 的诚实披露也成立。但当前版本存在 7 条 P0：其中 3 条是**在动笔前就应当被算术否掉**的（`2^J` 与样本量、扩展窗口长度、`guard` 取值），2 条是**与已冻结且已上线的 `cycle_forecast.v1` 窗口 SOT 直接冲突**，2 条是**门槛与 AC 自相矛盾**（红线断言恒失败、回测门槛激励反向）。这些不是打磨问题，属于「结果会错 / 不可复现 / 契约冲突 / 红线不可机器校验」。

---

## 问题清单

### P0（阻断：结果错误 / 前视 / 不可复现 / 与冻结契约冲突 / 红线不可机检）

| 编号 | 标题 | 证据 | 影响 | 可执行修法 |
|---|---|---|---|---|
| P0-1 | 与已冻结且已上线的 `cycle_forecast.v1`「窗口唯一事实源」直接冲突；被本 SPEC 判定为缺陷的 D1 仍留在 SOT 一侧 | ①`SPEC-62-周期预测引擎-v0.1.md` §3.4（L154-164）：「`cycle_forecast.windows` 是窗口的**唯一事实源**」；②同文件 E-AC15（L488）：「窗口 `from/to/status` 只来自 `cycle_forecast.windows`」；③该约束**已在代码层落地**：`3.1/src/lib/cycle-window.ts:2`「来源：40 cycle_forecast.windows（唯一 SOT）」、`40/scripts/cycle_forecast.py:14`「窗口 SOT 在 cycle_forecast.windows（E-AC15）」；④`40/cycle_forecast.json#windows[3]`：`W-KITCHIN-DUR 2028-03→2031-01 status=scheduled`（正是本 SPEC D1 判定的错锚）；⑤本 SPEC L55 声明「不改 `cycle_forecast.v1`…前端新增独立模块消费 `/api/cycle/realtime`」 | 同一页面将并存两条互相否定的基钦窗口（forecast：2028-03→2031-01；realtime：锚 2024-09 的另一区间），且**错的那条是被法定的唯一事实源**。这不是「两套结论可并列」，而是 SOT 被绕开；下游（`cycle-window.ts`、总览时间轴）会继续按错锚渲染 | 二选一落地：**(A)** 实时层窗口降为 `cycle_forecast.windows[].duration_window` 的**上游输入**，`cycle_forecast` 升 `v1.1`（只增字段 `source_kind=realtime_vintage`）并由 forecast 统一出口，前端仍只读 forecast；**(B)** 实时层保留独立窗口但契约里必须带 `supersedes: "cycle_forecast:W-KITCHIN-DUR"` 与 `supersede_reason: "anchor_defect"`，同时把 forecast 那条标 `status="superseded"`。不允许「并列且互不引用」 |
| P0-2 | `next_turn_window` 双法交叉量纲混用；契约无日历字段 → 前端「零重算」不可能；图内示例自证不自洽 | ①本 SPEC §3.3（L143-147）：法1 =「历史上同层同相位的**持续期**分布 → p25/p50/p75」，法2 =「剩余 = T(t)×(1−已走过相位/360°)」（**剩余月**），合并式 `p25=min(法1.p25, 法2×0.75)` 直接比较两种量纲；②§4.1（L201）`next_turn_window` 仅 `{p25,p50,p75,anchor,method}`，无 `from_month/to_month`；③`DESIGN-62-cycle-realtime-data.md` §2 单位表（L87）：「`p25/p50/p75` 单位 月，**距 `as_of_month` 的剩余月**；前端 画区间条，**不做日期加减**」；④前端图 M0-5（L143-148）却渲染出「2027-03 ～ 2028-02」，并把 `p25/p50/p75 = 18/27/40 月`；从 `as_of=2026-12` 加 18 月应为 2028-06、加 40 月应为 2030-04，而 2027-03/2028-02 只对应 +3/+14 月；⑤其次，`p25` 若按「距 as_of 剩余月」定义，与 `anchor` 必须等于 `phase_since`（L201）互斥（锚在相位起点，数值却在算距今天的月数），`elapsed_months` 未参与任何公式 | 该字段是整份产物唯一的「由近及远」出口（roadmap S1 必含它、前端区间条、回测 `coverage` 全依赖），量纲错了则 coverage 指标也在错的东西上打分。按 `min(25, 21×0.75)=15.75` 与 `max(28, 21×1.25)=28` 复算，SPEC 给的示例 18/40 无法由公式推出 → 不可复现 | 冻结一个语义并写进 schema：**(A)** 全部换成「距 `phase_since` 的总持续期月」并在契约内同步输出 `from_month/to_month`（引擎算，前端只渲染）；**(B)** 全部换成「距 `as_of_month` 的剩余月」并把法1 改为 `法1 − elapsed_months`、`anchor` 字段改名 `elapsed_anchor=phase_since`。二者都必须：`p25 ≤ p50 ≤ p75` 单测、`from_month = as_of + p25` 与 `p25` 的月差自洽单测（误差 0）、并重写三图示例值使其可由公式复算 |
| P0-3 | MODWT 的 `J` / `2^J` / 扩展窗口三条算术与实库样本量直接冲突：库兹涅茨层恒降级，三层窗口规则全部不可满足；且层选择与声明通带不覆盖 | ①`J = ceil(log2(通带上沿观测数)) + 1`（L103）；§2.4 硬规则「任何层若 `n < 2^(J)` 直接降级 `degraded:insufficient_n`」（L92）。库兹涅茨通带上沿 300 月（L72）→ `log2(300)=8.23 → ceil 9 → J=10 → 需 n≥1024`；实库 `HOUST` **唯一月份 816**（只读查询，`distinct month=816`, 1959-01→2026-12）→ **库兹涅茨永远 `insufficient_n`**，与 §〇 L30（给出 `amp_z=0.41`/9.4 年）、§3.2 L135、前端 M0-3 展示库兹涅茨相位/区间条全部矛盾；②扩展窗口 `max(8 × 通带上沿, 240 月)`（L124）：基钦需 `8×60=480 月 > 419`、朱格拉需 `8×44=352 季 > 320`、库兹涅茨需 `8×300=2400 月 > 816`——**三层全部不可满足**，且「观测数」与「月」在同一 `max()` 里混用；③层选择与通带不覆盖：库兹涅茨声明 180–300 月，但冒烟用的是 D7=128–256 月（L30），D7 下沿 128 < 180；同一行报出「瞬时周期 9.4 年 = 113 月」，**落在所声明通带 [180,300] 之外**，自证带通与相位不自洽；④表 2.1 的 `n` 列是**行数不是唯一月数**（实测：`RSAFS` 653 行/420 月、`GPDI` 553 行/320 季、`INDPRO` 2175 行/1296 月），而 `2^J` 判定按 `n` 走 | 库兹涅茨层在任何数据下都会 `phase=null`，§4.2 的 S3 段、前端 M0-3 与 M0-5 库兹涅茨行全部为空实现；窗口规则不可满足意味着「滚动窗重估」在实现层只能偷偷改成全样本（即回到 D2 的前视缺陷） | 三处都要改成「可满足且自洽」的写法：①`J = ceil(log2(通带上沿 / 步长))` 并用 **PyWavelets 的 `wavedec` 电平上限 `floor(log2(n))`** 做钳位，判定改为 `n ≥ 2^(J_used)` 且 `J_used = min(J, floor(log2 n)) - 1`（留一级余量），同时把「样本不足」的阈值在 params 冻结并在 S-AC 里给出具体数字（基钦/朱格拉/库兹涅茨各自的最小 n）；②窗口改为 `window = min(可用样本, max(4×通带上沿观测数, 240 个观测))` 并输出 `window_obs`/`window_truncated=true`；③库兹涅茨要么改用 D8（256–512 月）并声明口径漂移，要么放弃二进带通（见开放问题 Q3）；④表 2.1 增 `n_obs`（唯一月/季数）列，与行数并列 |
| P0-4 | `guard = min(2^J, 48)` 使「confirmed 拐点」在所有层不可达；`guard` 单位在观测与月之间混用 | ①L125：「`guard = min(2^J, 48)` 个观测，`guard` 内**不允许产生 confirmed 拐点**」；②基钦 `2^J=128` → `guard=48 月`，而基钦通带上沿 60 月 → 末端 80% 的周期长度内禁止确认；现有 `phase_since=2024-09`（距 2026-12 仅 27 月，`theory_cycle.json:3352-3353`）永远落在 guard 内 → 基钦永不 `confirmed`，与前端 M0-1/M0-5 的 `confirmed` 徽标、S-AC10（「未过门槛才不得 confirmed」）冲突；③朱格拉为季频，`guard=48 季 = 12 年` > 通带上沿 11 年 → 整个周期长度都在禁区；④S-AC7「guard 内不产生 confirmed 拐点」在此参数下变成恒真断言（构造任何末端用例都通过），失去判别力；⑤§4 示例 `quality.guard_months=32`（L184）与 §3.1 算出的 48 不符，`32=2^5` 找不到对应层 | 「实时」的核心卖点是当期状态，而 guard 把所有当期状态都压成 provisional；或者实现者为通过 S-AC 而把 guard 调小，等于参数寻优回流（违反 L127） | guard 用「周期长度比例」定义并与观测数解耦：`guard_obs = ceil(0.25 × 通带上沿观测数)`（基钦 15 月、朱格拉 11 季、库兹涅茨 75 月），并在产物输出 `guard_obs` + `guard_unit="obs"` + `guard_months`（按 `ppy` 折算）三个字段；S-AC7 改为「构造末端 1 个观测的单边下行，断言最后 confirmed 拐点 ≤ n−1−guard_obs，且**同时断言 guard 外存在至少 1 个 confirmed**（防空转）」 |
| P0-5 | 实库存在「ingest-date 幽灵月」与「缺月」，与 §3.1①「不做插值，只在观测点更新」直接冲突：MODWT 的等间隔前提被破坏，且幽灵月在后续运行中会变成真实历史 | 只读查询 `mm_metrics`（2026-12-21）：`BUSINV` 419 个唯一月、跨度 420 月（**2026-11 缺失**），末行 `timestamp=2026-12-20`、值 `2898604.0` 与 `2026-10-01` **完全相同**；`ISRATIO` 同型（末行 `2026-12-20` 值 1.33 = `2026-10` 值）；`RSAFS` 末行 `2026-12-20` 值 748738 = `2026-11` 值 748738；`HOUST` 末行 `2026-12-20` 值 1191 = `2026-11` 值；`GPDI` 320 个唯一季、**2026-10 缺失**，末行 `2026-12-18` 值 `6162.589` = `2026-07` 值 | ①`np.asarray([series[k] for k in sorted(keys)])` 把相邻键当相邻样本（p1b 就是这么写的，`p1b_theory_cycle.py:157-170`），缺一个月会让其后全部样本位序错位一格 → `level↔period` 换算与 `guard` 计数整体漂移；②幽灵月今天被 `release_lag` 挡住（cutoff=2026-10），但**下一次 ingest 之后**它会被当成真实的 2026-12 观测进入所有历史与所有回测 vintage（值却是 2026-10 的），即污染是延迟发生的；③SPEC 只写「不插值」，没有「缺月怎么办」的规则 → 实现者只能临时决定（LOCF/丢弃/报错），不可复现 | §3.1① 改成显式规则：采集侧先做「参考月规范化」——按 `mm_metrics` 同一序列的**参考月键**（当年首日）判定有效观测，凡 `timestamp.day > 3` 且值等于前一参考月的行判为 `ingest_duplicate` 剔除，缺月按 `month_key` 补位并标 `gap=true`（**不插值、不参与带通**，只在跨 gap 的窗口上禁用 `confirmed`）；产物增 `quality.gaps[] = [{series, month}]` 与 `quality.ingest_duplicates[]`；并在 V2 前加一条前置任务「云端幂等修正 5 条序列的幽灵月」（走 `INSERT OR REPLACE`，写前 `.backup`） |
| P0-6 | 回测可自欺：无留出期、无真 vintage 情形下仍允许 `status=passed → confirmed`；两根柱子是自参照，`turn_lead_median ≥ 1` 激励方向反了 | ①§5.3（L260-264）自认 oracle 同源、`turn_recall` 会高估，但缓解措施只有「门槛按 0.5 而非 0.8」——这是降低标准而不是消除偏差；②§5.2 只对基钦给外部标签（NBER），**朱格拉/库兹涅茨无任何外部标签**，其 `turn_recall≥0.50` 完全自参照；③§5.2（L251）「提前量 `turn_lead_median` = 确认月 − 事后拐点月，门槛 **≥1**」：确认越晚数值越大，即「越滞后越容易过」；④回测区间 `2000-01..2026-06`（L183/§5.4）覆盖全部样本；而 §〇 冒烟实测（L28-32）已用同一批数据选定 D5/D7、`guard`、9.4 年、16–66 月敏感性 → 参数是在「将用于评估的同一数据」上挑的，全文没有任何 holdout；⑤`monotonic_p` 未指定标的价格序列 | 一个「越晚确认越合格」的门槛 + 无 holdout + 自参照标签，三者叠加后 `backtest.status=passed` 不构成任何证据；而 S-AC10 允许 `passed → confirmed` 上屏 | ①门槛改上界：`confirm_lag_median ≤ ceil(通带上沿/4)`（并改名 `confirm_lag_months`，删掉「提前量」措辞）；②§5 拆两段口径：`in_sample(2000-01..2014-12)` 用于定参，`holdout(2015-01..2026-06)` **只允许评估一次**，产物分别输出 `backtest.in_sample` 与 `backtest.holdout`，`status` 只由 holdout 决定；③朱格拉/库兹涅茨补外部标签（OECD CLI 转折点 / NBER 制造业转折，或明确标 `label_source="self"` 并禁止该层升 confirmed）；④`monotonic_p` 在 params 里写死标的（如 `SP500`）与视界集合，并做 FDR 校正（4 相位 × 3 视界 = 12 组） |
| P0-7 | 红线 AC 不可机检/自相矛盾；`state` 枚举不完备；回测门禁字段双源 | ①S-AC2（L322）+§八.1（L307）断言「`next_turn` grep = 0」，但 §4.1 的字段名是 **`next_turn_window`**（L201），§5.2、§4.2、S-AC11 均出现该串 → 该断言**恒失败**；②§八.1 还要求「`direction` 恒 `null`」，但 15 条 S-AC 中**没有任何一条断言 `direction==null`**；同样无 `counts_weight==false` 断言（§3.4/§4.1 都要求）；③`state` 枚举只 `confirmed/provisional/stale`（L202），而 `DESIGN-data` §3（L96）要求「DAL 不可读 → 全层 `degraded:dal_unavailable`，`mode=degraded`」，此时 `state` 取什么值未定义；`phase=null` 与三值枚举的组合无定义（S-AC1 允许四层全 `null`，但前端要按 `state` 上徽标）；④`capability.backtest.status`（L175）与顶层 `backtest.status`（L183）两处 status，S-AC10「未过门槛 → `state` 不得为 `confirmed`」未指明读哪一处；⑤`mode` 字段在示例中为 `"live"`，`DESIGN-data` 用 `mode=degraded`，无枚举定义 | 红线断言一条恒红、两条缺失 → 「不可机器校验的红线等于没有红线」；`state` 与 `mode` 的组合矩阵缺失会让前端在降级时被迫自行推断（违反「零重算」），并在两处 status 之间出现「一边 failed 一边 passed」的不可判定态 | ①禁词表与字段名分离：禁词改成正则 `point_date\|target_price\|expected_return` + `next_turn(?!_window)`，并把 `next_turn_window` 重命名为 `turn_window`（最干净）；②补三条 AC：`direction` 全层 null、`counts_weight` 全层 false、`42/43/6-TRADING` 引用计数 = 0；③`state` 扩为 `confirmed/provisional/stale/unavailable`，并新增 `state_matrix` 字段或在 spec 内给「`phase=null × degraded原因`」到 `state` 的映射表（单向函数，可单测）；④删掉 `capability.backtest`，只留顶层 `backtest.status`（唯一门禁源），`capability.backtest` 改为 `available` ／ `missing` 表示能力而非结论；⑤`mode ∈ {live, degraded, backtest}` 写进 schema |

### P1（明显缺陷，不单独阻断但必须修）

| 编号 | 标题 | 证据 | 影响 | 可执行修法 |
|---|---|---|---|---|
| P1-1 | Hilbert 端点失真与相位翻转点都未被 gate，而这两处正是唯一被上屏的读数 | §3.1④（L105）「Hilbert 解析信号 → φ(t)/A(t)/T(t)」然后直接进 §4.1 `phase_angle_deg`/`period_est_months`（L197-199）；`guard`（L125）只约束「产生 confirmed **拐点**」，未约束 φ/T 的取值；§4.1 只写「瞬时周期，中位 24 期平滑」，对 `dφ/dt→0`/变号（`T→±∞` 或负周期）无 clamp、无 `valid` 标志、无单测。Hilbert 变换在序列两端各需剔除约一个通带周期才稳定，而实时层读的恰是最后一个点 | 上屏的「相位角 36°」「瞬时周期 64.4 月」是全序列中最不可靠的两个数；且翻转点附近正是需要给窗口的时刻，`法2 残余相位`直接建在 `T(t)` 上 | φ/T 取「末端剔 `guard_phase = ceil(通带上沿)` 个观测后的最后一次可用值」并对 φ 做 `circular mean(k=3)`；`T` 钳位到 `[通带下沿, 通带上沿]`，越界置 `period_valid=false` 且 `state≤provisional`；产物输出 `phase_edge_trim_obs`；单测：合成 `sin(2πt/60)+0.3·noise` 断言 `period_est≈60±5` 且端点与中段差 ≤10% |
| P1-2 | `db4 / sym8 相位差 > 30°` 不能作为稳定性判据：两者存在系统性群延迟偏置，SPEC 未预注册也未剔除 | L126：「两小波相位差 > 30° 或拐点月差 > 2 → provisional + `wavelet_conflict`」。db4（长度 8、非对称）与 sym8（长度 16、近似线性相位）的群延迟不同，相位差含**常量偏置**分量 | 阈值要么恒触发（全线 provisional，等于没有 confirmed）要么因偏置吃掉全部裕度而对真实不稳定不敏感；且 30°/2 月两个数字没有任何标定来源，属事后拍定 | 判据改成「先减去样本内相位差的中位数，再看去偏后的**漂移**是否 > 30°」（`wavelet_conflict = max(abs(Δφ_t − median(Δφ))) > 30°`），或换成两条与群延迟无关的检验：①末端扰动 ±2 观测的 φ 漂移；②params 上 ±20% 的相位 bootstrap；阈值与标定过程写进 `cycle_realtime_params.json` |
| P1-3 | 多级细节求和把带宽拉到 4:1，打破解析信号的窄带前提 | §3.1③（L104）「带通 = 该层通带覆盖的 level 集合的细节分量求和」；冒烟里朱格拉用 **D4+D5**（前端 L160 `modwt_db4_d4+d5_hilbert`），季频下 D4=16–32 季、D5=32–64 季 → 合成带宽 **4–16 年**，而声明通带是 7–11 年；库兹涅茨同理 D7+D8 = 128–512 月 = **10.7–42.7 年**，声明 15–25 年 | Hilbert 瞬时频率要求窄带（一般 ≤2:1）；4:1 的合成信号里，φ 由能量最强的分量主导，`period_est` 不再代表「该层周期」，而是「该层里最强的那条」——这正是 9.4 年（落在 15–25 年之外）能被算出来的原因 | 每层只取**单层**（基钦 D5、朱格拉 D5、库兹涅茨 D8），或对合成信号先做一次带通外的能量占比检查（`band_energy_ratio ≥ 0.6` 才允许出 φ，否则 `weak_band`）；带宽比写进 params 并在 S-AC 里断言 `bandwidth_ratio ≤ 2` |
| P1-4 | `amplitude_z` 阈值未标定：纯正弦的期望值就是 √2，`<1` 不是「无周期能量」的自然阈 | §4.1（L198）`amplitude_z = A(t)/std(band)`，`<1 → weak_band=true`（L135）；解析信号对纯正弦有 `A=a`、`std=a/√2` → `A/std=1.414` | 阈值把「1.41 的完美正弦」与「0.99 的弱信号」划在不同侧，但两者之间没有任何统计依据；库兹涅茨 `0.41` 被读成「几乎无能量」也有同样问题（0.41 到底是 5% 分位还是 30% 分位无人知道） | 用相位随机化 surrogate 标定：对同序列做 1000 次 IAAFT，取 `A_z` 的 5% 分位作 `weak_band` 阈值并写进 params（附标定脚本与结果哈希）；或至少把阈值改成 `√2 × 0.5` 并在文档里说明依据 |
| P1-5 | 基钦到底走哪条管线没写清：§3.1 说「主线（唯一入库路径）」，§3.2 却给四象限度量判据 | §3.1（L98-108）标题「主线（**唯一入库路径**）」列出 MODWT+Hilbert+BB；§3.2（L133）基钦判据 =「库存动量 × 销售动量四象限 + ISRATIO 交叉校验 + 连续 2 月滞回」；冒烟（L28）又用 MODWT D5 给基钦 64.4 月；§4.1 每层只有一个 `phase`/`phase_since`/`period_est_months`/`method` | 「`confirmed`」对基钦是「四象限已满 2 月」还是「BB 已确认拐点」？两条管线给出不同的 `phase_since`（16–66 月区间正是四象限三跑的产物），但 `state` 只有一个。实现时必然二选一，评审无法判断哪个合规 | §3.2 改为两列：`phase`（来源 `inventory_quadrant`）与 `period_est_months`/`next_turn_window`（来源 `modwt_hilbert`），`§4.1` 增 `phase_method`/`window_method` 两个字段；`state` 分别给 `phase_state` 与 `window_state`（或 `state_reasons` 里明确属于哪一侧） |
| P1-6 | 通带选择即结论：3–5 年上沿（60 月）低于 p1b 实测均长（5.62 年=67 月），band 直接决定 `period_est` 上限 | §2.1（L67）基钦通带 3–5y（36–60 月）；`theory_cycle.json:5407-5408` `mean_cycle_years=5.62`（67 月）；`theory_cycle.json:7818-7823` nesting 违例 `5.62 vs 3.33`；`theory_contract.v1.json#nesting.ratio_meaning`「1:3:6:18」→ 期望 3.33 年 | 通带上沿 60 月保证 `period_est ≤ 60 月`，于是实时层永远报不出 p1b 实测的 67 月；若 `period_est` 落到 ~40 月，任何人都会说「嵌套违例消失了」——而这是带通造成的，不是发现。§3.4 说「violation 不因重算而消失」（L152）但没有任何断言阻止这种误读 | 预注册**双通带**（3–5y 与 4–7y）并列输出 `period_est_band[a,b]`，并把 band 敏感性写进产物；新增 S-AC：产物**不得**含 `mean_cycle_years` 字段，且 `nesting` 结论只能来自 `theory_cycle.json#nesting`（可用字段名白名单断言） |
| P1-7 | 契约缺字段：`input_fingerprint`、`mode` 枚举、`phase_confidence`、`data_lag_months`、`crosscheck.match` 枚举、`ratio_verdict` 透传，均无落点 | ①S-AC12（L332）断言 `input_fingerprint` 未变则秒退，但 §4 契约（L160-188）无该字段；②§3.4（L152）要求「`nesting.ratio_verdict=violated` 原样透传」，§4 契约里**没有任何 nesting/ratio 字段**；③`phase_confidence` 全篇未定义，而 `cycle_forecast.phases[].confidence`（forecast SPEC L105）已有同概念；④`data_lag_months` 在 forecast E-AC17 中被要求逐层透传，实时层无该字段；⑤`crosscheck.match` 示例为 `disagree_by_3m`（L182），前端示例为 `disagree_by_5m`（frontend L230），枚举未定义；⑥`period_ci_months` 注释为「法1 历史分布的 p25/p75」（L200），实为**持续期**分布而非「周期」的置信区间 | 前端要做到「零重算」必须能从产物直接拿到置信度、滞后、差异等级；缺任一就要前端推断。且 S-AC12 断言的字段不存在 → AC 与契约不同源 | 契约按 §4.1 表逐字段补齐：`input_fingerprint`（`{series: sha256(last_k_values)}` 或见 P1-8）、`mode` 枚举、`phase_confidence ∈ {high,medium,low,none}`（与 forecast 同名同义）、`data_lag_months`、`crosscheck.match ∈ {agree,disagree_by_Nm,unavailable}`（`N` 为整数，前端只渲染不计算）、再加 `nesting` 块（`ratio_verdict/consistent/violations` 只读透传）；`period_ci_months` 改名 `duration_dist_months` |
| P1-8 | `--if-new-data` 指纹只看 `MAX(timestamp)`：原地修订与幽灵行都会让它失效 | §六（L281）：「比对 `mm_metrics` 各序列 `MAX(timestamp)` 指纹」；而 18 域回填用 `INSERT OR REPLACE`（`CLAUDE.md` 长期分工口径），同 `timestamp` 覆盖值不改 `MAX`；实测中 5 条序列还存在 `timestamp` 为 ingest 时间（`2026-12-20`）的幽灵行，会**只改 `MAX` 不改信息** | 事件驱动漏掉真实修订（当日不刷新，违反「实时」）；反之幽灵行触发无意义重算。S-AC12 只断言「未变则秒退」，不覆盖「变了但值没变」与「值变了但 MAX 没变」 | 指纹改为 `{series: {max_month, n_obs, sha256(最后 24 期值)}}`，比较三元组；S-AC12 拆两条：①仅 `generated_at` 不同的重复运行不写文件；②原地改 1 个历史值必须触发重写 |
| P1-9 | 前端改动清单不完整：只写了「API + 拾取层 + 组件 + `CycleSub`」，漏了白名单与深链 | ①`3.1/src/lib/cycle-data.ts:20-37` 的 `CYCLE_ARTIFACT_FILES` 白名单不含 `cycle_realtime.json`，`readCycleArtifact`（L64-68）会直接返回 `file not in cycle artifact whitelist`；②`CycleWorkspace.tsx:64-74` 深链分支只识别 `nesting` 或 `engine`，`?sub=realtime` 会被丢弃；③`CycleWorkspace.tsx:18` 的 `CycleSub` 与 L29-34 的 `SUBS.curves`（当前 3 项）需同步；④SPEC §七（L289-292）与 §十一「明确不改」（L366）都未列这三处 | V5 阶段会卡在「API 恒 not_ready」；或改动落在「明确不改」的清单外，评审无法判定越界 | §七 与 §十一 把 `cycle-data.ts`（白名单 +1 项）、`CycleWorkspace.tsx`（`CycleSub` + 深链分支 + `SUBS.curves`）列为**必改**，并新增 S-AC：「`?sub=realtime` 深链可达且 `TABS.length===6`」 |
| P1-10 | 回测门槛区分度与可执行性：`flip_rate` 因滞回天然通过、`coverage` 与 `p25–p75` 名义冲突 | ①§3.2（L133）基钦「连续 2 月同向才切换（滞回）」+ §5.2（L253）`flip_rate ≤ 0.08`（即 ≤1 次/12 月）：带 2 月滞回的月度状态机天然满足，门槛无判别力；②§5.2（L252）`coverage ≥ 0.60`，而区间名义上是 **p25–p75 = 50%** 覆盖；要让真实命中率到 60% 只能靠 L146 的 `×0.75/×1.25` 加宽——加宽后的区间仍被前端标为「p25–p75」（frontend L139），名实不符 | 两个门槛都「看起来过了」但不证明任何事；而前端把加宽后的区间称为 p25/p75，是对不确定性的虚假呈现 | ①`flip_rate` 改「相位切换次数 / 期望切换次数（= 已过月数 / 平均相位长度）」，门槛 ≤1.5；②区间字段改名 `w25/w75`（交叉加宽后的界），原始 `p25/p75` 另存为 `dist_raw`；`coverage` 门槛按「名义 50% 区间 + 加宽系数」重算（例如要求 `w25–w75` 覆盖 ≥0.60 且 `p25–p75` 原始覆盖 ≥0.45，两者都报） |
| P1-11 | `agreement` 定义不可复现（「方向符号」对基钦四象限/康波无映射），权重也不在 params 清单内 | §3.4（L151）：「`agreement` = 四层相位『方向符号』的加权一致度（权重在 params 预注册）」；但基钦四相位（`active_restock/passive_restock/passive_destock/active_destock`，L133）与康波文献阶段（L136）都没有「方向符号」定义——p1b 用的是 `KITCHIN_QUADRANT` 0–3 排序（`p1b_theory_cycle.py:709-714`）与 `KONDRATIEFF_QUADRANT`（L708），两个映射彼此不可比；§十一 V1（L359）只写 params 预注册「带通/阈值/滞后」，未含 agreement 权重 | 「partial / score 0.62」这类输出无法被任何人复算或挑战；四层里两层没有符号，`score` 的语义是空的 | 明写映射表（沿用 p1b 的象限编号，或改成「相位进度 θ/360 ∈ [0,1) 的圆周距离」这一无量纲量做一致度），公式写进 §3.4 并给算例；agreement 权重与公式版本写进 `cycle_realtime_params.json`；新增 S-AC：给定四层 θ 与权重，`score` 可被单测复算到 1e-9 |
| P1-12 | 与认知库已确认决策漂移：产物名由 `cycle_state.json` 改为 `cycle_realtime.json`，未见用户追认 | 认知库 `VM-1797827993523-3841e21e`（B，2026-12-21 用户决策）第①条原文：「新建独立实时层产物 **cycle_state.json**，理论期 theory_cycle.json 保留只读审计、不混写」；本 SPEC L53 改为 `cycle_realtime.json`（理由成立：`p1_real_cycle.py:18` 与 `p1_ma200_anchor.py:33` 已在写 `cycle_state.json`） | 决策漂移未留痕 → 下一次 `recall` 仍会按 `cycle_state.json` 实施，直接覆盖既有前端链路（`cycle-data.ts:21` + `/api/cycle/state`） | 在 SPEC 头部决策区补一条「2026-12-21 追加决策：产物名 `cycle_state.json` → `cycle_realtime.json`，原因 = 名称已被 `p1_real_cycle.py` 占用」，并经用户确认后 `record` 覆盖旧记忆（同 tags，正文标注 supersedes id） |

### P2（打磨）

| 编号 | 标题 | 证据 | 影响 | 可执行修法 |
|---|---|---|---|---|
| P2-1 | 三份文档给出三套状态枚举 | arch 图 L43 只有 `status=stale 前端显未就绪`（把 stale 与 not_ready 混为一态）；`DESIGN-data` §3（L96-103）是 `dal_unavailable / insufficient_n / weak_band / wavelet_conflict / sensitivity / failed / 未变 / 超期` 九种触发；前端 M0-9（L238-244）是 `not_ready / partial / stale / failed` 四态；SPEC §4.1 是三层枚举 `confirmed/provisional/stale` | 四方各说各话，实现时必然再定义第四套 | 以 SPEC §4.1 为唯一枚举源（按 P0-7 扩到 4 值），三图全部改为引用同一枚举名 |
| P2-2 | 架构图箭头方向反了 | arch 图 L71 `ENGINE --> IN3`（IN3 = `--if-new-data` 秒退判定，实际应在计算**之前**）；L94 `B1 -. 复用 P0–P5 .-> ENGINE`（实际方向是 backtest 调 engine） | 读者会把「先算后判指纹」当成设计，正好是 P1-8 想避免的浪费 | 改为 `IN1/IN2 --> IN3 --> P0`、`ENGINE --> B1` |
| P2-3 | 示例值不可由公式复现（三处） | ①SPEC §3.3 公式 vs 前端 M0-5（L146-148）：法1 25–28 月、法2 21 月，按 `min(25, 21×0.75)=15.75`、`max(28, 21×1.25)=28` 应得约 16/中位/28，图中写 18/27/40；②同处渲染 `2027-03～2028-02` 与 18/27/40 月不符；③SPEC L182 `disagree_by_3m` vs 前端 L230 `disagree_by_5m`，而两处 p1b 2024-09、realtime 2024-04 的差是 5 月 | 示例是评审与实现的对照基准；示例自身不自洽会让 P1-7 的枚举与 P0-2 的量纲问题更难被发现 | 示例值全部由公式反算生成，并在示例旁标 `computed_by: p25=min(...)`；差异等级统一由 `abs(Δm)` 生成 |
| P2-4 | roadmap S1 视界（3–12 月）与「必含基钦窗口」自相矛盾 | §4.2（L218）S1 = 3–12 月且「**必含**基钦下一相位窗口（p25–p75）」；而同一示例的基钦 `p25=18 月`（frontend L148）已超出 S1 上界 12 月；S-AC11（L331）把这条写成硬断言 | S-AC11 在真实产物上大概率恒红，或被实现者用「把窗口塞进 S1」的方式糊过去（等于改了窗口语义） | S1 定义改为「基钦窗口的**起点所在段**」（若起点 > 12 月则 S1 只挂 `window_ref` + `starts_in_sector: S2`），S-AC11 改为「roadmap 中存在且仅存在一条 segment 的 `window_ref` 指向 `layers.kitchin.next_turn_window`」 |
| P2-5 | §3.4 引用了上游不存在的字段名 | SPEC L152：「`nesting.ratio_verdict=violated`（基钦 5.62y vs 3.33y）原样透传」；`theory_cycle.json#nesting`（L7811-7827）只有 `ratio/implied_cycle_years/violations/consistent/note`，**无 `ratio_verdict`**；该字段实际在 `cycle_forecast.json#nesting.ratio_verdict`（由 forecast 派生） | 实现者会去 `theory_cycle.json` 找不存在的键，或从 forecast 读（等于新增对 forecast 的依赖，与 L55「互不影响」冲突） | 改引 `theory_cycle.json#nesting.violations[]/consistent`，或显式声明「若读 forecast 派生的 `ratio_verdict`，须在架构图加一条 `cycle_forecast → P5` 的只读边」 |
| P2-6 | 单位表与 FRED 实际单位不符 | `DESIGN-data` L11「BUSINV 月·**千美元**·季调」、L12「GPDI 季·**十亿美元**」；实库 `BUSINV≈2,898,604`（百万美元量级）、`GPDI≈6162.589`（十亿美元 SAAR）。仅背景标注 | 前端若按「千美元」显示会差 3 个数量级；相位计算不受影响（log 或标准化） | 改为实测单位或统一写「原序列单位，仅作背景，不换算」 |
| P2-7 | 禁止区图与 SPEC §八 不完全对齐 | arch 图 NOGO（L52-59）含 `23/11/6-TRADING/50`，**无 42/43**；SPEC §八.5（L311）为「23/11/6-TRADING/50 禁止消费；42/43 禁止直读」；S-AC15（L335）只查「23/11/50」 | 边界测试覆盖不全（42/43 是最容易被「承接叙事」绕过的两个域） | 图补 `42/43`，S-AC15 改为 `23/11/6-TRADING/50 引用=0` + `42/43 直读=0` 两条断言 |
| P2-8 | 两个 SPEC 各自宣称「唯一新增 timer」 | `SPEC-62-周期预测引擎-v0.1.md` §二.5（L89）「不新增其他 timer/service」+ E-AC11；本 SPEC §六（L282）「新增**唯一**一个 timer」 | 两份都落地后 deploy 下会有 2 个新 timer，「唯一」表述失真，后续审计会拿它当证据判越界 | 本 SPEC §六 改「本轮新增 1 个（累计 cycle 相关 timer = 2：forecast 季度 + realtime 每日）」，并把两份合计写进 deploy 台账 |
| P2-9 | watchlist 生成规则缺失、`engine_version` 与 `schema` 双版本号无 gate 关系 | §4 示例 `watchlist` 只有 W1 一条（L181），前端图给 W1–W4（L206-209），但**谁生成、依据什么阈值得出 `op/value/consecutive`、三跑口径是否各有一套**全篇未写；`engine_version: cycle_realtime.v1.0` 与 `schema: cycle_realtime.v1` 并列（L162-163），未说明哪一个 gate 兼容 | watchlist 是本层唯一「可机器校验的失效观测项」（§一 L47 的卖点），无生成规则 = 无法复现、无法评审其对错 | watchlist 条目模板（`layer/role/series/stat/op/value/consecutive`）与阈值写进 `cycle_realtime_params.json` 并由引擎按模板求值；`engine_version` 用于代码、`schema` 用于契约，写一句「下游只按 `schema` 主版本判兼容」 |

---

## 复核通过、不计入问题

1. **康波禁自算**与 `theory_contract.v1.json#cycles.kondratieff.compute_policy.forbidden = [direction_vote, phase_prior, modulator, macro_constraint]` 口径一致，`evidence_level=C` 与 `phase_table.disputed=true` 均正确继承。
2. **产物命名 `cycle_realtime.json`** 的处置是对的：`p1_real_cycle.py:18`、`p1_ma200_anchor.py:33` 确实在写 `cycle_state.json`，复用会直接改写既有链路（仅需按 P1-12 补追认）。
3. **MODWT 优于 DWT/FFT 的论证**（平移不变、可逐尺度重构）成立，`DWT 下采样导致平移敏感` 的判断正确。
4. **`known_bias="no_true_vintage"` 的披露**与「伪 vintage = `month ≤ t − release_lag`」的做法是本轮最诚实的一段（问题只在门槛方向，见 P0-6）。
5. **缺失序列登记与实库完全一致**：只读查询 `XAU/XCU/UMCSENT/NEWORDER/TCU/PERMIT/DGORDER/AWHAETP` 均为 0 行；`BAMLH0A0HYM2` 唯一月份仅 38 个（2023-11→2026-12），「样本太短禁止入带通」的判断正确。

---

## 图 ↔ SPEC 不一致

| 图 | 不一致处 | SPEC 侧依据 | 判定 |
|---|---|---|---|
| arch | `IN3`（`--if-new-data`）被画成**入口**且箭头 `ENGINE --> IN3` | §六 L281 是 CLI 标志，应先于计算 | P2-2 |
| arch | `B1 -. 复用 P0–P5 .-> ENGINE` 方向反 | 回测支路调用引擎 | P2-2 |
| arch | 节点 `NG` 只表达「`status=stale` → 未就绪」，缺 `not_ready`/`partial`/`failed` | `DESIGN-data` §3 有 9 种触发，前端 M0-9 有 4 态 | P2-1 |
| arch | NOGO 缺 `42/43` | §八.5 L311 | P2-7 |
| arch | 图上有独立的 `P8 回测闸门读取 ← B3 status 注入`，但 SPEC 契约同时存在 `capability.backtest.status` 与 `backtest.status` 两处，图上无法区分读哪个 | §4 L175 / L183 | P0-7 |
| arch | `D4 allocation_plan.json → P7`（指针引用）画成数据流入 `P7` | §4.2 L230 playbook 只存**路径字符串**；引擎是否读该文件未定义 | P2（并入 P1-7 契约补齐） |
| data | `G5 amp_z ≥ 1 ?` 被画成**所有层**在 `C1 → C2` 之间的闸，且 `<1` 走 `weak_band → state=provisional` | §3.2 只有库兹涅茨用 `amp_z` 判据（L135）；基钦走四象限、朱格拉无 `amp_z` 门；且 `amp_z<1` 不阻断确认，只降级 | P1-5 / P1-4 |
| data | 单位表把 `next_turn_window.p25/p50/p75` 定义为「距 `as_of_month` 的剩余月」并写「前端不做日期加减」 | §4.1 要求 `anchor == phase_since`，§3.3 法1 是持续期月 → 量纲冲突；无 `from/to` 字段则前端不可能渲染出日历 | P0-2 |
| data | §3 降级表「DAL 不可读 → 全层 `degraded:dal_unavailable`，`mode=degraded`」 | §4.1 `state` 枚举无 `unavailable`；`mode` 无枚举；§4 示例 `mode="live"` | P0-7 |
| data | 生产者/消费者矩阵（L109）把 `cycle_realtime.json` 的 consumer 限定为「3.1 API/前端、62 人工研究」，禁止项未含 42/43 | §八.5 L311 明确 42/43 禁止直读 | P2-7 |
| frontend | M0-5 渲染 `2027-03 ～ 2028-02`（日历）并标「锚 = 2024-09」，同时写 `p25/p50/p75 = 18/27/40 月` | 三者互不相容（+3/+14 月 vs 18/27/40 月 vs 锚在 2024-09）；且日历渲染本身违反「前端零日期算术」 | P0-2 / P2-3 |
| frontend | M0-1/M0-5 把基钦标为 `confirmed`，M0-8b 标 `passed` | S-AC7 + `guard=48 月` 使基钦恒 provisional；S-AC10 未过门槛不得 confirmed | P0-4 / P0-6 |
| frontend | M0-8b 写「差异 +5 月 → `disagree_by_5m`」 | SPEC L182 示例为 `disagree_by_3m`，且枚举未定义 | P2-3 / P1-7 |
| frontend | M0-9 有 4 态（含 `failed` 时「路线图仅显示 S0」），SPEC 未定义 `failed` 时 roadmap 的裁剪规则 | §4.2 只规定「≥4 段且必含基钦」；S-AC11 与本图冲突 | P2-4 / P2-1 |
| frontend | 页面位置写「curves 子页 → M0，插在 M1–M5『引擎输出』之前」 | `CycleWorkspace.tsx:29-34` 当前 `SUBS.curves` 只有 3 项且 `engine` 已存在；SPEC §七 未提深链与白名单改动 | P1-9 |

---

## 必须在 Plan 前确定的开放问题（≤5，均为二选一/三选一）

**Q1 · 窗口 SOT 归属（对应 P0-1）**
- A. 实时层只产「相位/状态机/窗口原料」，窗口仍由 `cycle_forecast` 独家出口（forecast 升 v1.1 只增 `source_kind`）——前端零改动，回归风险最低；
- B. 实时层独立上屏，同时给 `cycle_forecast.windows` 打 `superseded` 并写明锚点缺陷；
- C. 本轮不产窗口，只做相位 + `state`，窗口留到 forecast 修 D1 之后。
→ 建议 A（唯一不违反 E-AC15 与已上线 `cycle-window.ts` 的选项）。

**Q2 · 基钦的 `phase` 由哪条管线决定（对应 P1-5/P1-6）**
- A. 四象限动量（三跑）定 `phase`，MODWT 只产 `period_est`/`window`；
- B. MODWT+Hilbert 定 `phase`，四象限降为 `sensitivity`；
- C. 两者并列输出 `phase[a]`/`phase[b]`，前端双列显示。

**Q3 · 库兹涅茨层本轮怎么处置（对应 P0-3）**
- A. 直接 `display_only`（不做 MODWT），等样本/口径可覆盖再启；
- B. 改非二进带通（因果 Butterworth + Hilbert，或带限 FFT 合成 180–300 月）——工程量大但口径正确；
- C. 放宽到 D8（256–512 月）并显式声明「口径漂移，与 15–25y 声明不一致」。

**Q4 · 回测分期与 confirmed 的授权条件（对应 P0-6）**
- A. `2000-01..2014-12` 定参 + `2015-01..2026-06` 一次性 holdout，只有 holdout 过门槛才允许 `confirmed`；
- B. 全部 in-sample，但把 `confirmed` 的授权换成外部标签（NBER/OECD 转折点）命中率，并永久标 `in_sample=true`；
- C. 本轮不设 `confirmed`，一律 `provisional`，直到有真实 vintage。

**Q5 · 幽灵月/缺月在哪一层修（对应 P0-5）**
- A. 先在 18 域采集侧修（云端幂等回填 + 参考月规范化），修完再开 V2；
- B. 引擎内自建「参考月规范化」（按 `params` 预注册的规则剔 `ingest_duplicate`、补 `gap`），不动 18 域；
- C. 接受污染，把回测窗口止于 2026-10 并在产物标 `known_data_defect`。

---

## 判定

**FAIL — P0 未清零，禁止进入 Plan。**

| 等级 | 数量 | 说明 |
|---|---|---|
| P0 | **7** | 窗口 SOT 冲突、窗口量纲、`J/2^J/窗口长度` 算术、`guard` 不可用、实库幽灵月与缺月、回测可自欺、红线 AC 不可机检 |
| P1 | **12** | Hilbert 端点与翻转点无 gate、db4/sym8 判据无效、多级求和带宽 4:1、`amplitude_z` 未标定、基钦双管线、通带即结论、契约缺字段、指纹不可靠、前端清单不全、门槛区分度、`agreement` 不可复现、认知库决策漂移 |
| P2 | **9** | 状态枚举三套、箭头反向、示例不可复现、S1 与窗口冲突、引用不存在的字段、单位标注、禁止区缺 42/43、双「唯一 timer」、watchlist 与版本号 |

复审入口：P0 全部关闭 + Q1–Q5 各给出一个选定项 + 三图与 SPEC 逐图对齐后，再出 `REVIEW2`。仅修 P0 不动 Q1/Q5 属无效修复——窗口归谁出口、幽灵月在哪层修，是这两条 P0 的根因。
