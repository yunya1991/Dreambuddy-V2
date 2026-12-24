"""reasoning_chain — 「问题 → 证据 → LLM」上层推理链路（SPEC-20261224 §3.4 / PLAN §10）。

职责边界（用户 2026-12-24 划界）：19 统一取数 → 29 检索包 → 决策包 → 本模块组 prompt
调 LLM。标注（65）不在本链路；本模块**只读** runtime/，不写任何生产表。

四条硬约束：

1. **证据与语言分离**：``evidence`` 永远是确定性产物（检索包 + 决策包裁剪），
   LLM 只负责组织语言。LLM 不可用 → ``answer_source="evidence_digest"``，
   照样返回全部证据 + 一段确定性摘要，不返回空回答（decision_packet 的 abstain 同理）。
2. **不融合、不反转**：``decision.verdict == "abstain"`` 时回答禁止给方向；
   system prompt 显式禁止，且模型若仍出现方向词，记 ``llm_direction_leak`` 以便审计
   （只记不改写，不静默洗稿）。
3. **引用可审计**：模型只能引用证据白名单里的 ``[EV-*]``；越界引用被丢弃并计入
   ``degraded: citation_dropped``。
4. **不猜事件**：问题匹配不到事件（或桶不唯一）时返回 ``mode="clarify"`` + 候选清单，
   由前端让用户点选，绝不默认挑一个「看起来像」的事件。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from event_driven.decision_packet import build_decision_packet
from event_driven.llm_client import LLMClient
from event_driven.retrieval_packet import build_retrieval_packet, resolve_as_of

__all__ = [
    "ANSWER_SCHEMA",
    "SYSTEM_PROMPT",
    "answer_question",
    "build_prompt",
    "default_forecasts_path",
    "load_targets",
    "resolve_target",
]

logger = logging.getLogger(__name__)

ANSWER_SCHEMA = "reasoning_answer.v1"
BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_FORECASTS = BASE_DIR / "runtime" / "cycle_forecasts.json"
DEFAULT_REGIME_SUMMARY = BASE_DIR / "runtime" / "cycle_regime_summary.json"

#: 方向词黑名单：verdict != confirm 时若回答里出现，记 ``llm_direction_leak``（只记不改）
_DIRECTION_WORDS = ("做多", "做空", "买入", "卖出", "加仓", "减仓", "建仓", "平仓", "long", "short")

#: 事件类型中文/英文别名（只用于问题匹配，不参与任何计权）
_EVENT_ALIASES: dict[str, tuple[str, ...]] = {
    "cpi": ("cpi", "通胀", "物价", "消费者物价", "inflation"),
    "nfp": ("nfp", "非农", "就业", "payroll", "失业率"),
    "fomc": ("fomc", "议息", "利率决议", "美联储", "加息", "降息", "fed"),
}

#: 资产桶别名（29 事件桶口径，与 40 域桶的映射在 retrieval_packet 内部处理）
_BUCKET_ALIASES: dict[str, tuple[str, ...]] = {
    "crypto_l1l2": ("btc", "eth", "加密", "crypto", "l1", "l2", "大饼", "主流币"),
    "crypto_l3l4": ("山寨", "alt", "l3", "l4", "sol"),
    "energy": ("原油", "能源", "oil", "wti", "brent", "energy"),
    "fx": ("汇率", "美元指数", "美元", "dxy", "fx", "欧元", "日元"),
    "us_etf": ("etf",),
    "us_index": ("指数", "标普", "纳指", "道指", "spx", "nasdaq", "index"),
    "us_stock": ("美股个股", "个股", "stock", "nvda", "aapl", "tsla"),
}

_CITE_RE = re.compile(r"\[(EV-[A-Za-z0-9_.\-]+)\]")

SYSTEM_PROMPT = (
    "你是事件驱动交易系统里的事件推理助手。规则（逐条硬约束）：\n"
    "1. 只能使用用户消息里给出的证据条目，禁止引入外部知识、禁止编造数值或事件；\n"
    "2. 引用证据必须写成 [EV-xxx]，EV id 只能取自证据清单，不得自造；\n"
    "3. 若裁决 verdict=abstain 或方向通道关闭（R2 未落地），必须明确说「本次弃权，不给方向」，"
    "禁止给出做多/做空/买卖建议；\n"
    "4. 缺失项按证据里的 degraded 原样说明，不要用 0 或「无影响」代替；\n"
    "5. 中文回答，先 3 句以内的结论，再分行列证据引用；不要输出表格。"
)


# ── 时间与目标加载 ───────────────────────────────────────────────


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    if len(text) == 10:
        text += "T00:00:00+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return (
        moment.replace(tzinfo=timezone.utc)
        if moment.tzinfo is None
        else moment.astimezone(timezone.utc)
    )


def default_forecasts_path() -> Path:
    return DEFAULT_FORECASTS


def load_targets(path: str | Path | None = None) -> list[dict[str, Any]]:
    """事件来源：默认 ``runtime/cycle_forecasts.json`` 的未发生事件。"""
    source = Path(path) if path else DEFAULT_FORECASTS
    if not source.is_file():
        return []
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except ValueError:
        return []
    return [item["target"] for item in payload.get("forecasts") or [] if item.get("target")]


def _load_transition_matrix(path: str | Path | None = None) -> dict[str, Any]:
    source = Path(path) if path else DEFAULT_REGIME_SUMMARY
    if not source.is_file():
        return {}
    try:
        summary = json.loads(source.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return (summary.get("transitions") or {}).get("p40_p60") or {}


# ── 问题 → 目标事件 ─────────────────────────────────────────────


def _brief(target: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "event_id": str(target.get("case_id") or target.get("event_id") or ""),
        "event_type": target.get("event_type"),
        "event_subtype": target.get("event_subtype"),
        "bucket": target.get("bucket"),
        "release_at": target.get("release_at"),
    }


def _score(target: Mapping[str, Any], text: str, bucket: str | None) -> int:
    score = 0
    event_type = str(target.get("event_type") or "").lower()
    words = _EVENT_ALIASES.get(event_type, ())
    if any(word in text for word in words):
        score += 2
    if event_type and event_type in text:
        score += 2
    target_bucket = str(target.get("bucket") or "")
    if any(word in text for word in _BUCKET_ALIASES.get(target_bucket, ())):
        score += 1
    if bucket and bucket == target_bucket:
        score += 2
    return score


def resolve_target(
    question: str,
    targets: Sequence[Mapping[str, Any]],
    *,
    event_id: str | None = None,
    bucket: str | None = None,
) -> dict[str, Any]:
    """返回 ``{target|None, mode: event|clarify, reason, candidates}``；不猜。"""
    rows = [item for item in targets if item]
    if event_id:
        matched = [t for t in rows if str(t.get("case_id") or "").startswith(str(event_id))]
        if len(matched) == 1:
            return {
                "target": dict(matched[0]),
                "mode": "event",
                "reason": "event_id",
                "candidates": [],
            }
        return {
            "target": None,
            "mode": "clarify",
            "reason": "event_id_unknown" if not matched else "event_id_ambiguous",
            "candidates": [_brief(item) for item in matched[:10]],
        }

    text = str(question or "").lower()
    scored = [(score, dict(item)) for item in rows if (score := _score(item, text, bucket)) > 0]
    if not scored:
        return {
            "target": None,
            "mode": "clarify",
            "reason": "no_event_matched",
            "candidates": [_brief(item) for item in rows[:10]],
        }
    best = max(score for score, _ in scored)
    top = [item for score, item in scored if score == best]
    if len(top) == 1:
        return {"target": top[0], "mode": "event", "reason": "keyword", "candidates": []}
    latest = max(str(item.get("release_at") or "") for item in top)
    same = [item for item in top if str(item.get("release_at") or "") == latest]
    if len(same) == 1:
        return {"target": same[0], "mode": "event", "reason": "keyword", "candidates": []}
    return {
        "target": None,
        "mode": "clarify",
        "reason": "bucket_ambiguous",
        "candidates": [_brief(item) for item in same[:10]],
    }


# ── 证据裁剪 ─────────────────────────────────────────────────────


def _trim_analog(analog: Mapping[str, Any]) -> dict[str, Any]:
    keep = (
        "method",
        "baseline",
        "availability",
        "n",
        "n_pool",
        "n_eff",
        "min_n",
        "k",
        "direction",
        "direction_prob",
        "hit_rate",
        "horizons",
        "degraded",
    )
    trimmed = {key: analog.get(key) for key in keep}
    trimmed["neighbors"] = [
        {key: item.get(key) for key in ("case_id", "release_at", "distance", "time_weight")}
        for item in (analog.get("neighbors") or [])[:5]
    ]
    return trimmed


def _trim_cycle(cycle: Mapping[str, Any]) -> dict[str, Any]:
    keep = ("method", "availability", "current_quadrant", "next_quadrant", "n", "degraded")
    return {key: cycle.get(key) for key in keep}


def _trim_text(text: Mapping[str, Any], limit: int = 3) -> dict[str, Any]:
    hits = []
    for hit in (text.get("hits") or [])[:limit]:
        hits.append(
            {
                "rank": hit.get("rank"),
                "snippet": hit.get("snippet"),
                "body": hit.get("body"),
                "body_available": hit.get("body_available"),
                "path": hit.get("path"),
                "line": hit.get("line"),
            }
        )
    return {
        "query": text.get("query"),
        "n": text.get("n"),
        "bodies_available": text.get("bodies_available"),
        "hits": hits,
        "degraded": list(text.get("degraded") or []),
    }


def _evidence(
    event: Mapping[str, Any],
    packet: Mapping[str, Any],
    decision: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "event": _brief(event),
        "analog": _trim_analog(packet.get("analog") or {}),
        "cycle_prior": _trim_cycle(packet.get("cycle_prior") or {}),
        "market_implied": packet.get("market_implied") or {},
        "text_evidence": _trim_text(packet.get("text_evidence") or {}),
        "asset_frames": packet.get("asset_frames") or {"frames": [], "n": 0, "degraded": []},
        "decision": {
            "verdict": decision.get("verdict"),
            "direction": decision.get("direction"),
            "direction_source": decision.get("direction_source"),
            "confidence": decision.get("confidence"),
            "p_mag": decision.get("p_mag"),
            "sem": decision.get("sem"),
            "matrix_consensus": decision.get("matrix_consensus"),
            "degraded": list(decision.get("degraded") or []),
        },
        "retrieval_degraded": list(packet.get("degraded") or []),
    }


def _citations(evidence: Mapping[str, Any]) -> list[dict[str, Any]]:
    """证据白名单：模型只能引用这里出现的 id。"""
    analog = evidence["analog"]
    cycle = evidence["cycle_prior"]
    market = evidence["market_implied"]
    matrix = evidence["decision"]["matrix_consensus"]
    decision = evidence["decision"]
    items: list[dict[str, Any]] = [
        {
            "id": "EV-ANALOG",
            "kind": "analog",
            "label": "历史类比池",
            "detail": f"n_pool={analog.get('n_pool')} · n={analog.get('n')} · k={analog.get('k')}",
        },
        {
            "id": "EV-CYCLE",
            "kind": "cycle",
            "label": "周期先验",
            "detail": f"下一象限={cycle.get('next_quadrant')} · n={cycle.get('n')}",
        },
        {
            "id": "EV-MARKET",
            "kind": "market",
            "label": "市场隐含",
            "detail": f"pm_implied_bps={market.get('pm_implied_bps')} · tables={market.get('tables_available')}",
        },
        {
            "id": "EV-MATRIX",
            "kind": "matrix",
            "label": "事件资产矩阵",
            "detail": f"sign={matrix.get('sign')} · sub_type={matrix.get('sub_type')}",
        },
        {
            "id": "EV-DECISION",
            "kind": "decision",
            "label": "裁决",
            "detail": f"verdict={decision.get('verdict')} · direction={decision.get('direction')}",
        },
    ]
    for hit in evidence["text_evidence"].get("hits") or []:
        items.append(
            {
                "id": f"EV-TEXT-{hit.get('rank')}",
                "kind": "text",
                "label": f"新闻证据 #{hit.get('rank')}",
                "detail": str(hit.get("snippet") or hit.get("body") or "")[:120],
            }
        )
    for frame in evidence["asset_frames"].get("frames") or []:
        items.append(
            {
                "id": f"EV-FRAME-{frame.get('symbol')}",
                "kind": "frame",
                "label": f"{frame.get('symbol')} 资产横切面",
                "detail": f"frame_id={frame.get('frame_id')}",
            }
        )
    return items


# ── 确定性摘要（LLM 不可用时的回答） ──────────────────────────────


def _num(value: Any, digits: int = 3) -> str:
    if value is None or isinstance(value, bool):
        return "—"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _prob_map(value: Any) -> str:
    if not isinstance(value, Mapping):
        return "—"
    parts = [f"{key}={_num(item, 3)}" for key, item in value.items() if item is not None]
    return " / ".join(parts) if parts else "—"


def _digest_text(event: Mapping[str, Any], evidence: Mapping[str, Any], as_of: Any) -> str:
    analog = evidence["analog"]
    cycle = evidence["cycle_prior"]
    market = evidence["market_implied"]
    decision = evidence["decision"]
    matrix = decision["matrix_consensus"]
    text = evidence["text_evidence"]
    frames = evidence["asset_frames"]
    horizons = (analog.get("horizons") or {}).get("20d") or {}
    lines = [
        f"【事件】{event.get('event_type')} / {event.get('bucket')}，"
        f"发布 {event.get('release_at')}，决策时点 {as_of}",
        f"【历史类比】[EV-ANALOG] 池内 {analog.get('n_pool')} 例、入池 {analog.get('n')} 例（k={analog.get('k')}）；"
        f"20 日方向分布 {_prob_map(analog.get('direction_prob'))}，"
        f"历史方向 {analog.get('direction') or '—'}，命中率 {_num(analog.get('hit_rate'))}；"
        f"20 日分位 p10={_num(horizons.get('p10'))} / p50={_num(horizons.get('p50'))} / "
        f"p90={_num(horizons.get('p90'))}",
        f"【周期先验】[EV-CYCLE] 当前象限 {_prob_map(cycle.get('current_quadrant'))}；"
        f"下一象限 {_prob_map(cycle.get('next_quadrant'))}；样本 n={cycle.get('n')}",
        f"【市场隐含】[EV-MARKET] pm_implied_bps={_num(market.get('pm_implied_bps'))}，"
        f"PM 表可用={market.get('tables_available')}",
        f"【矩阵共识】[EV-MATRIX] sign={matrix.get('sign')}，sub_type={matrix.get('sub_type')}",
        f"【门控与裁决】[EV-DECISION] p_mag={_num((decision.get('p_mag') or {}).get('value'))}"
        f"（tau_hi={_num((decision.get('p_mag') or {}).get('tau_hi'))}）→ verdict={decision.get('verdict')}，"
        f"direction={decision.get('direction')}（source={decision.get('direction_source')}）",
        f"【文本证据】[EV-TEXT] 命中 {text.get('n')} 条，有正文 {text.get('bodies_available')} 条",
        f"【资产横切面】[EV-FRAME] {frames.get('n')} 个标的",
        f"【降级】{', '.join(sorted(set(evidence['retrieval_degraded']) | set(decision.get('degraded') or [])))}",
        "（本段由确定性证据摘要生成，未调用大模型；配置 DEEPSEEK_API_KEY / OPENAI_API_KEY / "
        "OLLAMA_MODEL，或让本机 MLX 权重就位后，同一链路即走模型推理）",
    ]
    return "\n".join(lines)


# ── Prompt ──────────────────────────────────────────────────────


def build_prompt(
    question: str,
    evidence: Mapping[str, Any],
    citations: Sequence[Mapping[str, Any]],
) -> str:
    """构造 user message：问题 + 证据摘要 + 白名单 + 关键数值 JSON。"""
    listed = "\n".join(f"- [{item['id']}] {item['label']}：{item['detail']}" for item in citations)
    numbers = {
        "analog": evidence.get("analog"),
        "cycle_prior": evidence.get("cycle_prior"),
        "market_implied": evidence.get("market_implied"),
        "matrix_consensus": (evidence.get("decision") or {}).get("matrix_consensus"),
        "p_mag": (evidence.get("decision") or {}).get("p_mag"),
        "verdict": (evidence.get("decision") or {}).get("verdict"),
        "direction": (evidence.get("decision") or {}).get("direction"),
        "degraded": sorted(
            set(evidence.get("retrieval_degraded") or [])
            | set(((evidence.get("decision") or {}).get("degraded")) or [])
        ),
    }
    return (
        f"用户问题：{question}\n\n"
        f"事件：{json.dumps(evidence.get('event'), ensure_ascii=False)}\n\n"
        f"证据清单（只能引用这些 id）：\n{listed}\n\n"
        f"关键数值：{json.dumps(numbers, ensure_ascii=False)}\n\n"
        "请直接作答，不要复述题面：第一行一句话结论；随后至少 2 行证据，"
        "每行以「- [EV-xxx]」开头（EV id 只能取自上面的清单）。"
    )


def _cited_ids(answer: str, allowed: Iterable[str]) -> tuple[list[str], int]:
    whitelist = {str(item) for item in allowed}
    seen: list[str] = []
    dropped = 0
    for match in _CITE_RE.finditer(answer or ""):
        token = match.group(1)
        if token in whitelist:
            if token not in seen:
                seen.append(token)
        else:
            dropped += 1
    return seen, dropped


def _strip_thinking(answer: str) -> str:
    """兜底剥离 ``</think>`` 之前的推理段（prompt 已关 thinking，这里只防模型自说自话）。"""
    text = str(answer or "")
    lower = text.lower()
    marker = "</think>"
    if marker in lower:
        cut = lower.rfind(marker) + len(marker)
        if text[cut:].strip():
            return text[cut:].strip()
    return text.strip()


def _dedupe_lines(text: str) -> str:
    """去掉连续重复行（4B 模型常把同一句结论连写两三遍），只删重复，不改写内容。"""
    kept: list[str] = []
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if stripped and kept and stripped == kept[-1].strip():
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _has_direction_leak(answer: str) -> bool:
    text = str(answer or "").lower()
    return any(word in text for word in _DIRECTION_WORDS)


# ── 主入口 ──────────────────────────────────────────────────────


def answer_question(
    question: str,
    *,
    event_id: str | None = None,
    bucket: str | None = None,
    as_of: Any = None,
    targets: Sequence[Mapping[str, Any]] | None = None,
    cases: Sequence[Mapping[str, Any]] | None = None,
    service: Any = None,
    llm: Any = None,
    symbols: Sequence[str] | None = None,
    text_top_k: int = 3,
    with_text: bool = True,
    with_frames: bool = True,
    frame_cache_dir: Any = None,
    matrix_path: Any = None,
    system_prompt: str = SYSTEM_PROMPT,
) -> dict[str, Any]:
    """回答一个问题；LLM 不可用时仍返回完整证据 + 确定性摘要。"""
    text_question = str(question or "").strip()
    if not text_question:
        raise ValueError("question_required")

    rows = list(targets) if targets is not None else load_targets()
    picked = resolve_target(text_question, rows, event_id=event_id, bucket=bucket)
    if picked["mode"] != "event":
        reason = str(picked["reason"])
        return {
            "schema": ANSWER_SCHEMA,
            "ok": True,
            "mode": "clarify",
            "question": text_question,
            "reason": reason,
            "answer": (
                "当前问题匹配不到唯一事件，请先选定事件（下方候选可直接点选，"
                "或补充事件类型/资产桶）。"
            ),
            "answer_source": "clarify",
            "candidates": picked["candidates"],
            "citations": [],
            "cited_ids": [],
            "evidence": None,
            "degraded": [reason],
            "llm": {"used": False, "reason": "not_invoked"},
        }

    target = picked["target"]
    moment = _parse(as_of) or resolve_as_of(target)
    case_rows = list(cases) if cases is not None else _load_cases()
    packet = build_retrieval_packet(
        target,
        case_rows,
        as_of=moment,
        transition_matrix=_load_transition_matrix(matrix_path),
        service=service,
        text_top_k=text_top_k,
        with_text=with_text,
        symbols=symbols,
        with_frames=with_frames,
        frame_cache_dir=frame_cache_dir,
    )
    decision = build_decision_packet(target, retrieval=packet)
    evidence = _evidence(target, packet, decision)
    citations = _citations(evidence)

    degraded = set(packet.get("degraded") or []) | set(decision.get("degraded") or [])
    client = llm if llm is not None else LLMClient()
    result = client.complete(system_prompt, build_prompt(text_question, evidence, citations))

    answer = _dedupe_lines(_strip_thinking(str(result.get("text") or "")))
    cited: list[str] = []
    if result.get("ok") and answer:
        answer_source = "llm"
        cited, dropped = _cited_ids(answer, [item["id"] for item in citations])
        if dropped:
            degraded.add("citation_dropped")
            logger.warning("LLM 引用了 %s 个白名单外 evidence id", dropped)
        if not cited:
            degraded.add("llm_no_citation")
        if decision.get("verdict") != "confirm" and _has_direction_leak(answer):
            degraded.add("llm_direction_leak")
    else:
        answer_source = "evidence_digest"
        answer = _digest_text(target, evidence, packet.get("as_of"))
        degraded.add(str(result.get("reason") or "llm_unavailable"))

    return {
        "schema": ANSWER_SCHEMA,
        "ok": True,
        "mode": "event",
        "question": text_question,
        "reason": picked["reason"],
        "as_of": packet.get("as_of"),
        "answer": answer,
        "answer_source": answer_source,
        "citations": citations,
        "cited_ids": cited,
        "evidence": evidence,
        "degraded": sorted(degraded),
        "llm": {
            "used": answer_source == "llm",
            "provider": result.get("provider"),
            "model": result.get("model"),
            "reason": result.get("reason") or ("ok" if result.get("ok") else "unknown"),
            "latency_s": result.get("latency_s"),
        },
    }


def _load_cases() -> list[dict[str, Any]]:
    """历史案例库：惰性导入，避免 CLI 每次启动都读 2520 行。"""
    from event_driven.event_case_store import DEFAULT_PATH, load_cases

    return load_cases(DEFAULT_PATH)
