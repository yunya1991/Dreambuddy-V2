"""retrieval_packet — L1 检索包 `RetrievalPacket v1`（SPEC-20261224 §3.2）。

一个包 = 一个事件的**全部证据**，五段并列，**永不融合成单值**：

* ``analog``：直接调 ``analog_forecast``（k=12、6 维权重与 5 年半衰期原样复用）；
* ``cycle_prior``：直接调 ``cycle_prior``（当前软象限×转移矩阵→下一象限）；
* ``market_implied``：事件自带 ``pm_implied_bps`` + 19 域 ``pm_*`` 表可用性探测；
* ``text_evidence``：候选由 19 域门面 ``dataset_query.text_search`` 提供，正文取
  29 域 ``newsflash_refresh_365d.jsonl`` 的 ``description``（截 500 字）并写
  ``body_available``；41 不可达只降级，**不回退自扫**；
* ``asset_frames``：按事件桶（``crypto_l1l2``→``crypto``）取 40 域 leader，复用 T1
  ``build_asset_frame`` 产出 ``frame_id``。

硬约束：不改任何算法、不写生产表、不出现 ``forecast/fused/combined`` 之类的
合成字段；缺数据一律 ``None + degraded``，不填 0。
"""

from __future__ import annotations

import html
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from event_driven.analog_forecast import analog_forecast, cycle_prior
from event_driven.asset_frame import build_asset_frame

__all__ = [
    "PACKET_SCHEMA",
    "BODY_LIMIT",
    "POOL_MIN",
    "build_retrieval_packet",
    "default_packet_dir",
    "default_newsflash_path",
    "packet_path",
    "resolve_as_of",
]

logger = logging.getLogger(__name__)

PACKET_SCHEMA = "retrieval_packet.v1"
BODY_LIMIT = 500
POOL_MIN = 20
DEFAULT_PACKET_DIR = Path(__file__).resolve().parents[1] / "runtime" / "packets"
DEFAULT_NEWSFLASH = Path(__file__).resolve().parents[1] / "ml_data" / "newsflash_refresh_365d.jsonl"

#: 事件桶 → 40 域资产桶（事件侧把 crypto 拆成 l1l2/l3l4，资产侧只有一个 crypto）
BUCKET_ALIASES = {"crypto_l1l2": "crypto", "crypto_l3l4": "crypto"}

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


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


def resolve_as_of(target: Mapping[str, Any]) -> datetime | None:
    """检索时点 = 决策时点，且**永不晚于事件发布**。

    * 事件未发生（``release_at > meta.as_of``）：用 ``meta.as_of``（特征快照墙钟），
      此时历史案例都已发布、结果已知，无未来泄漏；
    * 事件已发生（重放历史案例）：退回 ``available_at``/``release_at``，晚于该时点
      重建的案例会被 ``analog_forecast`` 的快照规则剔除，宁可空池并显式降级，
      也不把未来结果喂回历史事件。
    """
    meta = target.get("meta") or {}
    decision = _parse(meta.get("as_of"))
    release = _parse(target.get("release_at"))
    if decision is not None and (release is None or release > decision):
        return decision
    return _parse(target.get("available_at")) or release or decision


def default_packet_dir() -> Path:
    return DEFAULT_PACKET_DIR


def default_newsflash_path() -> Path:
    return DEFAULT_NEWSFLASH


def packet_path(out_dir: str | Path | None, event_id: str) -> Path:
    base = Path(out_dir) if out_dir else default_packet_dir()
    safe = "".join(char if char.isalnum() or char in "-._" else "_" for char in str(event_id))
    return base / f"{safe or 'unknown'}.json"


# ── analog / cycle 降级映射 ────────────────────────────────────────


def _analog_degraded(analog: Mapping[str, Any]) -> list[str]:
    """PLAN §4.2：``n<20 → pool_too_small``、``*_missing → missing_dim:<name>``。"""
    mapped: list[str] = []
    for item in analog.get("degraded") or []:
        text = str(item)
        if text == "low_n":
            if int(analog.get("n_pool") or 0) < POOL_MIN:
                mapped.append("pool_too_small")
        elif text == "no_data":
            mapped.append("no_matched_cases")
        elif text.endswith("_missing"):
            name = text[: -len("_missing")]
            mapped.append(f"missing_dim:{'pm_implied_bps' if name == 'pm' else name}")
        else:
            mapped.append(text)
    return mapped


def _cycle_degraded(cycle: Mapping[str, Any]) -> list[str]:
    mapped: list[str] = []
    for item in cycle.get("degraded") or []:
        text = str(item)
        if text in {"low_n", "no_data"}:
            mapped.append(f"cycle_{text}")
        else:
            mapped.append(text)
    return mapped


