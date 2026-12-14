"""Phase A4 注册测试 — TDD 先红后绿。

验证：
- DataCenter 注册了 CoinGeckoCollector（category=coin, source=coingecko）
- Scheduler default_tasks 包含 Phase A 新增采集任务：
  - defillama_protocols（6h）
  - coingecko_info_{coin_id}（6h）
  - yfinance_stock_info_{symbol}（6h）
"""

from pathlib import Path

import yaml
from data_center.core.dispatcher import DataCenter
from data_center.scheduler import CollectionScheduler

# ---------------------------------------------------------------------------
# Dispatcher 注册
# ---------------------------------------------------------------------------


def test_scheduler_includes_nfp_and_adp_tasks():
    """SPEC-29 宏观 gap 供数：NFP（alfred）/ ADP 必须进入 24h 定时采集计划。"""
    tasks = {task.name: task for task in CollectionScheduler.default_tasks()}

    alfred = tasks["alfred_nfp_vintage"]
    assert alfred.source == "alfred"
    assert alfred.category == "macro"
    assert alfred.interval_sec == 86400
    assert alfred.params.get("historical", False) is False  # 默认近 150 天增量

    adp = tasks["adp_ner"]
    assert adp.source == "adp"
    assert adp.category == "macro"
    assert adp.interval_sec == 86400
    # ADP 官方小 ZIP 全量拉取以捕捉修订
    assert adp.params.get("historical") is True


def test_sources_yaml_registers_alfred_and_adp():
    """config/sources.yaml 的 macro 下需要显式启用 alfred/adp。"""
    config_path = Path(__file__).resolve().parents[1] / "config/sources.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert config["macro"]["alfred"]["enabled"] is True
    assert config["macro"]["adp"]["enabled"] is True


def test_dispatcher_registers_coingecko():
    """DataCenter 默认 registry 应包含 ("coin", "coingecko")。"""
    dc = DataCenter()
    collectors = set(dc.list_collectors())
    assert ("coin", "coingecko") in collectors


def test_dispatcher_registers_auxiliary_onchain_collectors():
    """CoinMetrics 与 Kote 必须可由统一 DataCenter 调度。"""
    dc = DataCenter()
    collectors = set(dc.list_collectors())
    assert ("chain", "coinmetrics") in collectors
    assert ("chain", "kote") in collectors


def test_scheduler_includes_auxiliary_onchain_tasks():
    tasks = {task.name: task for task in CollectionScheduler.default_tasks()}
    for name, source in (
        ("coinmetrics_exchange_daily", "coinmetrics"),
        ("kote_onchain_daily", "kote"),
    ):
        task = tasks[name]
        assert task.category == "chain"
        assert task.source == source
        assert task.interval_sec == 21600
        assert task.params["lookback_days"] == 30


def test_dispatcher_registers_protocol_category_for_defillama():
    """DeFiLlama 仍注册为 ("chain", "defillama")，protocols route 通过 params 路由。"""
    dc = DataCenter()
    collectors = set(dc.list_collectors())
    assert ("chain", "defillama") in collectors


# ---------------------------------------------------------------------------
# Scheduler 新任务
# ---------------------------------------------------------------------------


def test_scheduler_includes_defillama_protocols_task():
    """default_tasks 包含 defillama_protocols 任务（6h）。"""
    tasks = CollectionScheduler.default_tasks()
    names = [t.name for t in tasks]
    assert "defillama_protocols" in names
    task = next(t for t in tasks if t.name == "defillama_protocols")
    assert task.category == "chain"
    assert task.source == "defillama"
    assert task.params == {"route": "protocols"}
    assert task.interval_sec == 21600  # 6h


def test_scheduler_includes_coingecko_tasks():
    """default_tasks 包含 CoinGecko coin_info 任务（核心币种，6h）。"""
    tasks = CollectionScheduler.default_tasks()
    names = [t.name for t in tasks]
    # 核心币种
    expected_coins = ("bitcoin", "ethereum", "uniswap", "chainlink", "arbitrum", "aave")
    for coin_id in expected_coins:
        task_name = f"coingecko_info_{coin_id}"
        assert task_name in names, f"缺少任务: {task_name}"
        task = next(t for t in tasks if t.name == task_name)
        assert task.category == "coin"
        assert task.source == "coingecko"
        assert task.params == {"route": "coin_info", "coin_id": coin_id}
        assert task.interval_sec == 21600  # 6h


def test_scheduler_includes_yfinance_stock_info_tasks():
    """default_tasks 包含 yfinance stock_info 任务（核心美股，6h）。"""
    tasks = CollectionScheduler.default_tasks()
    names = [t.name for t in tasks]
    expected_stocks = ("NVDA", "AAPL", "MSFT")
    for symbol in expected_stocks:
        task_name = f"yfinance_stock_info_{symbol.lower()}"
        assert task_name in names, f"缺少任务: {task_name}"
        task = next(t for t in tasks if t.name == task_name)
        assert task.category == "finance"
        assert task.source == "yfinance"
        assert task.params == {"route": "stock_info", "symbol": symbol}
        assert task.interval_sec == 21600  # 6h


def test_scheduler_new_tasks_count():
    """Phase A4 新增任务总数 = 1(defillama_protocols) + 4(coingecko) + 3(yfinance) = 8。"""
    tasks = CollectionScheduler.default_tasks()
    new_names = [
        "defillama_protocols",
        "coingecko_info_bitcoin",
        "coingecko_info_ethereum",
        "coingecko_info_uniswap",
        "coingecko_info_chainlink",
        "yfinance_stock_info_nvda",
        "yfinance_stock_info_aapl",
        "yfinance_stock_info_msft",
    ]
    names = [t.name for t in tasks]
    for n in new_names:
        assert n in names, f"缺少任务: {n}"


# ---------------------------------------------------------------------------
# Phase B 续：BDSM + per-protocol fees 注册
# ---------------------------------------------------------------------------


def test_dispatcher_registers_bdsm_collectors():
    """BDSM 6 个原生采集器应注册在 ("bdsm", "<裸名>")。"""
    dc = DataCenter()
    collectors = set(dc.list_collectors())
    for src in ("uniswap", "pump", "hype", "aave", "circle", "solana"):
        assert ("bdsm", src) in collectors, f"缺少采集器: bdsm/{src}"


def test_scheduler_includes_bdsm_tasks():
    """default_tasks 包含 6 个 BDSM 任务：source 用裸名，category=bdsm，24h。"""
    tasks = CollectionScheduler.default_tasks()
    for src in ("uniswap", "pump", "hype", "aave", "circle", "solana"):
        name = f"bdsm_{src}"
        task = next((t for t in tasks if t.name == name), None)
        assert task is not None, f"缺少任务: {name}"
        assert task.category == "bdsm"
        assert task.source == src
        assert task.params == {}
        assert task.interval_sec == 86400


def test_scheduler_includes_defillama_protocol_fees_tasks():
    """default_tasks 包含 per-protocol fees 任务（24h）。"""
    tasks = CollectionScheduler.default_tasks()
    for proto in ("uniswap", "aave", "pump", "hyperliquid", "arbitrum"):
        name = f"defillama_fees_{proto}"
        task = next((t for t in tasks if t.name == name), None)
        assert task is not None, f"缺少任务: {name}"
        assert task.category == "chain"
        assert task.source == "defillama"
        assert task.params == {"route": "protocol_fees", "protocol": proto}
        assert task.interval_sec == 86400
