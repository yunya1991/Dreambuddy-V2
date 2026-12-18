"""scheduler — 持续采集调度器。

设计原则：
  - 独立进程或挂 data_server 后台线程，定时跑 9 个 collector
  - 频率分级：chain 5min / finance 15min / macro 1h / news 30min
  - 每次采集：DataCenter.fetch → 落库 records + metric + quality_issues + 异常告警
  - 不依赖 dispatcher 内存监控（避免进程重启清零），自行计算 metric/quality 落 SQLite

用法：
  from data_center import DataCenter
  from data_center.scheduler import CollectionScheduler, CollectionTask
  from data_center.storage.sink_sqlite import SqliteSink

  dc = DataCenter()
  sink = SqliteSink("data_center.db")
  sched = CollectionScheduler(dc=dc, sink=sink, quality=QualityChecker(),
                                tasks=CollectionScheduler.default_tasks())
  sched.start()  # 后台线程
  sched.stop()   # 退出
"""

from __future__ import annotations

import os
import random
import sys
import threading
import time
from dataclasses import dataclass
from typing import Optional

from data_center.monitoring.alerting import Alert, AlertLevel, AlertRouter
from data_center.monitoring.metrics import InvocationMetric
from data_center.monitoring.quality import QualityChecker
from data_center.storage.sink_sqlite import SqliteSink


@dataclass
class CollectionTask:
    """单个采集任务配置。"""

    name: str
    category: str  # macro/finance/chain/news
    source: str  # fred/yfinance/ccxt/etherscan/defillama/gdelt/feedparser/rsshub/tavily
    params: dict  # fetch 参数（series/symbol/route/kind/query 等）
    interval_sec: int  # 采集间隔（秒）


