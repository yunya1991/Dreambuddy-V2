"""预测市场 → 29 资产桶的确定性种子映射（SPEC-29 v0.2 §17.5）。

定位
----
纯函数、无 I/O。只做「市场文本 → topic 资产桶」的确定性规则映射，
产出可写入 19 ``pm_market_links`` 的字段规格：

* 强规则 ``confidence >= 0.8`` → ``status='active'``（可被 19 检索命中）；
* 弱规则 ``0.6 <= confidence < 0.8`` → ``status='candidate'``（仅候选，不参与证据）；
* ``< 0.6`` 或未命中 → 不产出（宁缺勿造）。

硬约束
------
* 目标桶取值必须来自 29 ``EXPOSURE_BUCKETS``，禁止自造资产名；
* 不做标题模糊匹配打分，只认关键词表（``method=rules:v1``）；
* 不写 ``available_at``/``valid_from`` 以外的时钟，时钟由调用方注入。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from .event_asset_matrix import EXPOSURE_BUCKETS

__all__ = [
    "RULES_VERSION",
    "ACTIVE_MIN",
    "CANDIDATE_MIN",
    "BUCKET_RULES",
    "classify_text",
    "build_link_specs",
    "dedupe_key_for",
    "payload_hash_for",
]

RULES_VERSION = "rules:v1"
ACTIVE_MIN = 0.8
CANDIDATE_MIN = 0.6
MAX_TARGETS = 2


@dataclass(frozen=True)
class BucketRule:
    """一条确定性规则：命中任一关键词即给该桶一个固定置信度。"""

    bucket: str
    confidence: float
    keywords: tuple[str, ...]


BUCKET_RULES: tuple[BucketRule, ...] = (
    BucketRule(
        "crypto_l1l2",
        0.9,
        (
            "bitcoin",
            "btc",
            "ethereum",
            " eth ",
            "ether ",
            "solana",
            " xrp",
            "dogecoin",
            "litecoin",
            "cardano",
            "crypto",
            "cryptocurrency",
            "blockchain",
            "digital asset",
        ),
    ),
    BucketRule(
        "crypto_l3l4",
        0.85,
        (
            "defi",
            "uniswap",
            "aave",
            "lido",
            "layer 2",
            "layer-2",
            "arbitrum",
            "altcoin",
            "memecoin",
            "airdrop",
        ),
    ),
    BucketRule(
        "rates_credit",
        0.9,
        (
            "fomc",
            "federal reserve",
            "fed ",
            " fed",
            "interest rate",
            "rate cut",
            "rate hike",
            "basis point",
            " bps",
            "powell",
            "ecb",
            "boj",
            "treasury yield",
            "bond yield",
            "10-year",
        ),
    ),
    BucketRule(
        "rates_credit",
        0.8,
        (
            " cpi",
            "inflation",
            " ppi",
            " pce",
            "unemployment",
            "payroll",
            "nonfarm",
            "jobless",
        ),
    ),
    BucketRule(
        "precious_metal",
        0.9,
        ("gold", "silver", "xau", "bullion", "platinum", "palladium"),
    ),
    BucketRule(
        "energy",
        0.9,
        ("oil", "wti", "brent", "opec", "natural gas", "crude"),
    ),
    BucketRule(
        "industrial_metal",
        0.85,
        ("copper", "aluminum", "aluminium", "nickel", "lithium", "iron ore"),
    ),
    BucketRule(
        "fx",
        0.85,
        ("dollar", "dxy", "euro", " yen", "yuan", "currency", "exchange rate"),
    ),
    BucketRule(
        "us_index",
        0.85,
        ("s&p", "s&p 500", "nasdaq", "dow jones", "sp500", "wall street", "stock market"),
    ),
    BucketRule(
        "us_stock",
        0.85,
        (
            "nvidia",
            "tesla",
            "apple",
            "microsoft",
            "amazon",
            "meta platforms",
            "alphabet",
            "openai",
        ),
    ),
    BucketRule(
        "cn_equity",
        0.85,
        ("china", "chinese", "csi 300", "shanghai composite", "a-share", "hang seng"),
    ),
    BucketRule(
        "us_etf",
        0.8,
        (" etf", "spot bitcoin etf", "spot ether etf"),
    ),
    BucketRule(
        "us_index",
        0.7,
        ("recession", " gdp", "soft landing"),
    ),
)


def _keyword_hit(text: str, keyword: str) -> bool:
    """短词用词边界，含空格/符号的词用子串，避免 ``eth`` 命中 ``method``。"""
    token = keyword.strip().lower()
    if not token:
        return False
    if not re.fullmatch(r"[a-z0-9]+", token):
        return token in text
    # 纯字母数字词必须整词命中，避免 defi 命中 defined / oil 命中 boil。
    return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", text) is not None


def classify_text(text: str) -> list[tuple[str, float]]:
    """返回 ``[(bucket, confidence), ...]``，按置信度降序、最多 ``MAX_TARGETS`` 个。"""
    blob = f" {str(text or '').lower()} "
    if not blob.strip():
        return []
    hits: dict[str, tuple[float, int]] = {}
    for index, rule in enumerate(BUCKET_RULES):
        if not any(_keyword_hit(blob, keyword) for keyword in rule.keywords):
            continue
        previous = hits.get(rule.bucket)
        if previous is None or rule.confidence > previous[0]:
            hits[rule.bucket] = (rule.confidence, index)
    ordered = sorted(hits.items(), key=lambda item: (-item[1][0], item[1][1]))
    return [(bucket, confidence) for bucket, (confidence, _index) in ordered][:MAX_TARGETS]


def _status_for(confidence: float) -> str:
    return "active" if confidence >= ACTIVE_MIN else "candidate"


def dedupe_key_for(market_uid: str, bucket: str, valid_from: datetime) -> str:
    """同一天同市场同桶只保留一条（重跑幂等）。"""
    return f"{RULES_VERSION}|{market_uid}|topic|{bucket}|{valid_from.date().isoformat()}"


def payload_hash_for(market_uid: str, bucket: str, confidence: float, method: str) -> str:
    payload = json.dumps(
        {
            "market_uid": market_uid,
            "target_type": "topic",
            "target_id": bucket,
            "confidence": round(float(confidence), 4),
            "method": method,
            "rules_version": RULES_VERSION,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_link_specs(
    market_uid: str,
    text: str,
    *,
    valid_from: datetime,
    rules_version: str = RULES_VERSION,
) -> list[dict]:
    """把一个市场映射为 0..2 条可写库的 link 规格（不含 venue/source_market_id）。"""
    specs: list[dict] = []
    method = f"{rules_version}:keyword"
    for bucket, confidence in classify_text(text):
        if confidence < CANDIDATE_MIN:
            continue
        specs.append(
            {
                "target_type": "topic",
                "target_id": bucket,
                "relation": "about",
                "confidence": round(confidence, 4),
                "method": method,
                "status": _status_for(confidence),
                "dedupe_key": dedupe_key_for(market_uid, bucket, valid_from),
                "payload_hash": payload_hash_for(market_uid, bucket, confidence, method),
            }
        )
    return specs


def market_text(*parts: Iterable[str | None]) -> str:
    """拼接用于规则的文本（question / event_title / description / source_category）。"""
    return " ".join(str(part) for part in parts if part)


assert all(
    rule.bucket in EXPOSURE_BUCKETS for rule in BUCKET_RULES
), "映射桶必须属于 EXPOSURE_BUCKETS"
