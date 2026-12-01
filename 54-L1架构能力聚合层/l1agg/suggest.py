# -*- coding: utf-8 -*-
"""SPEC-54e P0：L1 会话级联想推荐（确定性、可解释、无幻觉）。

设计来源（详见 SPEC-54e v0.3 §3.4–§3.6）：
  - 两阶段接口：generate_candidates（图邻接 + 结果派生）→ rank_candidates（RRF + MMR），
    继承 YouTube 两阶段「候选生成 / 排序」分离（Covington et al., RecSys 2016）。
  - 名次融合：RRF score(d)=Σ_r 1/(k+r(d))，k=60（Cormack et al., SIGIR 2009）。
  - 多样性重排：MMR = argmax[λ·Sim1 − (1−λ)·max Sim2]，λ=0.7（Carbonell & Goldstein, 1998）。
  - 维度降权：idf(d)=ln(1+N/n_d)（implicit 的 TF-IDF/BM25 思想；对应 ES MLT 的 max_doc_freq）。

纪律（硬约束）：
  * 纯函数、无 I/O：不读时钟/文件/数据库/网络；可用性与派生信息由调用方注入。
  * 不调用 LLM；不写库；不产生交易信号。
  * 输出字节级可复现：所有排序并列按 (intent, entity, id) 字典序，score 统一 round(...,6)。

规模否决记录：Amazon 需离线相似表是因为百万级商品 × 上亿用户；本系统 98×8=784 条边，
构建耗时微秒级，故**不做离线表、不加缓存、不加向量索引**（faiss/milvus 明确拒绝）。
"""

from __future__ import annotations

import hashlib
import math
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .hooks import label_of, short_of

# ---- 图与排序常量（全部来自 SPEC-54e §3.5，改动需同步 SPEC）----
RRF_K = 60
HOP_DECAY = 0.7
MAX_HOPS = 2
MMR_LAMBDA = 0.7
DEFAULT_LIMIT = 3
MAX_ASKED = 50
SCORE_DIGITS = 6

# 维度定义（顺序即确定性优先级）：dimension -> (intent, label 模板, query 模板)
_DIMENSIONS: Tuple[Tuple[str, str], ...] = (
    ("compare", "leader_compare"),
    ("correlation", "top_correlation"),
    ("persistence", "persistence_strength"),
    ("news", "event_listing"),
    ("price", "price_query"),
    ("fundamental", "fundamental_valuation"),
    ("event", "calendar_event"),
    ("series", "metric_series"),
    ("deep_article", "deep_article_search"),
)
_DIM_INTENT = dict(_DIMENSIONS)
_DIM_INTENT["prediction_market"] = "prediction_market_search"
_DIM_ORDER = {d: i for i, (d, _) in enumerate(_DIMENSIONS)}
_DIM_ORDER["prediction_market"] = len(_DIM_ORDER)

PREDICTION_MARKET_ASSOCIATION_INTENTS = frozenset(
    {"event_listing", "event_analysis", "calendar_event"}
)

_AVAIL_SCORE = {"ready": 1.0, "stale": 0.3, "missing": 0.0}

_INTENT_DIM = {
    "price_query": "price",
    "leader_compare": "compare",
    "top_correlation": "correlation",
    "persistence_strength": "persistence",
    "event_listing": "news",
    "fundamental_valuation": "fundamental",
    "calendar_event": "event",
    "event_analysis": "event",
    "metric_series": "series",
    "deep_article_search": "deep_article",
    "prediction_market_hotlist": "prediction_market",
    "prediction_market_search": "prediction_market",
    "prediction_market_detail": "prediction_market",
    "prediction_market_history": "prediction_market",
}


def _score_round(value: float) -> float:
    return round(float(value), SCORE_DIGITS)


def _sort_pair_key(item: Mapping[str, object]) -> Tuple[str, str, str]:
    return (str(item["intent"]), str(item["entity"]), str(item["id"]))


def _relevance(hop: int) -> float:
    if hop > MAX_HOPS:
        return 0.0
    return HOP_DECAY**hop