class CollectionScheduler:
    """持续采集调度器：按 task.interval_sec 定时跑 collector，结果落 SqliteSink。"""

    def __init__(
        self,
        *,
        dc,
        sink: SqliteSink,
        quality: QualityChecker,
        tasks: list[CollectionTask],
        alerts_router: Optional[AlertRouter] = None,
        backfill_interval_sec: int = 600,
        run_recorder=None,
        run_task_key: str = "dc.collect.local",
    ) -> None:
        self.dc = dc
        self.sink = sink
        self.quality = quality
        self.tasks = tasks
        self.alerts_router = alerts_router
        self.backfill_interval_sec = backfill_interval_sec
        self._run_recorder = run_recorder
        self._run_task_key = run_task_key
        self._last_run_window: Optional[int] = None
        self._thread: Optional[threading.Thread] = None
        self._semantic_thread: Optional[threading.Thread] = None
        self._stop_flag = threading.Event()
        self._last_run: dict[str, float] = {}  # task.name -> last ts
        self._last_backfill: float = 0.0
        self._src_last: dict[str, float] = {}  # source -> last ts（源级节流）

    # 源级最小间隔（秒）：同一 source 的相邻两次采集至少间隔这么久。
    # coingecko 匿名档在共享机房 IP 上 8s/次 仍有零星 429，提到 25s/次（≈2.4 req/min）；
    # 34 个任务一轮排空 ~15min，对 12h 间隔完全无感。
    SRC_MIN_GAP: dict[str, float] = {"coingecko": 25.0}

    # ------------------------------------------------------------------
    # 单次采集
    # ------------------------------------------------------------------
    def collect_once(self, task: CollectionTask) -> InvocationMetric:
        """执行单次采集：fetch → 落库 records + metric + quality + 异常告警。"""
        start_ns = time.perf_counter_ns()
        try:
            records = self.dc.fetch(task.category, source=task.source, **task.params)
            duration_ms = (time.perf_counter_ns() - start_ns) / 1_000_000
            metric = InvocationMetric.new_ok(
                source=task.source,
                category=task.category,
                duration_ms=duration_ms,
                records_count=len(records),
            )
            # records 落库
            if records:
                self.sink.write(records)
            # metric 落库
            self.sink.write_metric(metric)
            # quality 检查 + 落库
            issues = self.quality.check_all(
                records,
                source=task.source,
                category=task.category,
            )
            if issues:
                self.sink.write_quality(metric, issues)
            return metric
        except Exception as exc:
            duration_ms = (time.perf_counter_ns() - start_ns) / 1_000_000
            metric = InvocationMetric.new_error(
                source=task.source,
                category=task.category,
                duration_ms=duration_ms,
                exc=exc,
            )
            # metric 落库
            self.sink.write_metric(metric)
            # alert 落库 + 外部告警
            alert = Alert(
                level=AlertLevel.ERROR,
                title=f"{task.source} 采集失败 [{task.name}]",
                message=f"{type(exc).__name__}: {exc}",
                tags=[task.source, task.category, task.name],
            )
            self.sink.write_alert(alert)
            if self.alerts_router is not None:
                try:
                    self.alerts_router.emit(alert)
                except Exception:
                    pass
            return metric

    # ------------------------------------------------------------------
    # 主循环
    # ------------------------------------------------------------------
    def start(self) -> None:
        """启动后台采集线程。"""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_flag.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="dc-scheduler")
        self._thread.start()
        # 39 语义事件自动产出（18 事件流 → 9 FinBERT → 39/semantic_events.jsonl）
        self._semantic_thread = threading.Thread(
            target=self._semantic_loop, daemon=True, name="dc-semantic"
        )
        self._semantic_thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """停止后台线程。"""
        self._stop_flag.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
        if self._semantic_thread is not None:
            self._semantic_thread.join(timeout=timeout)
            self._semantic_thread = None

    # ------------------------------------------------------------------
    # 39 语义事件流水线（P1：由调度器自动产出，不依赖人工 CLI）
    # ------------------------------------------------------------------
    def _semantic_loop(self) -> None:
        """主循环（默认 1800s）：主采金十快讯 + 华尔街见闻深度 → 39 语义事件 + 热榜，
        主采无结果时用新浪/财联社后备；同轮补跑经济日历并同步 19-DAL mm_events。
        金十 5 分钟快车道由 mobile-reservation-assist/news_pipeline 负责，此处不再高频采集。"""
        import logging
        import subprocess
        from pathlib import Path

        log = logging.getLogger("dc.scheduler.semantic")
        if os.environ.get("DC_SEMANTIC_AUTO", "1") != "1":
            return
        interval = int(os.environ.get("DC_SEMANTIC_INTERVAL_SEC", "1800"))
        events_interval = int(os.environ.get("DC_EVENTS_INTERVAL_SEC", "1800"))
        jitter = float(os.environ.get("DC_EVENTS_JITTER_SEC", "20"))
        self._stop_flag.wait(180)  # 避开启动错峰
        root = Path(__file__).resolve().parents[1]  # 18-数据获取中心
        repo = root.parent
        gen_script = repo / "39-金融语义蒸馏系统" / "scripts" / "gen_semantic_events.py"
        sync_script = repo / "19-数据访问层" / "scripts" / "sync_events_to_dal.py"
        next_slow = 0.0
        next_official = 0.0
        while not self._stop_flag.is_set():
            try:
                if jitter > 0:
                    # 0–jitter 秒抖动，避免整点集中请求
                    self._stop_flag.wait(random.uniform(0, jitter))
                if self._stop_flag.is_set():
                    break
                ev = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "data_center.cli.collect_events",
                        "--source",
                        "cn",
                        "--sources",
                        "jin10,wallstreetcn",
                        "--fallback-sources",
                        "sina_finance,cls",
                        "--days",
                        "1",
                    ],
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    timeout=600,
                )
                log.info(
                    "events collect rc=%s %s",
                    ev.returncode,
                    (ev.stderr or ev.stdout).strip()[-200:],
                )
                # B1：crypto 新闻源补采（odaily/cointelegraph/crypto_rss）→ 同一 events.jsonl。
                # env 门控 DC_ENABLE_CRYPTO_NEWS（默认 1）；DC_CRYPTO_NEWS_SOURCES 可覆盖子集。
                # 单源 fail-open，本轮失败不影响 39 语义生成。
                if os.environ.get("DC_ENABLE_CRYPTO_NEWS", "1") == "1":
                    crypto_cmd = [
                        sys.executable,
                        "-m",
                        "data_center.cli.collect_events",
                        "--source",
                        "crypto",
                        "--days",
                        "1",
                    ]
                    crypto_srcs = os.environ.get("DC_CRYPTO_NEWS_SOURCES", "").strip()
                    if crypto_srcs:
                        crypto_cmd += ["--sources", crypto_srcs]
                    cv = subprocess.run(
                        crypto_cmd,
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        timeout=600,
                    )
                    log.info(
                        "crypto events collect rc=%s %s",
                        cv.returncode,
                        (cv.stderr or cv.stdout).strip()[-200:],
                    )
                # 官方源事件（SEC EDGAR 财报/重大事项）：默认 6h 一轮，独立于快讯节奏。
                # env DC_ENABLE_OFFICIAL_EVENTS=0 可关闭；DC_OFFICIAL_EVENTS_INTERVAL_SEC 可调频。
                if (
                    os.environ.get("DC_ENABLE_OFFICIAL_EVENTS", "1") == "1"
                    and time.time() >= next_official
                ):
                    official_cmd = [
                        sys.executable,
                        "-m",
                        "data_center.cli.collect_events",
                        "--source",
                        "sec_edgar",
                        "--days",
                        os.environ.get("DC_SEC_EDGAR_DAYS", "3"),
                    ]
                    ov = subprocess.run(
                        official_cmd,
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        timeout=600,
                    )
                    log.info(
                        "official events collect rc=%s %s",
                        ov.returncode,
                        (ov.stderr or ov.stdout).strip()[-200:],
                    )
                    next_official = time.time() + int(
                        os.environ.get("DC_OFFICIAL_EVENTS_INTERVAL_SEC", "21600")
                    )
                if gen_script.is_file():
                    gen = subprocess.run(
                        [sys.executable, str(gen_script), "--source", "events"],
                        cwd=str(gen_script.parent.parent),
                        capture_output=True,
                        text=True,
                        timeout=600,
                    )
                    log.info(
                        "semantic gen rc=%s %s",
                        gen.returncode,
                        (gen.stderr or gen.stdout).strip()[-200:],
                    )
                if time.time() >= next_slow:
                    # 经济日历：未来已公布日程独立落 calendar_schedule.jsonl（不污染事件流）
                    cal = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "data_center.cli.collect_calendar",
                            "--ahead-days",
                            "90",
                        ],
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        timeout=600,
                    )
                    log.info(
                        "calendar collect rc=%s %s",
                        cal.returncode,
                        (cal.stderr or cal.stdout).strip()[-200:],
                    )
                    # 事件流 → 19-DAL mm_events（前端经济日历数据源）
                    if sync_script.is_file():
                        syn = subprocess.run(
                            [sys.executable, str(sync_script)],
                            cwd=str(sync_script.parent.parent),
                            capture_output=True,
                            text=True,
                            timeout=300,
                        )
                        log.info(
                            "dal sync rc=%s %s",
                            syn.returncode,
                            (syn.stderr or syn.stdout).strip()[-200:],
                        )
                    next_slow = time.time() + interval
            except Exception:
                # FAIL-OPEN：语义流水线失败不影响采集主循环
                log.error("39 语义流水线失败", exc_info=True)
            self._stop_flag.wait(events_interval)

    def _run_loop(self) -> None:
        """主循环：每秒检查各 task 是否到期；每 backfill_interval_sec 执行 18→19 回填。

        启动错峰：`_last_run` 按任务序号线性错开（同 source 任务不再同一秒并发），
        避免 coingecko 30 个 chart 任务启动瞬间齐发触发 429。
        错峰宽度 = DC_START_STAGGER_SEC（默认 90s）内均匀分布，不影响稳态间隔。
        """
        now = time.time()
        stagger = float(os.environ.get("DC_START_STAGGER_SEC", "90"))
        n = max(len(self.tasks), 1)
        for i, task in enumerate(self.tasks):
            # 首跑时刻 = now - interval + offset；offset 从 interval 线性降到 0
            # 即任务 i 在启动后 (i/n)*stagger 秒才首次到期，随后按自身 interval 运行
            offset = stagger * (n - 1 - i) / n
            self._last_run[task.name] = now - task.interval_sec + offset
        while not self._stop_flag.is_set():
            now = time.time()
            for task in self.tasks:
                if now - self._last_run.get(task.name, 0.0) >= task.interval_sec:
                    gap = self.SRC_MIN_GAP.get(task.source)
                    if gap and now - self._src_last.get(task.source, 0.0) < gap:
                        continue  # 源级节流：本 tick 跳过，task 保持到期状态下一 tick 再试
                    try:
                        self.collect_once(task)
                    except Exception:
                        pass  # collect_once 内部已处理异常，这里防兜底
                    self._last_run[task.name] = time.time()
                    if gap:
                        self._src_last[task.source] = time.time()
            # 周期性 18→19 DAL 回填
            if now - self._last_backfill >= self.backfill_interval_sec:
                try:
                    self._run_backfill()
                except Exception:
                    pass
                self._last_backfill = time.time()
            self._record_window_heartbeat(now)
            self._stop_flag.wait(1.0)  # 1 秒 tick

    def _record_window_heartbeat(self, now: float) -> None:
        """C9：每个 UTC 逻辑窗口记一条 run（幂等 run key，重启/时钟跳变不重复）。"""
        if self._run_recorder is None:
            return
        try:
            spec = self._run_recorder.registry.get(self._run_task_key)
            if spec is None:
                return
            idx = int(now // spec.window_sec)
            if idx == self._last_run_window:
                return
            self._run_recorder.record_run(
                self._run_task_key, started_ts=now, finished_ts=time.time()
            )
            self._last_run_window = idx
        except Exception:
            # FAIL-OPEN：记账失败只打 ERROR，不阻断采集（SPEC-L0 §8 C9）
            import logging

            logging.getLogger("dc.scheduler").error("job_runs 记账失败", exc_info=True)

    @staticmethod
    def _run_backfill() -> None:
        """执行 18 data_center.db → 19-DAL mm_metrics 回填。"""
        import logging
        from pathlib import Path

        _logger = logging.getLogger("dc.scheduler.backfill")
        try:
            from backfill_18_records import backfill  # type: ignore

            _repo = Path(__file__).resolve().parents[2]
            _src = str(_repo / "18-数据获取中心" / "data_center.db")
            _dst = str(_repo / "19-数据访问层" / "data" / "dreambuddy_core.db")
            result = backfill(_src, _dst)
            _logger.info("18→19 backfill: %s", result)
        except Exception as e:
            _logger.warning("18→19 backfill failed: %s", e)

        # Fed 原文：18 records + bodies.jsonl → 19 mm_texts；FAIL-OPEN。
        try:
            from sync_fed_text_to_dal import sync as sync_fed_text  # type: ignore

            _repo = Path(__file__).resolve().parents[2]
            _bodies = _repo / "18-数据获取中心" / "data_center" / "events" / "bodies.jsonl"
            _dst = str(_repo / "19-数据访问层" / "data" / "dreambuddy_core.db")
            text_result = sync_fed_text(dst_db=_dst, bodies_path=str(_bodies))
            _logger.info("18→19 fed_text: %s", text_result)
        except Exception as e:
            _logger.warning("18→19 fed_text sync failed: %s", e)

    # ------------------------------------------------------------------
    # 默认任务清单（9 collector × 频率分级）
    # ------------------------------------------------------------------
    @staticmethod
    def default_tasks() -> list[CollectionTask]:
        """默认采集任务清单，频率分级：
        - macro/fred 6 系列：1h
        - finance/yfinance (^VIX)：15min
        - chain/ccxt/defillama/etherscan：5min
        - news/gdelt/feedparser/rsshub/tavily：30min
        """
        tasks: list[CollectionTask] = []
        # ── macro/fred 6 系列（1h）──
        for s in ("FEDFUNDS", "M2NS", "WALCL", "CPIAUCSL", "PPIACO", "INDPRO"):
            tasks.append(
                CollectionTask(
                    name=f"fred_{s.lower()}",
                    category="macro",
                    source="fred",
                    params={"series": s},
                    interval_sec=3600,
                )
            )
        # ── B 阶段 gap 数据（SPEC-29 §5.2）：初请/TGA/JOLTS 离职率与职位空缺，1h ──
        for s in ("ICSA", "WTREGEN", "JTSQUR", "JTSJOL", "UNRATE", "CIVPART"):
            tasks.append(
                CollectionTask(
                    name=f"fred_{s.lower()}",
                    category="macro",
                    source="fred",
                    params={"series": s},
                    interval_sec=3600,
                )
            )
        # ── B 方案 batch-2 扩源（SPEC-29 §7.1）：零售控制组/名义实际、GDP 分项、
        #    海外央行（ECB/BOJ）。月/季/低频，1h 与现有 fred 任务对齐，回填脚本拉全量历史 ──
        for s in (
            "RSAFS",
            "RSXFS",
            "GDPC1",
            "PCEC",
            "GPDI",
            "GCE",
            "NETEXP",
            "GDPNOW",
            "ECBDFR",
            "ECBMLFR",
            "IRSTCI01JPM156N",
            # 62 理论周期 P3（SPEC-62 R15）：HOUST 库兹涅茨 / BUSINV+ISRATIO 基钦
            "HOUST",
            "BUSINV",
            "ISRATIO",
        ):
            tasks.append(
                CollectionTask(
                    name=f"fred_{s.lower()}",
                    category="macro",
                    source="fred",
                    params={"series": s},
                    interval_sec=3600,
                )
            )
        # ── B 方案 batch-2：Treasury 拍卖尾差/投标倍数（TA_WS 免 Key），24h ──
        tasks.append(
            CollectionTask(
                name="treasury_auction",
                category="macro",
                source="treasury_auction",
                params={},
                interval_sec=86400,
            )
        )
        # ── P2/C8：FRED 传统金融 7 系列（1h，yfinance 限流时的稳定备用源）──
        #    VIXCLS 恐慌指数 / DGS10 美债10Y / DTWEXBGS 美元指数 /
        #    SP500 标普 / NASDAQCOM 纳指 / DCOILWTICO WTI原油 / IR14260 黄金
        #    覆盖 C8 宏观交叉维度全部依赖，FRED 官方源无限流风险
        for s in ("VIXCLS", "DGS10", "DTWEXBGS", "SP500", "NASDAQCOM", "DCOILWTICO", "IR14260"):
            tasks.append(
                CollectionTask(
                    name=f"fred_{s.lower()}",
                    category="macro",
                    source="fred",
                    params={"series": s},
                    interval_sec=3600,
                )
            )
        # ── 大宗商品库存（周频，EIA 官方周表）──
        #    WCESTUS1 原油库存（不含战略储备）/ WGTSTUS1 汽油库存
        #    40 能源类（CL/BZ/NG）库存周期输入。
        #    2026-12-17：原 FRED 同 id 序列已下线（fredgraph.csv 404），改采 EIA 官方表。
        for s in ("WCESTUS1", "WGTSTUS1"):
            tasks.append(
                CollectionTask(
                    name=f"eia_{s.lower()}",
                    category="finance",
                    source="eia",
                    params={"series": s},
                    interval_sec=21600,  # 6h
                )
            )
        # ── finance/yfinance 跨市场标的（15min）──
        #    CME/NYMEX 商品期货为 Yahoo 连续合约代理（官方结算价需 CME 授权源）
        for sym in (
            "^VIX",
            "DX-Y.NYB",
            "GC=F",
            "^GSPC",
            "^IXIC",
            "^TNX",
            "CL=F",
            "BTC-USD",
            "SI=F",  # COMEX 白银
            "HG=F",  # COMEX 铜
            "NG=F",  # NYMEX 天然气
            "BZ=F",  # NYMEX Brent 原油
        ):
            tasks.append(
                CollectionTask(
                    name=f"yfinance_{sym.lower().replace('^','').replace('=','_').replace('-','_')}",
                    category="finance",
                    source="yfinance",
                    params={"symbol": sym},
                    interval_sec=900,
                )
            )
        # ── chain/ccxt BTC ticker（5min）──
        tasks.append(
            CollectionTask(
                name="ccxt_btc",
                category="chain",
                source="ccxt",
                params={"symbol": "BTC/USDT"},
                interval_sec=300,
            )
        )
        # ── chain/defillama TVL（5min）──
        tasks.append(
            CollectionTask(
                name="defillama_tvl",
                category="chain",
                source="defillama",
                params={"route": "chains"},
                interval_sec=300,
            )
        )
        # ── chain/etherscan gas（5min）──
        tasks.append(
            CollectionTask(
                name="etherscan_gas",
                category="chain",
                source="etherscan",
                params={"kind": "gas"},
                interval_sec=300,
            )
        )
        # ── news/gdelt（30min）──
        tasks.append(
            CollectionTask(
                name="gdelt_btc",
                category="news",
                source="gdelt",
                params={"query": "bitcoin crypto"},
                interval_sec=1800,
            )
        )
        # ── news/gdelt 多资产类别关键词（30min）──
        #    SPEC-20261216 P0-B：贵金属/工业金属/能源/美股的市场级新闻层，
        #    label 为稳定 sub_category（供 P0-C 类别矩阵引用的 market-level news）。
        for label, query in (
            ("gold", "gold price bullion precious metals"),
            ("copper", "copper price industrial metals mining"),
            ("oil", "crude oil price OPEC energy"),
            ("equities", "S&P 500 stocks earnings Wall Street"),
        ):
            tasks.append(
                CollectionTask(
                    name=f"gdelt_{label}",
                    category="news",
                    source="gdelt",
                    params={"query": query, "label": label},
                    interval_sec=1800,
                )
            )
        # ── finance/gdelt_timeline（24h，各类日频新闻量/语调）──
        #    SPEC-20261217 P0-D W2：金/铜/油/股指/NVDA 的 news 维 public 源，
        #    增量窗口 30 天（历史回填走 backfill CLI）。
        tasks.append(
            CollectionTask(
                name="gdelt_timeline_news",
                category="finance",
                source="gdelt_timeline",
                params={"days": 30},
                interval_sec=86400,
            )
        )
        # ── news/feedparser（30min）──
        tasks.append(
            CollectionTask(
                name="feedparser_coindesk",
                category="news",
                source="feedparser",
                params={"url": "https://www.coindesk.com/arc/outboundfeeds/rss/"},
                interval_sec=1800,
            )
        )
        # ── news/feedparser CoinTelegraph（10min，39 P-快讯替代源 2026-10-18）──
        #    odaily API 失效（404）后的替代快讯源，实测 RSS 可用（200/53KB）
        tasks.append(
            CollectionTask(
                name="feedparser_cointelegraph",
                category="news",
                source="feedparser",
                params={"url": "https://cointelegraph.com/rss"},
                interval_sec=600,
            )
        )
        # ── news/rsshub（30min）──
        tasks.append(
            CollectionTask(
                name="rsshub_wallstreetcn",
                category="news",
                source="rsshub",
                params={"route": "wallstreetcn/news/global"},
                interval_sec=1800,
            )
        )
        # ── news/tavily（30min，需 key）──
        tasks.append(
            CollectionTask(
                name="tavily_policy",
                category="news",
                source="tavily",
                params={"query": "Fed monetary policy", "max_results": 5},
                interval_sec=1800,
            )
        )
        # ── news/theblockbeats_dataview（30min，Playwright 渲染 ~27s + 结构化解析）
        #    产出 26 条 DataRecord：道(M2/DXY/美债)、天(脉动指数+6个流动性信号)、
        #    将(Bitfinex多单+4个衍生品信号)、地(USDC/USDT溢价+Top10链上净流入)
        #    频率 30min 足以覆盖情绪/净流入/溢价的更新节奏；
        #    若需要更快可下调到 900s(15min)，但要考虑律动服务器响应慢。
        tasks.append(
            CollectionTask(
                name="theblockbeats_dataview",
                category="news",
                source="theblockbeats_dataview",
                params={},
                interval_sec=1800,
            )
        )
        # ── chain/panewslab route=all（4h，~17 次 HTTP，8 大板块 200+ metrics）
        #    panewslab 是易经战略层 D1~D10/T1/T4 proxy 的核心补充源：
        #    市场总览 / 周期判断 / ETF+机构 / 稳定币+RWA / 衍生品 / 交易所 /
        #    链上资金(treasury BTC+巨鲸+DeFi广度) / 美股+宏观 SP500/NASDAQ/VIX/10Y/DXY/DFF
        #    4h 更新频率足够覆盖日级战略决策（持仓/仓位），并避免 17 HTTP/次被限流。
        tasks.append(
            CollectionTask(
                name="panewslab_all",
                category="chain",
                source="panewslab",
                params={"route": "all"},
                interval_sec=14400,  # 4 小时
            )
        )
        # ── chain/stablecoin_transparency（Tether+USDC 官网真实供应量 + DeFiLlama 归档）
        #    用户要求"直接在官网抓取"，我们用官网__NEXT_DATA__+DeFiLlama官方透明度日档两级fallback。
        #    latest_snapshot 1h 更新 / top_n 4h（地维度稳定币双寡头份额观测）/ USDT&USDC 历史（1年初始化+周级刷新）
        tasks.append(
            CollectionTask(
                name="stablecoin_latest",
                category="chain",
                source="stablecoin_transparency",
                params={"route": "latest_snapshot"},
                interval_sec=3600,  # 1 小时
            )
        )
        tasks.append(
            CollectionTask(
                name="stablecoins_top10",
                category="chain",
                source="stablecoin_transparency",
                params={"route": "top_n", "n": 10},
                interval_sec=14400,  # 4 小时
            )
        )
        tasks.append(
            CollectionTask(
                name="stablecoin_hist_usdt_1y",
                category="chain",
                source="stablecoin_transparency",
                params={"route": "historical", "symbol": "USDT", "days": 365},
                interval_sec=604800,  # 7 天（周级刷新，初始化首跑会填充365天timeseries）
            )
        )
        tasks.append(
            CollectionTask(
                name="stablecoin_hist_usdc_1y",
                category="chain",
                source="stablecoin_transparency",
                params={"route": "historical", "symbol": "USDC", "days": 365},
                interval_sec=604800,
            )
        )
        # ── P0 扩窗 · 一次性初始化 backfill（≥60 天真五维回测窗）
        #    Panewslab/BlockBeats 仅抓当日快照，但 timeseries 携带 30/90 天趋势点；
        #    我们用更大 interval=24h(一次性) 的 backfill 任务先运行一次把 timeseries 宽度落到 Silver，
        #    stablecoin 历史同上拉满 365d，FRED/Macro 已按 series 自带全量历史。
        tasks.append(
            CollectionTask(
                name="panewslab_all_init_backfill",
                category="chain",
                source="panewslab",
                params={"route": "all"},
                interval_sec=86400,  # 24h 仅每日补一次，主要靠运行时落库的首条backfill拉到30/90天series
            )
        )
        tasks.append(
            CollectionTask(
                name="theblockbeats_dataview_init_backfill",
                category="news",
                source="theblockbeats_dataview",
                params={},
                interval_sec=86400,
            )
        )
        # ── news/odaily_newsflash 星球日报快讯（10min，39 SPEC v1.1 §9.2 P-快讯提频）
        #    Spec P0-2：政策维度主数据源，web-api 公开无反爬无鉴权，
        #    首屏20条+增量checkHasNew去重。
        #    2026-10-18 提频：4h → 10min，支撑 39 快讯语义训练（真实场景语义能力）。
        tasks.append(
            CollectionTask(
                name="odaily_newsflash_latest",
                category="news",
                source="odaily_newsflash",
                params={"route": "latest"},
                interval_sec=600,  # 10 分钟（39 P-快讯提频）
            )
        )
        # ── Phase A4：CoinFundamentalRanker 数据源（6h）──
        #    defillama protocols：全量 per-protocol TVL（Revenue Quality + TVL Growth 信号）
        tasks.append(
            CollectionTask(
                name="defillama_protocols",
                category="chain",
                source="defillama",
                params={"route": "protocols"},
                interval_sec=21600,  # 6h
            )
        )
        #    CoinGecko coin_info：核心币种 market_cap / supply（MC/Fees Mean Reversion 信号）
        #    arbitrum/aave：补 BDSM 池的 L2 与 Lending 市值（E2/E6 输入）
        for coin_id in ("bitcoin", "ethereum", "uniswap", "chainlink", "arbitrum", "aave"):
            tasks.append(
                CollectionTask(
                    name=f"coingecko_info_{coin_id}",
                    category="coin",
                    source="coingecko",
                    params={"route": "coin_info", "coin_id": coin_id},
                    interval_sec=21600,  # 6h
                )
            )
        #    CoinGecko coin_chart：SECTOR_MAP 全部 30 币的 30 天 market_cap 时序
        #    （query_valuation_percentile 纵向百分位 / sector_waterline 水位线依赖）
        #    CoinGecko 公共 API 限流 ~15 req/min，12h 间隔避免触发 429
        for coin_id in (
            # DEX
            "uniswap",
            "curve-dao-token",
            "1inch",
            "pancakeswap-token",
            "sushi",
            # Lending
            "aave",
            "compound-governance-token",
            "maker",
            "lido-dao",
            # L1
            "bitcoin",
            "ethereum",
            "solana",
            "binancecoin",
            "cardano",
            "zcash",
            "avalanche-2",
            "near",
            # L2
            "optimism",
            "arbitrum",
            "matic-network",
            "blockstack",
            # Meme
            "pump-fun",
            "dogecoin",
            "shiba-inu",
            "pepe",
            "dogwifhat",
            # Perp DEX
            "hyperliquid",
            "gmx",
            "gains-network",
            "dydx",
        ):
            tasks.append(
                CollectionTask(
                    name=f"coingecko_chart_{coin_id}",
                    category="coin",
                    source="coingecko",
                    params={"route": "coin_chart", "coin_id": coin_id, "days": 30},
                    interval_sec=43200,  # 12h（每日 2 次，刷新 30d K 线 latest point）
                )
            )
        #    yfinance stock_info：核心美股 PE / margins / ROE（Earnings Stability + PE Mean Reversion 信号）
        for symbol in ("NVDA", "AAPL", "MSFT", "TSLA", "GOOGL", "META"):
            tasks.append(
                CollectionTask(
                    name=f"yfinance_stock_info_{symbol.lower()}",
                    category="finance",
                    source="yfinance",
                    params={"route": "stock_info", "symbol": symbol},
                    interval_sec=21600,  # 6h
                )
            )
        # ── 🆕 P0 数据源补全 ──────────────────────────────────────────
        #    覆盖 AGI 蓝图 L1 感知层核心缺口：情绪/资金流/衍生品/链上
        # ── chain/fear_greed（1h，alternative.me F&G 指数）
        #    每日更新1次但1h轮询确保及时获取，覆盖天维度情绪因子
        tasks.append(
            CollectionTask(
                name="fear_greed_latest",
                category="chain",
                source="fear_greed",
                params={"limit": 30},
                interval_sec=3600,
            )
        )
        # ── chain/mempool（5min，mempool.space BTC 链上基础数据）
        #    区块高度/Mempool状态/难度调整/矿池统计，覆盖地维度 D9 扩展
        tasks.append(
            CollectionTask(
                name="mempool_overview",
                category="chain",
                source="mempool",
                params={"kind": "overview"},
                interval_sec=300,
            )
        )
        # ── chain/bgeometrics（4h，BTC 链上深度指标）
        #    free tier 8次/小时 15次/天 → 每次取 top 3 (MVRV/SOPR/NUPL)
        #    覆盖 AGI L1 数据层 + BDSM E5/E6/E7 信号
        tasks.append(
            CollectionTask(
                name="bgeometrics_top3",
                category="chain",
                source="bgeometrics",
                params={"metrics": "all"},
                interval_sec=14400,  # 4h (free tier rate limit 友好)
            )
        )
        #    深度指标: Puell/realized_price/NVT (慢变量, 12h 足够)
        tasks.append(
            CollectionTask(
                name="bgeometrics_deep",
                category="chain",
                source="bgeometrics",
                params={"metrics": ["puell_multiple", "realized_price", "nvt_ratio"]},
                interval_sec=43200,  # 12h (free tier rate limit 友好)
            )
        )
        # ── chain/coinglass（5min，衍生品聚合数据）
        #    OI/Funding/清算/多空比，覆盖 AGI L1 感知层衍生品缺口
        #    stealthy mode 爬取，5min 适配高频衍生品数据
        tasks.append(
            CollectionTask(
                name="coinglass_oi",
                category="chain",
                source="coinglass",
                params={"pages": ["oi", "funding", "liquidations", "long_short"]},
                interval_sec=300,
            )
        )
        # ── chain/ccxt OKX OI（5min，OKX 合约持仓量）
        #    coinglass stealthy 爬取不稳定时的兜底数据源
        #    写入 sub_category=open_interest, metric_name=open_interest_value
        tasks.append(
            CollectionTask(
                name="ccxt_okx_oi",
                category="chain",
                source="ccxt",
                params={
                    "symbol": "BTC/USDT",
                    "exchange": "okx",
                    "kind": "open_interest",
                    "swap_symbol": "BTC/USDT:USDT",
                },
                interval_sec=300,
            )
        )
        # ── finance/etf_flow（2h，farside ETF 每日净流入/流出）
        #    每日更新，2h 轮询确保美股收盘后及时获取
        #    覆盖 AGI Phase4.3 ETF 资金流信号 + 五维 D7
        #    stealthy mode 绕过 Cloudflare，频率不宜过高
        tasks.append(
            CollectionTask(
                name="etf_flow_daily",
                category="finance",
                source="etf_flow",
                params={},
                interval_sec=7200,  # 2h
            )
        )
        # ── finance/etf_flow ETH（2h，farside Ethereum 现货 ETF 净流入）──
        #    与 BTC 同源同解析，sub_category=etf_flow_eth 独立存序列
        tasks.append(
            CollectionTask(
                name="etf_flow_eth",
                category="finance",
                source="etf_flow",
                params={
                    "url": "https://farside.co.uk/ethereum-etf-flow-all-data/",
                    "asset": "ETH",
                },
                interval_sec=7200,
            )
        )
        # ── finance/gold_supply_demand（24h，WGC 季度黄金供需）──
        #    供应端/央行购金/ETF 持仓等，服务贵金属大类基本面
        tasks.append(
            CollectionTask(
                name="gold_supply_demand",
                category="finance",
                source="gold_supply_demand",
                params={},
                interval_sec=86400,
            )
        )
        # ── finance/westmetall_lme（24h，LME 库存 + Cash/3M 价差）──
        #    铜/锌/镍每日仓库库存与期限结构，服务工业金属（XCU 等）库存周期
        tasks.append(
            CollectionTask(
                name="westmetall_lme",
                category="finance",
                source="westmetall_lme",
                params={"metals": ["cu", "zn", "ni"]},
                interval_sec=86400,
            )
        )
        # ── 🆕 P1 数据源补全 ──────────────────────────────────────────
        #    补齐期权/机构持仓/稳定币深度/增强情绪/ETH链上
        # ── chain/deribit（15min，期权数据）
        #    Max Pain/DVOL/Put-Call Ratio，覆盖 AGI L1 感知层期权缺口
        tasks.append(
            CollectionTask(
                name="deribit_btc_options",
                category="chain",
                source="deribit",
                params={"currency": "BTC", "kind": "option"},
                interval_sec=900,  # 15min
            )
        )
        # ── chain/deribit DVOL（24h，隐含波动率指数日频）
        #    C2 情绪长历史来源；每个已收盘 UTC 日 1 条，重复采集幂等覆盖。
        tasks.append(
            CollectionTask(
                name="deribit_dvol",
                category="chain",
                source="deribit",
                params={"route": "dvol", "currency": "BTC"},
                interval_sec=86400,
            )
        )
        # ── finance/cftc_cot（24h，COT 持仓周报）
        #    机构/非商业持仓定位，每周二更新但每日轮询确保及时
        tasks.append(
            CollectionTask(
                name="cftc_cot_bitcoin",
                category="finance",
                source="cftc_cot",
                params={"market": "bitcoin"},
                interval_sec=86400,  # 24h
            )
        )
        # ── finance/cftc_cot 大宗商品（24h，CFTC Socrata 公共 API）──
        #    覆盖 40 资产池：XAU/XAG/XPT/XPD/XCU/CL/NG 的机构持仓定位
        #    sp500：E-mini S&P500 CME 主合约（US500 的 C1 own 源）
        for market in (
            "gold",
            "silver",
            "platinum",
            "palladium",
            "copper",
            "wti",
            "natgas",
            "sp500",
        ):
            tasks.append(
                CollectionTask(
                    name=f"cftc_cot_{market}",
                    category="finance",
                    source="cftc_cot",
                    params={"market": market},
                    interval_sec=86400,
                )
            )
        # ── finance/cboe（6h，CBOE put/call 比率）──
        #    SPEC-20261216 P0-B：us_index（US500）的 C2 情绪 own 源；
        #    一次抓 total/index/equity/etp 四类每日统计页（EOD 数据，6h 足够）。
        tasks.append(
            CollectionTask(
                name="cboe_put_call",
                category="finance",
                source="cboe",
                params={},
                interval_sec=21600,
            )
        )
        # ── finance/cboe_vol（6h，GVZ/OVX 商品隐含波动率指数）──
        #    SPEC-20261217 P0-D W1：precious_metal/energy 的 C2 own 源（VIX 属 C8，
        #    禁止当商品 C2）；EOD 点位，6h 轮询足够。
        tasks.append(
            CollectionTask(
                name="cboe_vol_index",
                category="finance",
                source="cboe_vol",
                params={},
                interval_sec=21600,
            )
        )
        # ── finance/energy_term_structure（24h，Brent−WTI 价差）──
        #    SPEC-20261217 P0-D W3-C6：energy 的 C6 期限结构/价差 own 源，日频派生。
        tasks.append(
            CollectionTask(
                name="energy_term_structure",
                category="finance",
                source="energy_term_structure",
                params={},
                interval_sec=86400,
            )
        )
        # ── finance/sec_edgar（7d，美股季度财报基本面）──
        #    SPEC-20261216 P0-B：us_stock 的 C3/C6 own 源；财报季频，周检即可。
        for symbol in ("NVDA", "AAPL", "MSFT", "TSLA", "GOOGL", "META"):
            tasks.append(
                CollectionTask(
                    name=f"sec_edgar_{symbol.lower()}",
                    category="finance",
                    source="sec_edgar",
                    params={"symbol": symbol},
                    interval_sec=604800,
                )
            )
        # ── chain/defillama stablecoins（1h，稳定币总供应）
        #    覆盖五维 D7 稳定币市值 + AGI L1 流动性 proxy
        tasks.append(
            CollectionTask(
                name="defillama_stablecoins",
                category="chain",
                source="defillama",
                params={"route": "stablecoins"},
                interval_sec=3600,
            )
        )
        # ── chain/fear_greed_enhanced（1h，增强 F&G 含链上组件）
        #    与 alternative.me F&G 交叉验证
        tasks.append(
            CollectionTask(
                name="fear_greed_enhanced_latest",
                category="chain",
                source="fear_greed_enhanced",
                params={"action": "crypto"},
                interval_sec=3600,
            )
        )
        # ── chain/blockscout（5min，ETH 链上基础数据）
        #    区块号/总供应量/Gas，与 etherscan 互补
        tasks.append(
            CollectionTask(
                name="blockscout_overview",
                category="chain",
                source="blockscout",
                params={"kind": "overview"},
                interval_sec=300,
            )
        )
        # ── 🆕 P2 数据源补全 ──────────────────────────────────────────
        #    补齐零售情绪/排名交叉验证/新闻情绪/ETF备份/BTC链上备份
        # ── chain/google_trends（6h，搜索热度）
        #    "buy bitcoin"搜索热度，零售FOMO/恐慌指标（F&G组成因子10%）
        tasks.append(
            CollectionTask(
                name="google_trends_btc",
                category="chain",
                source="google_trends",
                params={"keyword": "buy bitcoin"},
                interval_sec=21600,  # 6h
            )
        )
        # ── chain/blockchain_info（5min，BTC链上基础数据备份）
        #    总流通量/难度/哈希率/24h交易数/市值，与mempool.space互补
        tasks.append(
            CollectionTask(
                name="blockchain_info_basics",
                category="chain",
                source="blockchain_info",
                params={},
                interval_sec=300,
            )
        )
        # ── coin/coinmarketcap（6h，币种排名+CMC F&G）
        #    与CoinGecko交叉验证排名，CMC F&G与alternative.me F&G交叉验证
        tasks.append(
            CollectionTask(
                name="cmc_listings",
                category="coin",
                source="coinmarketcap",
                params={"route": "listings", "limit": 20},
                interval_sec=21600,  # 6h
            )
        )
        # ── news/cryptopanic（30min，新闻+社区情绪投票）
        #    bullish/bearish投票，补充GDELT的per-coin新闻情绪
        tasks.append(
            CollectionTask(
                name="cryptopanic_btc",
                category="news",
                source="cryptopanic",
                params={"currencies": "BTC", "kind": "news"},
                interval_sec=1800,  # 30min
            )
        )
        # ── finance/sosovalue（1h，ETF可视化看板备份）
        #    与farside ETF flow交叉验证
        tasks.append(
            CollectionTask(
                name="sosovalue_etf",
                category="finance",
                source="sosovalue",
                params={},
                interval_sec=3600,
            )
        )
        # ── 🆕 P0 基本面缺失数据补全 ──────────────────────────────────────
        #    覆盖前端基本面面板缺失的真实数据：资金费率/多空比/UTXO/社交声量
        # ── chain/binance_funding_rate（8h，Binance Futures 真实资金费率）
        #    Binance 每 8h 结算一次（00/08/16 UTC），8h 轮询刚好覆盖每次结算
        tasks.append(
            CollectionTask(
                name="binance_funding_rate",
                category="chain",
                source="binance_funding_rate",
                params={"symbol": "BTCUSDT", "limit": 5},
                interval_sec=28800,  # 8 小时
            )
        )
        # ── chain/okx_derivatives（5min，OKX 衍生品四合一）
        #    资金费率/多空比(持仓人数)/OI/主动买卖比，免 Key 公开 API
        #    与 Binance 口径交叉验证，覆盖 capital_flow 模块 OKX 口径
        tasks.append(
            CollectionTask(
                name="okx_derivatives",
                category="chain",
                source="okx_derivatives",
                params={"instId": "BTC-USDT-SWAP", "ccy": "BTC"},
                interval_sec=300,
            )
        )
        # ── chain/long_short_ratio（5min，Binance Futures 真实多空比）
        #    5min 轮询与 Binance 数据更新频率对齐
        tasks.append(
            CollectionTask(
                name="long_short_ratio",
                category="chain",
                source="long_short_ratio",
                params={"symbol": "BTCUSDT", "period": "5m"},
                interval_sec=300,  # 5 分钟
            )
        )
        # ── chain/utxo_age_distribution（4h，UTXO 年龄分布）
        #    blockchain.info UTXO count + profit-supply 派生，变化缓慢
        tasks.append(
            CollectionTask(
                name="utxo_age_distribution",
                category="chain",
                source="utxo_age_distribution",
                params={},
                interval_sec=14400,  # 4 小时
            )
        )
        # ── chain/coinmetrics（6h，交易所流入/流出/余额及流通供给）
        tasks.append(
            CollectionTask(
                name="coinmetrics_exchange_daily",
                category="chain",
                source="coinmetrics",
                params={"lookback_days": 30},
                interval_sec=21600,
            )
        )
        # ── chain/kote（6h，UTXO<155d 年龄队列；无 KOTE_API_KEY 时安全跳过）
        tasks.append(
            CollectionTask(
                name="kote_onchain_daily",
                category="chain",
                source="kote",
                params={"lookback_days": 30},
                interval_sec=21600,
            )
        )
        # ── chain/social_volume（30min，社交声量）
        #    从新闻采集器记录计数派生，30min 与新闻采集频率对齐
        tasks.append(
            CollectionTask(
                name="social_volume",
                category="chain",
                source="social_volume",
                params={},
                interval_sec=1800,  # 30 分钟
            )
        )
        # ── macro/cme fomc_calendar（24h，美联储 FOMC 会议日历）
        #    从美联储官网 fomccalendars.htm 采集 2021-2027 年所有 FOMC 决议日，
        #    写入 19-DAL mm_metrics (sub_category=fomc_calendar, metric_name=timestamp)。
        #    FOMC 日程每年初公布，24h 轮询足够；供 EventWindowTracker 判定 next_fomc。
        tasks.append(
            CollectionTask(
                name="fomc_calendar",
                category="macro",
                source="cme",
                params={"type": "fomc_calendar"},
                interval_sec=86400,  # 24 小时
            )
        )
        # ── macro/cme fedwatch（1h，FedWatch 加息/降息概率）
        tasks.append(
            CollectionTask(
                name="fedwatch_prob",
                category="macro",
                source="cme",
                params={"type": "fedwatch"},
                interval_sec=3600,  # 1 小时
            )
        )
        # ── SPEC-Phase2 §6.3: news/sec SEC RSS 执法行动（15min）
        #    3 feed 合并 + 三层去重，15min 轮询及时捕获加密相关执法行动
        tasks.append(
            CollectionTask(
                name="sec_rss_enforcement",
                category="news",
                source="sec",
                params={},
                interval_sec=900,  # 15 分钟
            )
        )
        # ── SPEC-Phase2 §6.4: macro/congress 国会听证会（6h）
        #    听证会日程更新频率低，6h 轮询足够；crypto_only=True 仅采集加密相关
        tasks.append(
            CollectionTask(
                name="congressional_hearing",
                category="macro",
                source="congress",
                params={"crypto_only": True},
                interval_sec=21600,  # 6 小时
            )
        )
        # ── 币安 Web3 公开榜单（crypto-market-rank，无需 Key）──────────
        #    趋势/搜索/Alpha 榜：每币一条记录，sub_category=web3_<榜单>_<symbol>，
        #    metrics 含 dev/sniper/insider/bundler/聪明钱/KOL/Pro 持仓占比 + 审计税/风险，
        #    是当前唯一提供「地址结构因子」的免费源。
        tasks.append(
            CollectionTask(
                name="binance_web3_rank",
                category="chain",
                source="binance_web3_market",
                params={"route": "rank", "chain_id": "56", "size": 30, "rank_types": [10, 11, 20]},
                interval_sec=900,  # 15min
            )
        )
        #    社交热度榜：真实社交热度指数 + 情绪 + AI 摘要（替代新闻计数代理）
        tasks.append(
            CollectionTask(
                name="binance_web3_social",
                category="chain",
                source="binance_web3_market",
                params={"route": "social_hype", "chain_id": "56"},
                interval_sec=900,
            )
        )
        #    聪明钱净流入榜：inflow/traders/风险等级
        tasks.append(
            CollectionTask(
                name="binance_web3_smart_money",
                category="chain",
                source="binance_web3_market",
                params={"route": "smart_money", "chain_id": "56", "period": "24h"},
                interval_sec=900,
            )
        )
        #    memecoin 算法评分榜（Pulse exclusive，更新慢，30min）
        tasks.append(
            CollectionTask(
                name="binance_web3_meme",
                category="chain",
                source="binance_web3_market",
                params={"route": "meme_rank", "chain_id": "56"},
                interval_sec=1800,
            )
        )
        #    叙事热点（Topic Rush）：净流入 + AI 摘要 + 关联币（Solana 生态更活跃）
        tasks.append(
            CollectionTask(
                name="binance_web3_narrative",
                category="chain",
                source="binance_web3_market",
                params={"route": "narrative", "chain_id": "CT_501", "rank_type": 30, "sort": 30},
                interval_sec=1800,
            )
        )
        # ── 币安 Web3 横截面聚合（23/40 域因子源）
        #    把 趋势/搜索/社交/聪明钱/meme/叙事 六路榜单压成一条 web3_market 记录；
        #    19 回填只放行这一条，逐币记录留 18 供前端深挖，避免污染 mm_metrics。
        tasks.append(
            CollectionTask(
                name="binance_web3_aggregate",
                category="chain",
                source="binance_web3_agg",
                params={"chain_id": "56", "size": 30, "period": "24h"},
                interval_sec=1800,  # 30min
            )
        )
        # ── 币安 Web3 单币画像 + 安全审计（query-token-info/audit）
        #    跟随趋势榜 top10 自动深挖：动态行情 104 字段 + 蜜罐/税费/风险命中
        tasks.append(
            CollectionTask(
                name="binance_web3_token_watchlist",
                category="chain",
                source="binance_web3_token",
                params={"route": "watchlist", "chain_id": "56", "limit": 10},
                interval_sec=1800,  # 30min
            )
        )
        # ── Phase B 续：DeFiLlama per-protocol fees（24h）──
        #    11 基本面 E1(revenue_stability) 需 ≥3 个 fees_usd 日点、
        #    E4(revenue_quality) 需 fees_30d；collector 从 /summary/fees/{slug}
        #    的 totalDataChart 取完整日序列，落 sub_category=fees_{slug}。
        for _proto in ("uniswap", "aave", "pump", "hyperliquid", "arbitrum"):
            tasks.append(
                CollectionTask(
                    name=f"defillama_fees_{_proto}",
                    category="chain",
                    source="defillama",
                    params={"route": "protocol_fees", "protocol": _proto},
                    interval_sec=86400,  # 24h
                )
            )
        # ── Phase B 续：BDSM 原生采集器（24h，E5/E6/E7 数据源）──
        #    注册表键是 ("bdsm", "<裸名>")，collector 落库 source=bdsm_<裸名>，
        #    与 11 _BDSM_SOURCE_MAP 的 bdsm_uniswap/bdsm_pump/... 对齐。
        for _src in ("uniswap", "pump", "hype", "aave", "circle", "solana"):
            tasks.append(
                CollectionTask(
                    name=f"bdsm_{_src}",
                    category="bdsm",
                    source=_src,
                    params={},
                    interval_sec=86400,  # 24h
                )
            )
        # ── SPEC-29 宏观 gap 供数：统一走 18 records → 19-DAL（24h）──
        # NFP/ADP/社融/PPI 属历史序列，dispatcher 整体 bypass Silver；
        # Fed 原文 bypass Silver，正文由 19 sync_fed_text_to_dal 入 mm_texts。
        tasks.extend(
            [
                CollectionTask(
                    name="alfred_nfp_vintage",
                    category="macro",
                    source="alfred",
                    params={},
                    interval_sec=86400,  # 24h；collector 默认近 150 天
                ),
                CollectionTask(
                    name="adp_ner",
                    category="macro",
                    source="adp",
                    params={"historical": True},  # 小 ZIP 全量，捕捉修订
                    interval_sec=86400,
                ),
                CollectionTask(
                    name="china_tsf",
                    category="macro",
                    source="pboc",
                    params={},  # 官方索引自动发现
                    interval_sec=86400,
                ),
                CollectionTask(
                    name="bls_ppi_component",
                    category="macro",
                    source="bls_ppi",
                    params={},  # collector 默认近 2 年
                    interval_sec=86400,
                ),
                CollectionTask(
                    name="fed_text",
                    category="macro",
                    source="fed_text",
                    params={"type": "all", "lookback_days": 60},
                    interval_sec=86400,
                ),
            ]
        )
        # P2：预测市场在线快照采集（Polymarket/Kalshi）。15min 落 pm_market_snapshots，
        # 含 volume/liquidity/openInterest，为 29 域 W1–W3 加权共识累积事件时点前的
        # PIT 规模快照（SPEC-29 PM 多场加权共识）。watchlist = config 静态市场 +
        # runtime/prediction_watchlist.json（由 29 域 pm_n6_market_refresh 每日刷新，
        # 覆盖 CPI/NFP/PPI/FOMC 阶梯命题市场）。gamma 不可达时用
        # DC_DISABLED_SOURCES=polymarket,kalshi 关闭，消除噪音日志。
        tasks.extend(
            [
                CollectionTask(
                    name="polymarket_snapshot",
                    category="prediction",
                    source="polymarket",
                    params={},
                    interval_sec=900,  # 15min：事件时点留痕密度与 gamma 限流的平衡
                ),
                CollectionTask(
                    name="kalshi_snapshot",
                    category="prediction",
                    source="kalshi",
                    params={},
                    interval_sec=900,
                ),
            ]
        )
        # 环境级禁用：DC_DISABLED_SOURCES="theblockbeats_dataview,xxx" 时剔除对应任务。
        # 云端（腾讯云机房 IP 被 theblockbeats CDN 封，TCP 超时）用它关掉不可达源，消除噪音日志。
        disabled = {
            s.strip() for s in os.environ.get("DC_DISABLED_SOURCES", "").split(",") if s.strip()
        }
        if disabled:
            tasks = [t for t in tasks if t.source not in disabled]
        return tasks
