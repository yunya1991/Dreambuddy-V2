# -*- coding: utf-8 -*-
"""构建新闻实体 universe 快照（news_universe.json）— 离线快照 + 定期同步。

SPEC: docs/SPEC-20261130-新闻多维标签与事件分类体系.md §4.6

数据源（每个源 FAIL-OPEN，单源失败不阻塞）：
  · OKX 现货 instruments          → crypto（USDT 计价基础币）
  · SEC company_tickers.json      → equity_us（仅保留精选大盘股白名单）
  · 东方财富 沪深300成分           → equity_cn
  · 东方财富 港股总市值前 100       → equity_hk
  · 40 域 asset_classes.py        → commodity / fx / index / rates / us_stock / us_etf
  · 3.1-FRONTEND/scripts/entity_aliases.json → 已有别名（补齐）
  · 内置中文别名种子                → 美股/加密/指数/商品/中港简称

用法：
  python3 build_news_universe.py                 # 联网同步并覆盖写 data/news_universe.json
  python3 build_news_universe.py --offline       # 只用现有快照 + 内置别名（零网络）
  python3 build_news_universe.py --out /tmp/u.json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import time
import urllib.request

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SYS_DIR = os.path.dirname(_THIS_DIR)
_REPO = os.path.dirname(_SYS_DIR)
OUT_PATH = os.path.join(_SYS_DIR, "configs", "news_universe.json")
ALIASES_PATH = os.path.join(_REPO, "3.1-FRONTEND", "scripts", "entity_aliases.json")
ASSET_CLASSES_PATH = os.path.join(_REPO, "40-周期神经网络系统", "asset_classes.py")

UA = "DreamBuddy-News-Universe/1.0 (research; contact: ops@dreambuddy.local)"
TIMEOUT = 20

# ── 精选美股（中国财经媒体高频提及；SEC 名录中不存在则自动跳过）──
US_TICKERS = """
AAPL MSFT NVDA GOOGL AMZN META TSLA AVGO TSM AMD INTC MU QCOM TXN AMAT LRCX KLAC MRVL
DELL IBM CSCO ORCL CRM ADBE NFLX UBER ABNB PLTR SNOW MSTR COIN HOOD SOFI PYPL V MA AXP
JPM BAC GS MS WFC C SCHW BLK BRK.B UNH JNJ PFE MRK ABBV LLY TMO ABT DHR CAT DE BA GE
RTX LMT NOC GD MMM HON UPS FDX XOM CVX COP SLB OXY KO PEP PG WMT COST TGT HD LOW MCD
SBUX NKE DIS CMCSA T VZ TMUS BABA PDD JD BIDU NTES TCOM NIO XPEV LI FUTU TIGR EDU
YUMC MNSO BIDU BIDU
""".split()

CN_ALIASES_US = {
    "AAPL": ["苹果", "苹果公司"],
    "MSFT": ["微软"],
    "NVDA": ["英伟达", "黄仁勋"],
    "GOOGL": ["谷歌", "Alphabet"],
    "AMZN": ["亚马逊"],
    "META": ["脸书", "Facebook"],
    "TSLA": ["特斯拉", "马斯克"],
    "AVGO": ["博通"],
    "TSM": ["台积电"],
    "AMD": ["超威", "AMD公司"],
    "INTC": ["英特尔"],
    "MU": ["美光", "美光科技"],
    "QCOM": ["高通"],
    "NFLX": ["奈飞", "Netflix"],
    "ORCL": ["甲骨文"],
    "CRM": ["赛富时"],
    "ADBE": ["Adobe"],
    "IBM": ["IBM公司"],
    "CSCO": ["思科"],
    "JPM": ["摩根大通"],
    "BAC": ["美国银行"],
    "GS": ["高盛"],
    "MS": ["摩根士丹利"],
    "C": ["花旗", "花旗集团"],
    "BRK.B": ["伯克希尔", "巴菲特"],
    "UNH": ["联合健康"],
    "JNJ": ["强生"],
    "PFE": ["辉瑞"],
    "MRK": ["默沙东"],
    "LLY": ["礼来"],
    "XOM": ["埃克森美孚"],
    "CVX": ["雪佛龙"],
    "KO": ["可口可乐"],
    "PEP": ["百事", "百事可乐"],
    "WMT": ["沃尔玛"],
    "COST": ["好市多"],
    "MCD": ["麦当劳"],
    "SBUX": ["星巴克"],
    "NKE": ["耐克"],
    "DIS": ["迪士尼"],
    "BA": ["波音"],
    "CAT": ["卡特彼勒"],
    "BABA": ["阿里巴巴ADR"],
    "PDD": ["拼多多"],
    "JD": ["京东ADR"],
    "BIDU": ["百度"],
    "NIO": ["蔚来"],
    "XPEV": ["小鹏汽车"],
    "LI": ["理想汽车"],
    "FUTU": ["富途"],
    "COIN": ["Coinbase"],
    "MSTR": ["微策略", "MicroStrategy"],
    "PLTR": ["Palantir"],
    "UBER": ["优步"],
}

CN_ALIASES_CRYPTO = {
    "BTC": ["比特币", "大饼"],
    "ETH": ["以太坊", "以太币"],
    "SOL": ["索拉纳", "Solana"],
    "XRP": ["瑞波", "瑞波币"],
    "DOGE": ["狗狗币"],
    "BNB": ["币安币"],
    "ADA": ["艾达币", "Cardano"],
    "DOT": ["波卡", "Polkadot"],
    "AVAX": ["雪崩", "Avalanche"],
    "LINK": ["链环", "Chainlink"],
    "LTC": ["莱特币"],
    "TRX": ["波场", "Tron"],
    "SHIB": ["柴犬币"],
    "PEPE": ["佩佩币"],
    "SUI": ["Sui公链"],
    "ARB": ["Arbitrum"],
    "OP": ["Optimism"],
    "TON": ["Toncoin"],
    "ATOM": ["Cosmos"],
    "UNI": ["Uniswap"],
    "AAVE": ["Aave"],
    "WIF": ["dogwifhat"],
}

CN_ALIASES_MACRO = {
    "XAU": ["黄金", "金价", "现货黄金", "沪金", "期金", "纽约期金", "伦敦金"],
    "XAG": ["白银", "银价", "现货白银", "沪银", "期银", "纽约期银"],
    "XPT": ["铂金", "现货铂金"],
    "XPD": ["钯金"],
    "XCU": ["铜价", "伦铜", "沪铜", "精铜"],
    "CL": ["原油", "WTI", "美油", "油价", "沪油"],
    "BZ": ["布伦特", "布油"],
    "NG": ["天然气", "液化天然气"],
    "US500": ["标普500", "标普"],
    "US100": ["纳斯达克100", "纳指"],
    "US30": ["道指", "道琼斯"],
    "JP225": ["日经225", "日经"],
    "KR200": ["韩国综合指数"],
    "DXY": ["美元指数"],
    "TLT": ["美债", "长期美债"],
    "HSI": ["恒生指数", "恒指"],
    "HSTECH": ["恒生科技指数"],
    "000300.SH": ["沪深300"],
    "000001.SH": ["上证指数", "沪指", "上证综指", "沪综指"],
    "399006.SZ": ["创业板指"],
    "000688.SH": ["科创50"],
    "000905.SH": ["中证500"],
    "399001.SZ": ["深证成指"],
    "SPY": ["标普500ETF"],
    "QQQ": ["纳指ETF"],
}

# 中港简称（canonical 必须存在于 CSI300/港股/指数集合，否则作为额外标的自建）
CN_ALIASES_CNHK = {
    "600519.SH": ["贵州茅台", "茅台"],
    "300750.SZ": ["宁德时代", "宁王"],
    "000858.SZ": ["五粮液"],
    "601398.SH": ["工商银行", "工行"],
    "601939.SH": ["建设银行", "建行"],
    "601288.SH": ["农业银行", "农行"],
    "601988.SH": ["中国银行", "中行"],
    "600036.SH": ["招商银行", "招行"],
    "601318.SH": ["中国平安", "平安"],
    "600030.SH": ["中信证券"],
    "300059.SZ": ["东方财富"],
    "601012.SH": ["隆基绿能", "隆基"],
    "600276.SH": ["恒瑞医药"],
    "603259.SH": ["药明康德"],
    "688981.SH": ["中芯国际"],
    "002594.SZ": ["比亚迪"],
    "002475.SZ": ["立讯精密"],
    "601138.SH": ["工业富联"],
    "000333.SZ": ["美的集团", "美的"],
    "000651.SZ": ["格力电器", "格力"],
    "000002.SZ": ["万科"],
    "601857.SH": ["中国石油"],
    "600028.SH": ["中国石化", "中石化"],
    "601088.SH": ["中国神华"],
    "601899.SH": ["紫金矿业"],
    "600900.SH": ["长江电力"],
    "600941.SH": ["中国移动"],
    "601728.SH": ["中国电信"],
    "600050.SH": ["中国联通"],
    "002415.SZ": ["海康威视"],
    "000725.SZ": ["京东方"],
    "00700.HK": ["腾讯", "腾讯控股"],
    "09988.HK": ["阿里巴巴", "阿里", "淘宝"],
    "03690.HK": ["美团"],
    "01810.HK": ["小米", "小米集团"],
    "09618.HK": ["京东集团"],
    "09999.HK": ["网易"],
    "01024.HK": ["快手"],
    "01211.HK": ["比亚迪股份"],
    "00981.HK": ["中芯国际H股"],
    "01398.HK": ["工商银行H股"],
}

CLASS_MAP = {
    "crypto": "crypto",
    "precious_metal": "commodity",
    "industrial_metal": "commodity",
    "energy": "commodity",
    "us_index": "index",
    "apac_index": "index",
    "us_etf": "equity_us",
    "us_stock": "equity_us",
    "fx": "fx",
    "rates_credit": "rates",
}

US_NAME_SUFFIX = re.compile(
    r"\s+(?:inc|incorporated|corp|corporation|co|company|ltd|limited|plc|holdings?|"
    r"group|the|class\s+[a-z]|ordinary shares?|common stock)\b\.?$",
    re.IGNORECASE,
)


def _get_json(url: str, retries: int = 3, backoff: float = 1.5) -> dict | list:
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8", "ignore"))
        except Exception as e:  # noqa: BLE001  FAIL-OPEN
            last = e
            time.sleep(backoff * (attempt + 1))
    raise last  # type: ignore[misc]


def _name_aliases(title: str) -> list[str]:
    """官方英文名 → 别名变体（去后缀、首词）。"""
    out: list[str] = []
    name = str(title or "").strip()
    if not name:
        return out
    out.append(name)
    trimmed = US_NAME_SUFFIX.sub("", name).strip()
    if trimmed and trimmed.lower() != name.lower():
        out.append(trimmed)
    head = trimmed.split(",")[0].strip()
    if 3 <= len(head) <= 30 and head.lower() not in {a.lower() for a in out}:
        out.append(head)
    return out


def fetch_okx_crypto() -> dict[str, dict]:
    data = _get_json("https://www.okx.com/api/v5/public/instruments?instType=SPOT")
    out: dict[str, dict] = {}
    for row in (data or {}).get("data", []) if isinstance(data, dict) else []:
        base = str(row.get("baseCcy") or "").upper()
        quote = str(row.get("quoteCcy") or "").upper()
        if not base or quote not in ("USDT", "USDC"):
            continue
        if re.search(r"(3L|3S|5L|5S)$", base):
            continue
        out.setdefault(
            base,
            {"name": base, "asset_class": "crypto", "exchange": "CRYPTO", "aliases": []},
        )
    return out


def fetch_sec_us() -> dict[str, dict]:
    data = _get_json("https://www.sec.gov/files/company_tickers.json")
    rows = data.values() if isinstance(data, dict) else []
    by_ticker: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").strip().upper()
        if ticker:
            by_ticker[ticker] = str(row.get("title") or ticker)
    out: dict[str, dict] = {}
    for ticker in US_TICKERS:
        title = by_ticker.get(ticker)
        if not title:
            continue
        out[ticker] = {
            "name": title,
            "asset_class": "equity_us",
            "exchange": "US",
            "aliases": _name_aliases(title),
        }
    return out


def _eastmoney(fs: str, fields: str, limit: int, fid: str = "f20") -> list[dict]:
    """东方财富列表接口（单页上限 100，内部翻页；多域名轮换 + 退避重试）。"""
    out: list[dict] = []
    page_size = 100
    page = 1
    hosts = ("push2", "82.push2", "push2delay")
    while len(out) < limit and page <= 10:
        data = None
        for host in hosts:
            url = (
                f"https://{host}.eastmoney.com/api/qt/clist/get"
                f"?pn={page}&pz={page_size}&po=1&np=1&fltt=2&invt=2&fid={fid}&fs={fs}&fields={fields}"
            )
            try:
                data = _get_json(url, retries=2, backoff=1.2)
                break
            except Exception:  # noqa: BLE001  换域名重试
                continue
        diff = ((data or {}).get("data") or {}).get("diff") if isinstance(data, dict) else None
        rows = [x for x in (diff or []) if isinstance(x, dict)]
        if not rows:
            break
        out.extend(rows)
        if len(rows) < page_size:
            break
        page += 1
        time.sleep(0.3)
    return out[:limit]


def fetch_a_sina(limit: int = 800) -> dict[str, dict]:
    """新浪 A 股总市值前 N（东财被限流时的主用源；node=hs_a 已按市值降序）。"""
    out: dict[str, dict] = {}
    page_size = 100
    page = 1
    while len(out) < limit and page <= 12:
        url = (
            "http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
            "Market_Center.getHQNodeData"
            f"?page={page}&num={page_size}&sort=mktcap&asc=0&node=hs_a&symbol=&_s_r_a=page"
        )
        rows = _get_json(url, retries=2, backoff=1.0)
        if not isinstance(rows, list) or not rows:
            break
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = str(row.get("code") or "")
            name = str(row.get("name") or "").strip()
            if not re.fullmatch(r"[0-9]{6}", code) or not name:
                continue
            suffix = "SH" if code[0] == "6" else "SZ"
            symbol = f"{code}.{suffix}"
            out.setdefault(
                symbol,
                {
                    "name": name,
                    "asset_class": "equity_cn",
                    "exchange": "SSE" if suffix == "SH" else "SZSE",
                    "aliases": _cn_name_aliases(name),
                },
            )
        if len(rows) < page_size:
            break
        page += 1
        time.sleep(0.25)
    return out


def fetch_a_top(limit: int = 800) -> dict[str, dict]:
    try:
        rows = fetch_a_sina(limit)
        if rows:
            return rows
    except Exception as e:  # noqa: BLE001
        print(f"[WARN] 新浪 A 股失败，转东财: {e}")
    return fetch_a_eastmoney(limit)


def fetch_a_eastmoney(limit: int = 800) -> dict[str, dict]:
    """A 股总市值前 N（东方财富，备用源）。"""
    out: dict[str, dict] = {}
    fs = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
    for row in _eastmoney(fs, "f12,f14", limit):
        code = str(row.get("f12") or "")
        name = str(row.get("f14") or "").strip()
        if not re.fullmatch(r"[0-9]{6}", code) or not name:
            continue
        suffix = "SH" if code[0] == "6" else "SZ"
        symbol = f"{code}.{suffix}"
        out[symbol] = {
            "name": name,
            "asset_class": "equity_cn",
            "exchange": "SSE" if suffix == "SH" else "SZSE",
            "aliases": _cn_name_aliases(name),
        }
    return out


def fetch_csi300() -> dict[str, dict]:
    """兼容旧调用：沪深300 成分。"""
    out: dict[str, dict] = {}
    for row in _eastmoney("b:BK0500", "f12,f14", 300, fid="f12"):
        code = str(row.get("f12") or "")
        name = str(row.get("f14") or "").strip()
        if not re.fullmatch(r"[0-9]{6}", code) or not name:
            continue
        suffix = "SH" if code[0] == "6" else "SZ"
        symbol = f"{code}.{suffix}"
        out[symbol] = {
            "name": name,
            "asset_class": "equity_cn",
            "exchange": "SSE" if suffix == "SH" else "SZSE",
            "aliases": _cn_name_aliases(name),
        }
    return out


def _cn_name_aliases(name: str) -> list[str]:
    """中文公司名 → 别名变体（去 股份/集团/控股 等后缀）。"""
    out = [name]
    for suffix in ("股份有限公司", "有限公司", "股份", "集团", "控股"):
        if name.endswith(suffix) and len(name) - len(suffix) >= 2:
            out.append(name[: -len(suffix)])
            break
    return list(dict.fromkeys(out))


def fetch_hk_top(limit: int = 100) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in _eastmoney("m:116+t:3", "f12,f14,f20", limit):
        code = str(row.get("f12") or "")
        name = str(row.get("f14") or "").strip()
        if not re.fullmatch(r"0[0-9]{4}", code) or not name:
            continue
        symbol = f"{code}.HK"
        out[symbol] = {
            "name": name,
            "asset_class": "equity_hk",
            "exchange": "HKEX",
            "aliases": [name],
        }
    return out


def load_40_universe() -> dict[str, dict]:
    try:
        spec = importlib.util.spec_from_file_location("asset_classes_40", ASSET_CLASSES_PATH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        classes = getattr(mod, "ASSET_CLASSES", {})
    except Exception:  # noqa: BLE001  FAIL-OPEN
        return {}
    out: dict[str, dict] = {}
    for cls, meta in (classes or {}).items():
        asset_class = CLASS_MAP.get(cls)
        if not asset_class:
            continue
        members = list(meta.get("members") or [])
        if meta.get("leader") and meta["leader"] not in members:
            members.insert(0, meta["leader"])
        for symbol in members:
            sym = str(symbol).strip().upper()
            if not sym:
                continue
            out.setdefault(
                sym,
                {
                    "name": sym,
                    "asset_class": asset_class,
                    "exchange": "OKX" if asset_class == "crypto" else "GLOBAL",
                    "aliases": [],
                },
            )
    return out


def extra_indices() -> dict[str, dict]:
    return {
        "HSI": {"name": "恒生指数", "asset_class": "index", "exchange": "HKEX", "aliases": []},
        "HSTECH": {
            "name": "恒生科技指数",
            "asset_class": "index",
            "exchange": "HKEX",
            "aliases": [],
        },
        "US30": {
            "name": "道琼斯工业指数",
            "asset_class": "index",
            "exchange": "GLOBAL",
            "aliases": [],
        },
        "000300.SH": {"name": "沪深300", "asset_class": "index", "exchange": "SSE", "aliases": []},
        "000001.SH": {"name": "上证指数", "asset_class": "index", "exchange": "SSE", "aliases": []},
        "399006.SZ": {
            "name": "创业板指",
            "asset_class": "index",
            "exchange": "SZSE",
            "aliases": [],
        },
        "000688.SH": {"name": "科创50", "asset_class": "index", "exchange": "SSE", "aliases": []},
        "000905.SH": {"name": "中证500", "asset_class": "index", "exchange": "SSE", "aliases": []},
        "399001.SZ": {
            "name": "深证成指",
            "asset_class": "index",
            "exchange": "SZSE",
            "aliases": [],
        },
    }


# 港股核心标的种子（东财/新浪列表接口不稳定，用精选清单保证主流行情可标注）
HK_SEED: dict[str, tuple[str, list[str]]] = {
    "00700.HK": ("腾讯控股", ["腾讯", "腾讯控股"]),
    "09988.HK": ("阿里巴巴-W", ["阿里巴巴", "阿里", "淘宝"]),
    "03690.HK": ("美团-W", ["美团"]),
    "01810.HK": ("小米集团-W", ["小米", "小米集团"]),
    "09618.HK": ("京东集团-SW", ["京东集团"]),
    "09999.HK": ("网易-S", ["网易"]),
    "01024.HK": ("快手-W", ["快手"]),
    "01211.HK": ("比亚迪股份", ["比亚迪H股"]),
    "00981.HK": ("中芯国际", ["中芯国际H股"]),
    "01398.HK": ("工商银行H股", ["工行H股"]),
    "00939.HK": ("建设银行H股", ["建行H股"]),
    "01288.HK": ("农业银行H股", ["农行H股"]),
    "03988.HK": ("中国银行H股", ["中行H股"]),
    "03968.HK": ("招商银行H股", ["招行H股"]),
    "02318.HK": ("中国平安H股", ["平安H股"]),
    "00883.HK": ("中国海洋石油", ["中海油"]),
    "00857.HK": ("中国石油股份", ["中石油H股"]),
    "00386.HK": ("中国石油化工股份", ["中石化H股"]),
    "01088.HK": ("中国神华H股", ["神华H股"]),
    "02899.HK": ("紫金矿业H股", ["紫金H股"]),
    "02020.HK": ("安踏体育", ["安踏"]),
    "02331.HK": ("李宁", ["李宁公司"]),
    "01093.HK": ("石药集团", ["石药"]),
    "01177.HK": ("中国生物制药", ["中生制药"]),
    "02269.HK": ("药明生物", ["药明生物技术"]),
    "06160.HK": ("百济神州", ["百济神州H股"]),
    "09888.HK": ("百度集团-SW", ["百度集团"]),
    "09961.HK": ("携程集团-S", ["携程"]),
    "09868.HK": ("小鹏汽车-W", ["小鹏汽车"]),
    "02015.HK": ("理想汽车-W", ["理想汽车"]),
    "09866.HK": ("蔚来-SW", ["蔚来汽车"]),
    "00005.HK": ("汇丰控股", ["汇丰"]),
    "00388.HK": ("香港交易所", ["港交所"]),
    "02388.HK": ("中银香港", ["中银香港"]),
    "02628.HK": ("中国人寿H股", ["国寿H股"]),
    "00941.HK": ("中国移动H股", ["中移动H股"]),
    "00728.HK": ("中国电信H股", ["中电信H股"]),
    "01109.HK": ("华润置地", ["华润置地"]),
    "00016.HK": ("新鸿基地产", ["新鸿基"]),
    "00001.HK": ("长和", ["长和集团"]),
    "00027.HK": ("银河娱乐", ["银河娱乐集团"]),
    "01928.HK": ("金沙中国", ["金沙中国有限公司"]),
    "00291.HK": ("华润啤酒", ["华润啤酒"]),
    "02319.HK": ("蒙牛乳业", ["蒙牛"]),
}


def extra_hk() -> dict[str, dict]:
    return {
        symbol: {
            "name": name,
            "asset_class": "equity_hk",
            "exchange": "HKEX",
            "aliases": list(aliases),
        }
        for symbol, (name, aliases) in HK_SEED.items()
    }


def load_legacy_aliases() -> dict[str, list[str]]:
    try:
        with open(ALIASES_PATH, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if isinstance(payload, dict):
            return {str(k): [str(a) for a in v] for k, v in payload.items() if isinstance(v, list)}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def merge_aliases(universe: dict[str, dict], alias_map: dict[str, list[str]]) -> None:
    for symbol, aliases in alias_map.items():
        meta = universe.get(symbol)
        if not meta:
            continue
        merged = list(dict.fromkeys(list(meta.get("aliases") or []) + list(aliases or [])))
        meta["aliases"] = merged


def build(offline: bool = False) -> dict:
    # 以现有快照为底：任一网络源失败也不会丢已有标的（幂等、可重复执行）
    universe: dict[str, dict] = dict(_load_existing())

    def absorb(source: dict[str, dict], label: str) -> None:
        for sym, meta in source.items():
            universe.setdefault(sym, meta)
        print(f"[OK] {label}: {len(source)}")

    if not offline:
        try:
            absorb(fetch_okx_crypto(), "OKX crypto")
        except Exception as e:  # noqa: BLE001
            print(f"[WARN] OKX 失败，跳过: {e}")
        try:
            absorb(fetch_sec_us(), "SEC us_stock")
        except Exception as e:  # noqa: BLE001
            print(f"[WARN] SEC 失败，跳过: {e}")
        try:
            absorb(fetch_a_top(800), "Eastmoney A股 top800")
        except Exception as e:  # noqa: BLE001
            print(f"[WARN] A股 失败，跳过: {e}")
        try:
            absorb(fetch_hk_top(200), "Eastmoney HK top200")
        except Exception as e:  # noqa: BLE001
            print(f"[WARN] 港股 失败，跳过: {e}")
    else:
        print(f"[OK] 现有快照: {len(universe)}")

    absorb(load_40_universe(), "40域")
    absorb(extra_indices(), "指数")
    absorb(extra_hk(), "港股种子")

    # 中港简称：canonical 不存在则自建（保证别名可用）
    for symbol, aliases in CN_ALIASES_CNHK.items():
        meta = universe.get(symbol)
        if not meta:
            asset = "equity_hk" if symbol.endswith(".HK") else "equity_cn"
            meta = {
                "name": aliases[0],
                "asset_class": asset,
                "exchange": (
                    "HKEX"
                    if symbol.endswith(".HK")
                    else ("SSE" if symbol.endswith(".SH") else "SZSE")
                ),
                "aliases": [],
            }
            universe[symbol] = meta
        meta["aliases"] = list(dict.fromkeys(list(meta["aliases"]) + aliases))

    merge_aliases(universe, CN_ALIASES_US)
    merge_aliases(universe, CN_ALIASES_CRYPTO)
    merge_aliases(universe, CN_ALIASES_MACRO)
    merge_aliases(universe, load_legacy_aliases())

    # 只保留有名字的条目；同一 symbol 去空别名
    clean: dict[str, dict] = {}
    for sym, meta in universe.items():
        if not isinstance(meta, dict) or not meta.get("asset_class"):
            continue
        clean[sym] = {
            "name": str(meta.get("name") or sym),
            "asset_class": meta["asset_class"],
            "exchange": str(meta.get("exchange") or ""),
            "aliases": [a for a in dict.fromkeys(meta.get("aliases") or []) if a],
        }
    return {
        "version": time.strftime("%Y-%m-%d"),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": "okx+sec+eastmoney+40域+alias-seed",
        "count": len(clean),
        "symbols": clean,
    }


def _load_existing() -> dict[str, dict]:
    try:
        with open(OUT_PATH, "r", encoding="utf-8") as f:
            payload = json.load(f)
        symbols = payload.get("symbols") if isinstance(payload, dict) else None
        return symbols if isinstance(symbols, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true", help="只用现有快照 + 内置别名（零网络）")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    payload = build(offline=args.offline)
    out = args.out or OUT_PATH
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = f"{out}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, out)
    size = os.path.getsize(out)
    by_class: dict[str, int] = {}
    for meta in payload["symbols"].values():
        by_class[meta["asset_class"]] = by_class.get(meta["asset_class"], 0) + 1
    print(f"[DONE] {payload['count']} symbols / {size} B → {out}")
    print(f"[DIST] {by_class}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