def _label(dimension: str, symbol: str, *, metric: str = "", peer: str = "") -> Tuple[str, str]:
    """维度 → (chip 短文案, 可执行 query)。query 必须能被 L1 执行器消费。"""
    short = short_of(symbol)
    peer_short = short_of(peer) if peer else ""
    name = label_of(symbol)
    if dimension == "compare":
        return (
            f"对比{short}与{peer_short or '赛道龙头'}涨跌幅",
            f"对比{short}和{peer_short or 'BTC'}的涨跌幅",
        )
    if dimension == "correlation":
        return (f"与{short}相关性最高的指标", f"与{short}相关性最高的指标")
    if dimension == "persistence":
        return (f"{short}趋势延续性强度", f"{short}趋势延续性强度")
    if dimension == "news":
        return (f"{short}最近 24 小时新闻", f"{short}最新新闻")
    if dimension == "price":
        return (f"{name}当前价格", f"查询{short}价格")
    if dimension == "fundamental":
        return (f"{short}基本面估值", f"{short}基本面估值")
    if dimension == "event":
        return (f"{short}相关经济事件", f"{short}相关经济事件")
    if dimension == "series":
        return (f"{metric}近 30 日走势", f"{metric}近30日走势")
    if dimension == "deep_article":
        return (f"{short}相关深度文章", f"{short}深度文章")
    if dimension == "prediction_market":
        return (f"{short}相关预测市场", f"{symbol.upper()} 相关预测市场")
    return (short, short)


def _reason(current: Mapping[str, object], dimension: str, hop: int) -> str:
    """固定模板理由（不调用 LLM），必须能回溯到本轮结果事实。"""
    intent = str(current.get("intent") or "")
    if hop >= 1 and intent == "top_correlation" and dimension == "series":
        return "相关性 Top1 指标适合看时间序列，验证是否只是同期巧合"
    if hop >= 1 and intent == "persistence_strength" and dimension == "news":
        return "趋势延续性偏强，需要消息面交叉验证"
    if hop >= 1 and intent == "price_query" and dimension == "persistence":
        return "看完价格，需要判断这段涨跌是趋势还是噪声"
    if dimension == "deep_article":
        return "看多篇长文的不同观点，与涌现结论交叉参考（仅展示）"
    if intent and dimension == _INTENT_DIM.get(intent):
        return "同维度延伸，补充上一轮结论的边界"
    return "与本轮实体直接相关，可作为下一步核对"


_SUBJECT_DIMENSIONS = ("news", "event", "deep_article")
# 美股主题：用已回填 3 年日线的龙头池做实体，而非退化为「只有新闻」
STOCK_SUBJECT = "美股"
DEFAULT_STOCK_POOL: Tuple[str, ...] = ("NVDA", "AAPL", "MSFT")
_DIM_INTENT["ranking"] = "stock_ranking"
# 宏观维度：日历走 calendar_event，CPI 走 metric_series（均已验证可执行）
_DIM_INTENT["calendar"] = "calendar_event"
_DIM_INTENT["macro"] = "metric_series"


def _ranking_candidate(subject: str, status: str) -> Dict[str, object]:
    return {
        "id": f"sug:stock_ranking:{subject}:ranking",
        "kind": "next_question",
        "intent": "stock_ranking",
        "dimension": "ranking",
        "entity": subject,
        "label": f"{subject}龙头排名",
        "query": f"{subject}龙头排名",
        "reason": "先看当前龙头，再决定关注哪只标的",
        "hop": 0,
        "availability": status,
        "availability_score": _AVAIL_SCORE.get(status, 0.0),
        "novelty_base": 1.0,
        "swap": False,
        "evidence_ref": f"availability:ranking={status}",
    }


def _subject_label(dimension: str, subject: str) -> Tuple[str, str]:
    """市场主题（美股/港股/黄金等）的 chip 文案：只推该市场的新闻与事件。"""
    if dimension == "news":
        return (f"{subject}最近 24 小时新闻", f"{subject}最新新闻")
    if dimension == "event":
        return (f"{subject}相关经济事件", f"{subject}相关经济事件")
    if dimension == "deep_article":
        return (f"{subject}相关深度文章", f"{subject}深度文章")
    return (subject, subject)