# ── market_implied ───────────────────────────────────────────────


def _market_implied(target: Mapping[str, Any], pm_db_path: Any) -> dict[str, Any]:
    from event_driven import pm_dal_source  # noqa: PLC0415 — 只读探测，惰性导入

    try:
        available = bool(pm_dal_source.pm_tables_available(pm_db_path))
    except Exception:  # pragma: no cover - 只读探测失败按不可用降级
        available = False
    bps = target.get("pm_implied_bps")
    degraded: list[str] = []
    if not available:
        degraded.append("pm_tables_missing")
    if bps is None:
        degraded.append("pm_missing")
    return {
        "pm_implied_bps": None if isinstance(bps, bool) else bps,
        "tables_available": available,
        "source": "event_case.pm_implied_bps",
        "degraded": degraded,
    }


# ── text_evidence ────────────────────────────────────────────────


def _clean_body(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    plain = html.unescape(_TAG_RE.sub(" ", text))
    plain = _WS_RE.sub(" ", plain).strip()
    return plain or None


def _file_lines(path: str, cache: dict[str, list[str]]) -> list[str]:
    if path not in cache:
        try:
            cache[path] = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            cache[path] = []
    return cache[path]


def _body_for(
    hit: Mapping[str, Any],
    newsflash_path: Path,
    cache: dict[str, list[str]],
) -> tuple[str | None, str]:
    """命中正文优先按**物理行号**回读 JSONL 的 ``description``，失败再退回 FIS 片段。

    41 自 2026-12-24 起在 ``chunks.start_line`` 里给出块首物理行号，检索结果
    ``line`` 即该行号；此前只有块序号，按行回读会张冠李戴，故保留 snippet 兜底。
    """
    path_text = str(hit.get("path") or "")
    name = Path(path_text).name if path_text else ""
    if not name or "newsflash" not in name:
        return None, "no_body_source"
    line = hit.get("line")
    target = Path(path_text) if path_text and Path(path_text).is_absolute() else newsflash_path
    if not target.exists():
        target = newsflash_path
    if isinstance(line, int) and not isinstance(line, bool) and line > 0:
        lines = _file_lines(str(target), cache)
        if lines and line <= len(lines):
            try:
                record = json.loads(lines[line - 1])
            except ValueError:
                record = None
            body = _clean_body(record.get("description")) if isinstance(record, dict) else None
            if body is not None:
                return body[:BODY_LIMIT], "fis_line"
    body = _clean_body(hit.get("snippet"))
    if body is None:
        return None, "body_empty"
    return body[:BODY_LIMIT], "fis_snippet"


def default_text_query(target: Mapping[str, Any]) -> str:
    parts = [target.get("event_type"), target.get("event_subtype"), target.get("bucket")]
    return " ".join(str(part) for part in parts if part)


def _text_evidence(
    query: str,
    as_of: datetime,
    service: Any,
    newsflash_path: Path,
    top_k: int,
    cache: dict[str, list[str]],
) -> dict[str, Any]:
    if not query.strip():
        return {
            "query": query,
            "top_k": top_k,
            "hits": [],
            "n": 0,
            "degraded": ["text_query_empty"],
        }
    if service is None:
        got: dict[str, Any] = {"hits": [], "degraded": ["text_search_unavailable"]}
    else:
        got = service.text_search(query, as_of=as_of, top_k=top_k)
    hits: list[dict[str, Any]] = []
    for rank, hit in enumerate(got.get("hits") or [], start=1):
        body, status = _body_for(hit, newsflash_path, cache)
        hits.append(
            {
                "rank": rank,
                "path": hit.get("path"),
                "line": hit.get("line"),
                "score": hit.get("score"),
                "snippet": hit.get("snippet"),
                "body": body,
                "body_available": body is not None,
                "body_status": status,
            }
        )
    return {
        "query": query,
        "top_k": top_k,
        "hits": hits,
        "n": len(hits),
        "bodies_available": sum(1 for hit in hits if hit["body_available"]),
        "degraded": sorted(set(got.get("degraded") or [])),
    }


# ── asset_frames ─────────────────────────────────────────────────


def _leader_for(bucket: str | None) -> tuple[str | None, str | None]:
    """事件桶 → (40 域桶, leader)。40 域不可用返回 (None, None)，不猜测。"""
    if not bucket:
        return None, None
    try:
        import asset_classes  # noqa: PLC0415 — 40 域 SSoT，已由 asset_frame 挂好路径
    except ModuleNotFoundError:  # pragma: no cover - 正常环境不会走到
        return None, None
    classes = getattr(asset_classes, "ASSET_CLASSES", {}) or {}
    key = BUCKET_ALIASES.get(str(bucket), str(bucket))
    info = classes.get(key) or {}
    if not info:
        return None, None
    return key, info.get("leader")


def _asset_frames(
    bucket: str | None,
    as_of: datetime,
    symbols: Sequence[str] | None,
    builder: Callable[..., dict[str, Any]],
    cache_dir: Any,
    force: bool,
) -> dict[str, Any]:
    mapped, leader = _leader_for(bucket)
    wanted = list(symbols) if symbols else ([leader] if leader else [])
    frames: list[dict[str, Any]] = []
    degraded: list[str] = []
    if not wanted:
        degraded.append("frame_symbol_unresolved")
    for symbol in wanted:
        try:
            frame = builder(
                symbol,
                as_of,
                bucket=mapped,
                cache_dir=cache_dir,
                force=force,
            )
        except Exception as exc:  # noqa: BLE001 — 单帧失败不阻断其余证据
            logger.warning("asset_frame failed symbol=%s: %s", symbol, exc)
            degraded.append(f"frame_failed:{symbol}")
            continue
        frames.append(
            {
                "symbol": frame.get("symbol", symbol),
                "frame_id": frame.get("frame_id"),
                "bucket": frame.get("bucket"),
                "mask": frame.get("mask"),
                "degraded": frame.get("degraded") or [],
            }
        )
    return {"frames": frames, "n": len(frames), "requested": True, "degraded": degraded}


# ── 主入口 ───────────────────────────────────────────────────────


def build_retrieval_packet(
    target: Mapping[str, Any],
    cases: Iterable[Mapping[str, Any]],
    *,
    as_of: Any = None,
    k: int = 12,
    transition_matrix: Mapping[str, Any] | None = None,
    service: Any = None,
    text_query: str | None = None,
    text_top_k: int = 5,
    with_text: bool = True,
    newsflash_path: str | Path | None = None,
    body_cache: dict[str, list[str]] | None = None,
    symbols: Sequence[str] | None = None,
    with_frames: bool = True,
    frame_builder: Callable[..., dict[str, Any]] | None = None,
    frame_cache_dir: Any = None,
    force_frames: bool = False,
    pm_db_path: Any = None,
) -> dict[str, Any]:
    """构建一个事件的检索包；五段并列，缺数据只降级不填充。"""
    moment = _parse(as_of) or resolve_as_of(target)
    if moment is None:
        raise ValueError("as_of_required")
    rows = list(cases)

    analog = analog_forecast(target, rows, as_of=moment, k=k)
    cycle = cycle_prior(target, rows, transition_matrix or {}, as_of=moment)
    market = _market_implied(target, pm_db_path)

    if with_text:
        text = _text_evidence(
            text_query if text_query is not None else default_text_query(target),
            moment,
            service,
            Path(newsflash_path) if newsflash_path else default_newsflash_path(),
            text_top_k,
            body_cache if body_cache is not None else {},
        )
    else:
        text = {
            "query": None,
            "top_k": text_top_k,
            "hits": [],
            "n": 0,
            "degraded": ["text_skipped"],
        }

    if with_frames:
        frames = _asset_frames(
            target.get("bucket"),
            moment,
            symbols,
            frame_builder or build_asset_frame,
            frame_cache_dir,
            force_frames,
        )
    else:
        frames = {"frames": [], "n": 0, "requested": False, "degraded": []}

    degraded = sorted(
        set(
            _analog_degraded(analog)
            + _cycle_degraded(cycle)
            + list(market["degraded"])
            + list(text["degraded"])
            + list(frames["degraded"])
        )
    )
    return {
        "schema": PACKET_SCHEMA,
        "event_id": str(target.get("case_id") or target.get("event_id") or ""),
        "as_of": moment.isoformat(),
        "target": {
            "case_id": target.get("case_id"),
            "event_type": target.get("event_type"),
            "event_subtype": target.get("event_subtype"),
            "release_at": target.get("release_at"),
            "available_at": target.get("available_at"),
            "bucket": target.get("bucket"),
            "phase": target.get("phase"),
            "consensus": target.get("consensus"),
            "actual": target.get("actual"),
            "surprise": target.get("surprise"),
            "surprise_z": target.get("surprise_z"),
            "pm_implied_bps": target.get("pm_implied_bps"),
            "regime": target.get("regime"),
        },
        "analog": analog,
        "cycle_prior": cycle,
        "market_implied": market,
        "text_evidence": text,
        "asset_frames": frames,
        "degraded": degraded,
    }
