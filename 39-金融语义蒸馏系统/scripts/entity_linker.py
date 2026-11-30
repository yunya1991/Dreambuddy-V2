# -*- coding: utf-8 -*-
"""新闻实体链接（symbol 标注）— 别名表 + 权威 universe 白名单，零 token。

SPEC: docs/SPEC-20261130-新闻多维标签与事件分类体系.md §4.6

硬约束（设计即契约）：
  1. 未通过 universe 校验的大写 token **禁止**成为标的（CEO/ATM/NBA 之类一律丢弃）。
  2. ``MACRO`` 不是标的：宏观新闻返回空 entities + ``scope="macro"``。
  3. 产物缺失 FAIL-OPEN：universe 读不到时返回空结果，不抛异常。

universe 结构::

    {"version": "2026-11-30", "symbols": {
        "NVDA": {"name": "NVIDIA", "asset_class": "equity_us",
                 "exchange": "NASDAQ", "aliases": ["英伟达", "nvidia"]},
        ...}}
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

DEFAULT_UNIVERSE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "configs", "news_universe.json"
)

MAX_ENTITIES = 8
CJK_MIN_LEN = 2
CJK_MAX_LEN = 8

# 常见英文单词/金融缩写：即使撞上 universe 代号也不当标的（避免 CEO/ATM 类误判）
_TOKEN_STOPWORDS = frozenset("""
    THE AND FOR ARE BUT NOT YOU ALL ANY CAN HAS HAD WAS ARE OUR OUT ONE TWO NEW NOW
    KEY SEE ITS HIS HER WHO WHY HOW WHAT WHEN WHERE WHICH THIS THAT THESE THOSE
    AT BE BY DO GO IF IN IS IT ME MY NO OF ON OR SO TO UP US WE PM AM
    CEO CFO CTO COO IPO ICO IEO ETF ETFS AI API URL URI GDP CPI PPI PCE FOMC SEC FED
    ECB BOJ PBOC IMF OPEC WTO WHO EU UN UK US CN HK JP
    EPS PE ROE ROI TVL APY APR YOY QOQ MOM Q1 Q2 Q3 Q4 H1 H2 GPU CPU NPU ASIC
    RSI MACD KDJ BOLL EMA SMA ATH ATL FUD FOMO WSB KYC AML NFT DAO DEX CEX DCA
    """.split())

_EXPLICIT_PATTERNS = (
    # $BTC / $AAPL
    (re.compile(r"\$([A-Za-z][A-Za-z0-9.]{0,11})"), 0.98),
    # BTC-USDT
    (re.compile(r"\b([A-Z0-9]{2,12})-USDT\b"), 0.97),
    # (600519.SH) / 600519.SH / 00700.HK
    (re.compile(r"\b([0-9]{6}\.(?:SH|SZ|BJ|HK))\b"), 0.98),
    # 600519 裸代码（A 股）
    (re.compile(r"(?<![0-9])([0-9]{6})(?![0-9])"), 0.82),
    # NVDA.US / NASDAQ:NVDA
    (re.compile(r"\b(?:NASDAQ|NYSE|AMEX)\s*[:：]\s*([A-Z]{1,6})\b"), 0.96),
    (re.compile(r"\b([A-Z]{1,6})\.(?:US|O|N)\b"), 0.94),
)

_ASCII_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9.\-]{0,19}")


class EntityLinker:
    """别名 → 标的映射器（不可变索引，可复用）。"""

    def __init__(self, universe: dict[str, Any] | None = None):
        self.version = ""
        self._meta: dict[str, dict] = {}
        self._alias_lower: dict[str, str] = {}
        self._cjk_alias: dict[str, str] = {}
        self._cjk_maxlen = CJK_MIN_LEN
        self._load(universe if isinstance(universe, dict) else {})

    # ── 构建 ──────────────────────────────────────────────
    def _load(self, universe: dict[str, Any]) -> None:
        self.version = str(universe.get("version") or "")
        symbols = universe.get("symbols")
        if not isinstance(symbols, dict):
            return
        alias_hits: dict[str, set[str]] = {}
        for symbol, meta in symbols.items():
            if not isinstance(meta, dict):
                continue
            sym = str(symbol).strip()
            if not sym:
                continue
            self._meta[sym] = {
                "name": str(meta.get("name") or sym),
                "asset_class": str(meta.get("asset_class") or ""),
                "exchange": str(meta.get("exchange") or ""),
            }
            aliases = [sym] + [str(a) for a in (meta.get("aliases") or []) if str(a).strip()]
            for alias in aliases:
                a = alias.strip()
                if not a:
                    continue
                if not _has_cjk(a) and len(a) < 2:  # 单字母别名噪音极大（A/T/C）
                    continue
                alias_hits.setdefault(a.lower(), set()).add(sym)

        # 歧义别名（同一别名指向多个标的）直接丢弃，避免误标
        for alias, syms in alias_hits.items():
            if len(syms) != 1:
                continue
            sym = next(iter(syms))
            self._alias_lower[alias] = sym
            if _has_cjk(alias) and CJK_MIN_LEN <= len(alias) <= CJK_MAX_LEN:
                self._cjk_alias[alias] = sym
                self._cjk_maxlen = max(self._cjk_maxlen, len(alias))

    @classmethod
    def from_path(cls, path: str | os.PathLike | None = None) -> "EntityLinker":
        target = str(path or DEFAULT_UNIVERSE_PATH)
        try:
            with open(target, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except (OSError, json.JSONDecodeError, ValueError):
            payload = {}
        return cls(payload if isinstance(payload, dict) else {})

    # ── 链接 ──────────────────────────────────────────────
    def link(self, title: str, body: str = "") -> list[dict]:
        title = str(title or "")
        body = str(body or "")
        found: dict[str, dict] = {}

        def add(sym: str, confidence: float, evidence: str, pos: int) -> None:
            if sym not in self._meta:
                return
            prev = found.get(sym)
            if prev is not None and prev["confidence"] >= confidence:
                return
            meta = self._meta[sym]
            role = "subject" if evidence == "title" and pos < 24 else "mentioned"
            found[sym] = {
                "symbol": sym,
                "name": meta["name"],
                "asset_class": meta["asset_class"],
                "exchange": meta["exchange"],
                "role": role,
                "confidence": round(float(confidence), 3),
                "evidence": evidence,
            }

        # ① 显式代码 / 简称（最高置信）
        for text, evidence in ((title, "title"), (body, "body")):
            if not text:
                continue
            for pattern, conf in _EXPLICIT_PATTERNS:
                for m in pattern.finditer(text):
                    raw = m.group(1)
                    for cand in _candidates(raw):
                        add(cand, conf, "explicit" if evidence == "title" else "body", m.start())

        # ② 中文别名窗口扫描（一次线性，避免 8000×N 子串爆炸）
        if self._cjk_alias:
            for text, evidence in ((title, "title"), (body, "body")):
                if not text:
                    continue
                n = len(text)
                for i in range(n):
                    for length in range(CJK_MIN_LEN, self._cjk_maxlen + 1):
                        if i + length > n:
                            break
                        sym = self._cjk_alias.get(text[i : i + length])
                        if sym:
                            add(sym, 0.90, evidence, i)

        # ③ 英文 token：别名表命中 0.88；universe 代号 0.85（须过停用词）
        for text, evidence in ((title, "title"), (body, "body")):
            if not text:
                continue
            for m in _ASCII_TOKEN_RE.finditer(text):
                token = m.group(0)
                low = token.lower()
                upper = token.upper()
                if upper in _TOKEN_STOPWORDS:  # 先过停用词：AI/ONE/US 等不进标的
                    continue
                if low in self._alias_lower:
                    add(self._alias_lower[low], 0.88, evidence, m.start())
                    continue
                if upper in self._meta and len(upper) >= 2:
                    add(upper, 0.85, evidence, m.start())

        ents = sorted(found.values(), key=lambda e: -e["confidence"])  # 稳定排序：同分保留命中顺序
        return ents[:MAX_ENTITIES]

    def entity_of(
        self,
        symbol: str,
        role: str = "mentioned",
        confidence: float = 0.6,
        evidence: str = "upstream",
    ) -> dict:
        """按 canonical 代号构造实体（上游 symbols 兜底用；未知代码保留但不算资产类别）。"""
        sym = str(symbol or "").strip()
        meta = self._meta.get(sym)
        if meta is None:
            return {
                "symbol": sym,
                "name": sym,
                "asset_class": "",
                "exchange": "",
                "role": role,
                "confidence": confidence,
                "evidence": evidence,
            }
        return {
            "symbol": sym,
            "name": meta["name"],
            "asset_class": meta["asset_class"],
            "exchange": meta["exchange"],
            "role": role,
            "confidence": confidence,
            "evidence": evidence,
        }

    @staticmethod
    def symbols_of(entities: list[dict]) -> list[str]:
        return [e["symbol"] for e in entities or [] if isinstance(e, dict) and e.get("symbol")]

    @staticmethod
    def scope_of(entities: list[dict]) -> str:
        n = len([e for e in entities or [] if isinstance(e, dict)])
        if n == 0:
            return "macro"
        return "single" if n == 1 else "multi"


# ── 内部工具 ──────────────────────────────────────────────
def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _candidates(raw: str) -> list[str]:
    """显式片段 → 可能的 canonical symbol 候选。"""
    s = raw.strip()
    if not s:
        return []
    out = [s.upper(), s]
    if re.fullmatch(r"[0-9]{6}", s):
        out.extend([f"{s}.SH", f"{s}.SZ", f"{s}.BJ"])
    return list(dict.fromkeys(out))


_DEFAULT: EntityLinker | None = None


def get_default() -> EntityLinker:
    """进程内缓存的默认 linker（universe 缺失时为空实例，FAIL-OPEN）。"""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = EntityLinker.from_path(
            os.environ.get("NEWS_UNIVERSE_PATH") or DEFAULT_UNIVERSE_PATH
        )
    return _DEFAULT