def generate_candidates(
    symbol: str,
    *,
    current: Mapping[str, object],
    derived: Optional[Mapping[str, object]] = None,
    availability: Optional[Mapping[str, str]] = None,
    peer: Optional[str] = None,
    leader: Optional[str] = None,
    subject: Optional[str] = None,
) -> List[Dict[str, object]]:
    """候选生成：能力×实体邻接（hop≤2）+ 本轮结果派生。纯函数，无 I/O。

    availability: dimension -> ready|stale|missing；缺省或 missing 一律不生成候选。
    derived: {"top_metric": str} —— 相关性 Top1 指标，用于派生 series 候选。
    """
    sym = (symbol or "").upper() or "BTC"
    avail = dict(availability or {})
    derived = dict(derived or {})
    peer_sym = (peer or "BTC").upper()

    out: List[Dict[str, object]] = []
    seen = set()

    # 非加密市场主题（美股/港股/黄金等）：只推该市场的新闻与事件，
    # 避免「问美股却推荐比特币」；实体即主题名，去重靠 (intent, subject)。
    if subject:
        subj = str(subject).strip()
        if not subj:
            return out

        def _push(
            dimension: str,
            entity: str,
            *,
            reason: str,
            peer_arg: str = "",
            label: str = "",
            query: str = "",
        ) -> None:
            status = avail.get(dimension, "missing")
            if status == "missing":
                return
            intent = _DIM_INTENT[dimension]
            chip, auto_query = _label(dimension, entity, peer=peer_arg)
            chip = label or chip
            query = query or auto_query
            out.append(
                {
                    "id": f"sug:{intent}:{entity.upper()}:{dimension}",
                    "kind": "next_question",
                    "intent": intent,
                    "dimension": dimension,
                    "entity": entity.upper(),
                    "label": chip,
                    "query": query,
                    "reason": reason,
                    "hop": 0,
                    "availability": status,
                    "availability_score": _AVAIL_SCORE.get(status, 0.0),
                    "novelty_base": 1.0,
                    "swap": False,
                    "evidence_ref": f"availability:{dimension}={status}",
                }
            )

        if subj == STOCK_SUBJECT:
            leader_sym, runner_sym = DEFAULT_STOCK_POOL[0], DEFAULT_STOCK_POOL[1]
            # 刚问完新闻就不再推「龙头新闻」，把坑位让给日历/宏观/对比
            if str(current.get("intent") or "") != "event_listing":
                _push("news", leader_sym, reason=f"{leader_sym}是{STOCK_SUBJECT}龙头，先看消息面")
            _push(
                "deep_article",
                subj,
                reason="多篇长文提供不同思路（仅展示，不构成结论）",
                label="美股相关深度文章",
                query="美股深度文章",
            )
            _push(
                "compare",
                leader_sym,
                peer_arg=runner_sym,
                reason="同赛道龙头与次龙头对比，判断相对强弱",
            )
            _push("persistence", leader_sym, reason="看龙头这段上涨是趋势还是噪声")
            _push(
                "calendar",
                subj,
                reason="美股短期波动常由经济数据事件驱动，先看日历",
                label="美国经济日历（本周）",
                query="美国经济日历",
            )
            _push(
                "macro",
                subj,
                reason="CPI 是美股利率预期的核心输入",
                label="美国 CPI 最新值",
                query="美国CPI最新值",
            )
            rank_status = avail.get("ranking", "missing")
            if rank_status != "missing":
                out.append(_ranking_candidate(subj, rank_status))
            out.sort(key=lambda c: (_DIM_ORDER.get(str(c["dimension"]), 99),) + _sort_pair_key(c))
            return out

        if subj == "宏观":
            _push(
                "calendar",
                subj,
                reason="先看本周经济数据事件",
                label="美国经济日历（本周）",
                query="美国经济日历",
            )
            _push(
                "macro",
                subj,
                reason="CPI 反映通胀与利率预期",
                label="美国 CPI 最新值",
                query="美国CPI最新值",
            )
            # 宏观数据的落点是美股：补一条美股消息面，避免只停留在指标本身
            _push(
                "news",
                STOCK_SUBJECT,
                reason="宏观数据最终作用于美股，看消息面如何定价",
                label="美股最近 24 小时新闻",
                query="美股最新新闻",
            )
            _push(
                "deep_article",
                subj,
                reason="多篇长文提供不同思路（仅展示，不构成结论）",
                label="宏观相关深度文章",
                query="宏观深度文章",
            )
            out.sort(key=lambda c: (_DIM_ORDER.get(str(c["dimension"]), 99),) + _sort_pair_key(c))
            return out

        for dimension in _SUBJECT_DIMENSIONS:
            status = avail.get(dimension, "missing")
            if status == "missing":
                continue
            intent = _DIM_INTENT[dimension]
            chip, query = _subject_label(dimension, subj)
            out.append(
                {
                    "id": f"sug:{intent}:{subj}:{dimension}",
                    "kind": "next_question",
                    "intent": intent,
                    "dimension": dimension,
                    "entity": subj,
                    "label": chip,
                    "query": query,
                    "reason": (
                        f"与{subj}直接相关的消息面"
                        if dimension == "news"
                        else f"{subj}的关键宏观事件"
                    ),
                    "hop": 0,
                    "availability": status,
                    "availability_score": _AVAIL_SCORE.get(status, 0.0),
                    "novelty_base": 1.0,
                    "swap": False,
                    "evidence_ref": f"availability:{dimension}={status}",
                }
            )
        return out

    def _add(
        dimension: str,
        entity: str,
        *,
        hop: int,
        novelty_base: float = 1.0,
        swap: bool = False,
        metric: str = "",
        peer_override: Optional[str] = None,
    ) -> None:
        intent = _DIM_INTENT.get(dimension)
        status = avail.get(dimension, "missing")
        if not intent or status == "missing":
            return
        key = (intent, entity.upper(), dimension)
        if key in seen:
            return
        seen.add(key)
        peer_arg = peer_sym if peer_override is None else peer_override
        chip, query = _label(dimension, entity, metric=metric, peer=peer_arg)
        out.append(
            {
                "id": f"sug:{intent}:{entity.upper()}:{dimension}",
                "kind": "next_question",
                "intent": intent,
                "dimension": dimension,
                "entity": entity.upper(),
                "label": chip,
                "query": query,
                "reason": _reason(current, dimension, hop),
                "hop": hop,
                "availability": status,
                "availability_score": _AVAIL_SCORE.get(status, 0.0),
                "novelty_base": novelty_base,
                "swap": bool(swap),
                "evidence_ref": f"availability:{dimension}={status}",
            }
        )

    # 1) 基础边：当前实体 × 8 维度（由可用性门控过滤）
    for dimension, _intent in _DIMENSIONS:
        _add(dimension, sym, hop=0)
    if str(current.get("intent") or "") in PREDICTION_MARKET_ASSOCIATION_INTENTS:
        _add("prediction_market", sym, hop=0)

    # 2) 实体换位边：同一维度换实体一次（换资产联想，排除与基础边重复的 compare）
    cur_dim = _INTENT_DIM.get(str(current.get("intent") or ""))
    if cur_dim and cur_dim != "compare" and peer_sym != sym:
        _add(cur_dim, peer_sym, hop=1, novelty_base=0.6, swap=True, peer_override=sym)

    # 3) 结果派生边（hop=1，必须能回溯到本轮数据）
    top_metric = str(derived.get("top_metric") or "").strip()
    if top_metric:
        _add("series", top_metric, hop=1, metric=top_metric)
    if str(current.get("intent") or "") in {"persistence_strength", "price_query"}:
        _add("news", sym, hop=1)
    if str(current.get("intent") or "") in {"persistence_strength", "event_listing"}:
        _add("event", sym, hop=1)
    if str(current.get("intent") or "") == "price_query":
        _add("persistence", sym, hop=1)
    if str(current.get("intent") or "") == "event_listing":
        _add("fundamental", sym, hop=1)
    if str(current.get("intent") or "") in {
        "persistence_strength",
        "price_query",
        "event_listing",
    }:
        _add("deep_article", sym, hop=1)

    out.sort(key=lambda c: (_DIM_ORDER.get(str(c["dimension"]), 99),) + _sort_pair_key(c))
    return out


