"""E2E 链路回归（阶段三）：39 build_hot_news → 29 NewsEventSource。

用 2026-12-03 比特币大跌当日的真实密码学事件形态（内嵌 fixture，不依赖外部数据文件），
叠加 B1 多 origin 镜像行，断言全链路：
  B2：importance 对 crypto/密码学术语加成 → 密码学事件进 top50
  B3：跨 origin 同事件合并 → source_count≥2 → corroboration≥0.815
  29：systemic 密码学事件经矩阵产生 crypto short target，strength≥0.75，degraded=False

SPEC: 29-事件驱动策略系统/docs/SPEC-29密码学安全事件与摄取健康-v0.1.md（B2/B3 本轮提升）
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

NOW = datetime(2026, 12, 3, 13, 0, 0, tzinfo=timezone.utc)

_GSE_PATH = (
    Path(__file__).resolve().parents[2]
    / "39-金融语义蒸馏系统"
    / "scripts"
    / "gen_semantic_events.py"
)


def _load_gse():
    spec = importlib.util.spec_from_file_location("gse_e2e_under_test", _GSE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sem_row(
    trace_id,
    title,
    *,
    minutes_ago=60,
    origin="jin10",
    etype="macro_other",
    topic=None,
    symbols=None,
    sentiment=None,
):
    """模拟 semantic_events.jsonl 的一行（标题在 term/raw，origin 决定 source_count）。"""
    ts = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "term": title[:80],
        "raw": title,
        "timestamp": ts,
        "source": "events.jsonl",  # _collect_rows 硬要求；source_count 由 origin 去重
        "origin": origin,
        "symbol": (symbols or ["MACRO"])[0],
        "symbols": symbols or [],
        "topic": topic,
        "event": {"type": etype, "surprise": None},
        "sentiment": (
            sentiment
            if sentiment is not None
            else {"score": -0.6, "confidence": 0.9, "model": "finbert", "half_life_h": 24}
        ),
        "trace_id": trace_id,
    }


def _realistic_1203_rows():
    """12-03 真实形态：几条密码学事件（jin10 单 origin）+ 一堆高分宏观噪声占满榜单。"""
    rows = []
    # 关键密码学事件（标题保留官方/联合声明触发词，模拟真实 jin10 快讯）
    crypto_events = [
        (
            "nsa1",
            "美国国家安全局罕见警告，敦促政府机构和企业立即加快加密技术升级",
            300,
            "crypto_reg",
            [],
        ),
        (
            "nsa2",
            "1. 美国国家安全局敦促立即升级加密技术",
            420,
            "crypto_reg",
            ["US100", "US500", "XAG"],
        ),
        (
            "bsi",
            "德国联邦信息安全局（BSI）：无法可靠排除现有密码技术面临风险的可能性",
            240,
            "other",
            [],
        ),
        ("espt", "西班牙和葡萄牙研究采用抗量子加密技术保护支付系统", 60, "crypto_reg", []),
        (
            "amzn",
            "亚马逊、苹果、微软等巨头联署 敦促加速后量子密码升级",
            200,
            "tech_ai",
            ["AMZN", "AAPL", "MSFT", "GOOGL", "ORCL"],
        ),
    ]
    for tid, title, mins, topic, syms in crypto_events:
        rows.append(_sem_row(tid, title, minutes_ago=mins, topic=topic, symbols=syms))
    # 高分宏观噪声：distinct symbol 互不合并，占满 top50，验证 crypto 保留位与排序加成
    for i in range(55):
        rows.append(
            _sem_row(
                f"macro{i}",
                f"美联储官员{i}号讲话释放政策信号",
                minutes_ago=40,
                etype="rate_decision",
                topic="macro_monetary",
                symbols=[f"M{i}"],
                sentiment={"score": 0.9, "confidence": 0.9, "model": "finbert", "half_life_h": 24},
            )
        )
    return rows


def _inject_b1_mirrors(rows, gse):
    """对关键密码学事件注入 B1 中文源（odaily_newsflash / cointelegraph_cn）镜像行。

    镜像标题保留官方触发词（BSI/国安/政府/联合声明/科技巨头），保证簇代表不论取自
    真实行还是镜像行，cryptography_risk_severity 都判 systemic → 29 产方向。
    """
    targets = [
        ("美国国家安全局", "美国国家安全局警告 政府与企业须立即加快加密技术升级"),
        ("BSI", "德国联邦信息安全局（BSI）建议 迅速且系统地向抗量子密码技术过渡"),
        ("西班牙和葡萄牙", "西班牙与葡萄牙央行联合声明 采用抗量子加密技术保护支付系统"),
        ("亚马逊", "亚马逊苹果微软等科技巨头联合声明 敦促加快后量子密码升级"),
    ]
    mirrors = []
    for kw, mtitle in targets:
        src = next(r for r in rows if kw in (r.get("term") or r.get("raw") or ""))
        for j, origin in enumerate(("odaily_newsflash", "cointelegraph_cn")):
            m = dict(src)  # shallow 足够：顶层字段替换，嵌套 sentiment 复用
            m["origin"] = origin
            m["source"] = "events.jsonl"
            m["trace_id"] = src["trace_id"] + f"-{origin}"
            title = mtitle if origin == "odaily_newsflash" else mtitle + "（外媒跟进）"
            m["raw"] = title
            m["term"] = title[:80]
            dt = datetime.fromisoformat(src["timestamp"].replace("Z", "+00:00"))
            m["timestamp"] = (dt + timedelta(minutes=15 * (j + 1))).strftime("%Y-%m-%dT%H:%M:%SZ")
            mirrors.append(m)
    return rows + mirrors


def test_e2e_crypto_chain_produces_short_target():
    gse = _load_gse()
    rows = _inject_b1_mirrors(_realistic_1203_rows(), gse)

    payload = gse.build_hot_news(rows, now=NOW, top_n=50)
    top = payload["top"]

    # B2：密码学事件进 top50 且 boost>0
    crypto_top = [
        it
        for it in top
        if any(
            k in (it.get("title") or "") for k in ("密码", "量子", "加密", "BSI", "国安", "亚马逊")
        )
    ]
    assert crypto_top, "B2 失效：密码学事件未进 top50"
    assert any(
        (it.get("parts") or {}).get("crypto_boost", 0) > 0 for it in crypto_top
    ), "B2 失效：未见 crypto_boost"

    # B3：存在跨源合并的 crypto 簇，source_count≥2 → corroboration≥0.815
    merged = [it for it in top if it.get("source_count", 1) >= 2]
    crypto_merged = [
        it
        for it in merged
        if any(
            k in (it.get("title") or "") for k in ("密码", "量子", "加密", "BSI", "国安", "亚马逊")
        )
    ]
    assert crypto_merged, "B3 失效：无 crypto 簇跨源合并"
    assert any(
        gse.corroboration_from_source_count(it["source_count"]) >= 0.815 for it in crypto_merged
    ), "B3 失效：合并后 corroboration 未达 0.815"

    # 29：systemic 密码学事件 → crypto short target strength≥0.75，不降级
    from event_driven.news_event_source import NewsEventSource

    track = NewsEventSource().aggregate(top, now=NOW)
    assert not track.degraded, f"29 降级：{track.degraded_reason}"
    shorts = [
        (b, t) for b, t in track.targets.items() if "crypto" in b.lower() and t.direction == "short"
    ]
    assert (
        shorts
    ), f"29 未产 crypto short target，实际 targets={ {k: v.direction for k, v in track.targets.items()} }"
    assert any(
        s >= 0.75 for _, s in [(b, t.strength) for b, t in shorts]
    ), f"crypto short strength 未达 0.75：{[(b, t.strength) for b, t in shorts]}"