def _rank_list(items: Sequence[Mapping[str, object]], field: str) -> Dict[str, int]:
    ordered = sorted(items, key=lambda c: (-float(c[field]),) + _sort_pair_key(c))
    return {str(c["id"]): idx for idx, c in enumerate(ordered, start=1)}


def _similarity(a: Mapping[str, object], b: Mapping[str, object]) -> float:
    if a["dimension"] == b["dimension"]:
        return 1.0
    if a["intent"] == b["intent"]:
        return 0.8
    if a["entity"] == b["entity"]:
        return 0.3
    return 0.0


def rank_candidates(
    candidates: Sequence[Mapping[str, object]],
    *,
    current: Optional[Mapping[str, object]] = None,
    asked: Iterable[Sequence[str]] = (),
    limit: int = DEFAULT_LIMIT,
    lam: float = MMR_LAMBDA,
    scorer: str = "rrf",
) -> List[Dict[str, object]]:
    """三路名次 → RRF 融合 → MMR 重排 → 配额校验。纯函数，无 I/O。"""
    cur_intent = str((current or {}).get("intent") or "")
    cur_entity = str((current or {}).get("entity") or "").upper()

    asked_set = {(str(i), str(e).upper()) for i, e in list(asked)[:MAX_ASKED]}

    pool: List[Dict[str, object]] = []
    for c in candidates:
        if c.get("availability") == "missing":
            continue
        if float(c.get("availability_score") or 0.0) <= 0:
            continue
        if (str(c["intent"]), str(c["entity"]).upper()) in asked_set:
            continue
        if (
            cur_intent
            and cur_entity
            and (str(c["intent"]) == cur_intent and str(c["entity"]).upper() == cur_entity)
        ):
            continue
        pool.append(dict(c))

    if not pool or limit <= 0:
        return []

    # 维度 IDF（候选池内计算；均匀时 idf_norm≡1，退化安全）
    total = len(pool)
    counts: Dict[str, int] = {}
    for c in pool:
        counts[str(c["dimension"])] = counts.get(str(c["dimension"]), 0) + 1
    idf = {d: math.log(1.0 + total / n) for d, n in counts.items()}
    max_idf = max(idf.values()) if idf else 1.0
    for c in pool:
        dim = str(c["dimension"])
        c["idf_norm"] = 1.0 if max_idf <= 0 else idf[dim] / max_idf
        c["novelty"] = float(c.get("novelty_base") or 1.0) * float(c["idf_norm"])
        c["relevance"] = _relevance(int(c.get("hop") or 0))

    if scorer == "linear":
        for c in pool:
            c["base"] = (
                0.35 * float(c["novelty"])
                + 0.35 * float(c["relevance"])
                + 0.20 * float(c["availability_score"])
                + 0.10
            )
    else:
        r_rel = _rank_list(pool, "relevance")
        r_avail = _rank_list(pool, "availability_score")
        r_nov = _rank_list(pool, "novelty")
        for c in pool:
            cid = str(c["id"])
            c["base"] = (
                1.0 / (RRF_K + r_rel[cid])
                + 1.0 / (RRF_K + r_avail[cid])
                + 1.0 / (RRF_K + r_nov[cid])
            )

    max_base = max(float(c["base"]) for c in pool)
    for c in pool:
        c["s_norm"] = float(c["base"]) / max_base if max_base > 0 else 0.0

    # MMR 贪心
    selected: List[Dict[str, object]] = []
    remaining = list(pool)
    while remaining and len(selected) < limit:
        best = None
        best_key = None
        for c in remaining:
            penalty = max((_similarity(c, s) for s in selected), default=0.0)
            mmr = lam * float(c["s_norm"]) - (1.0 - lam) * penalty
            key = (-mmr, str(c["intent"]), str(c["entity"]), str(c["id"]))
            if best_key is None or key < best_key:
                best, best_key = c, key
        assert best is not None
        selected.append(best)
        remaining.remove(best)

    # 配额：维度数 <2 时用池中「新维度」候选替换末位
    if len({str(c["dimension"]) for c in selected}) < 2:
        picked_ids = {str(c["id"]) for c in selected}
        dims = {str(c["dimension"]) for c in selected}
        for c in sorted(remaining, key=lambda x: (-float(x["s_norm"]),) + _sort_pair_key(x)):
            if str(c["dimension"]) not in dims and str(c["id"]) not in picked_ids:
                if selected:
                    selected[-1] = c
                break

    out: List[Dict[str, object]] = []
    for c in selected:
        out.append(
            {
                "id": c["id"],
                "kind": c.get("kind", "next_question"),
                "intent": c["intent"],
                "dimension": c["dimension"],
                "entity": c["entity"],
                "label": c["label"],
                "query": c["query"],
                "reason": c["reason"],
                "score": _score_round(float(c["s_norm"])),
                "availability": c["availability"],
                "evidence_ref": c["evidence_ref"],
            }
        )
    return out


def build_suggestions(
    symbol: str,
    *,
    current: Mapping[str, object],
    asked: Iterable[Sequence[str]] = (),
    derived: Optional[Mapping[str, object]] = None,
    availability: Optional[Mapping[str, str]] = None,
    peer: Optional[str] = None,
    leader: Optional[str] = None,
    limit: int = DEFAULT_LIMIT,
    scorer: str = "rrf",
    subject: Optional[str] = None,
) -> List[Dict[str, object]]:
    """编排壳：生成 + 排序。供执行器 / 路由调用。"""
    cands = generate_candidates(
        symbol,
        current=current,
        derived=derived,
        availability=availability,
        peer=peer,
        leader=leader,
        subject=subject,
    )
    return rank_candidates(cands, current=current, asked=asked, limit=limit, scorer=scorer)


def pair_correlation_candidate(symbol: str, peer: str) -> Dict[str, object]:
    """成对滚动相关候选（对比结果的追问主位）。

    涨跌幅只说明同期强弱，滚动相关才回答「联动是否稳定」，因此对比答案后
    优先给出这一条；query 必须能被 `stat_query`（D-A11）直接执行。
    """
    sym = (symbol or "").upper()
    other = (peer or "").upper()
    if not sym or not other or other == sym:
        return {}
    short, peer_short = short_of(sym), short_of(other)
    return {
        "id": f"sug:stat_query:{sym}:pair_corr",
        "kind": "next_question",
        "intent": "stat_query",
        "dimension": "pair_corr",
        "entity": sym,
        "label": f"看{short}与{peer_short}的滚动相关",
        "query": f"{short}和{peer_short}的滚动相关",
        "reason": "涨跌幅只说明同期强弱，滚动相关才刻画联动是否稳定",
        "score": 1.0,
        "availability": "ready",
        "evidence_ref": "availability:pair_corr=ready",
    }


def escalation_candidate(
    *,
    reason: str,
    question: str,
    entity: Optional[str] = None,
    has_model: bool = True,
    missing_capability: str = "unknown",
) -> Dict[str, object]:
    """L2 升级候选（纯函数）。不自动切换、不扣积分；点击后才调用大模型。"""
    digest = hashlib.sha1((question or "").encode("utf-8")).hexdigest()[:8]
    sym = (entity or "").upper()
    return {
        "id": f"esc:{reason}:{digest}",
        "kind": "escalate_l2",
        "dimension": "escalation",
        "entity": sym,
        "label": "让大模型分析这个问题" if has_model else "开启 AI Agent 让大模型分析",
        "query": question or "",
        "reason": f"当前确定性能力没有覆盖该问题（{reason}）",
        "missing_capability": missing_capability,
        "l1_reason": reason,
        "action": {"type": "enable_agent_and_resend" if has_model else "configure_model"},
        "score": 1.0,
        "availability": "requires_model",
        "evidence_ref": f"route_signal:{reason}",
    }
