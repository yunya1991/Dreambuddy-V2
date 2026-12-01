"""赛道层（sector layer）— 事件 → 赛道 → 标的。

SPEC: docs/SPEC-29赛道层事件禁开-v0.1.md

职责：
    1. 从 39 新闻条目识别赛道（半导体链 v0.1）；
    2. 聚合出赛道方向/强度（独立阈值，不与类别层 0.75/0.55 混用）；
    3. 产出 ``sector_targets`` 与 ``symbol_targets``，供 VetoState 1.2 使用。

硬边界：
    - 只输出"能否执行"素材，不做开仓、不做仓位、不参与方向评分；
    - ``core`` 标的才可产生禁开动作；``peer`` 仅作证据；
    - 任何缺失/异常 FAIL-OPEN（返回空）。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

__all__ = [
    "DEFAULT_SECTOR_OFF",
    "DEFAULT_SECTOR_ON",
    "NARRATIVE_RULES",
    "SECTOR_DEFS",
    "NarrativeRule",
    "SectorSignal",
    "aggregate_sector_signals",
    "base_symbol",
    "core_symbols",
    "load_thresholds",
    "sectors_of",
]

DEFAULT_SECTOR_ON = 0.65
DEFAULT_SECTOR_OFF = 0.50
DEFAULT_WINDOW_H = 24.0
MIN_IMPORTANCE = 60.0
EXPIRY_CAP_H = 24.0

# 强度权重（§4.4）；leader 缺失时其余权重按比例归一
W_IMPORTANCE = 0.30
W_POLARITY = 0.25
W_CORROBORATION = 0.15
W_LEADER = 0.15
W_BREADTH = 0.15

_REPO_ROOT = Path(__file__).resolve().parents[2]
_LIVE_SYMBOLS = _REPO_ROOT / "22-执行引擎中心" / "config" / "live_symbols.json"
_TERMS_PATH = Path(__file__).resolve().parents[1] / "runtime" / "sector_thresholds.json"

_MOVE_RE = re.compile(r"(涨|跌)(?:超|逾|近)?\s*([0-9]+(?:\.[0-9]+)?)\s*%")


@dataclass(frozen=True)
class SectorDef:
    sector_id: str
    name: str
    keywords: tuple[str, ...]  # 产品/技术关键词
    board: tuple[str, ...]  # 板块表述
    supply: tuple[str, ...]  # 供应链词
    subjects: dict[str, str]  # 别名 -> 标的代码
    core: tuple[str, ...]
    peers: tuple[str, ...]
    half_life_h: float = 24.0


SECTOR_DEFS: dict[str, SectorDef] = {
    "semiconductor.ai_memory": SectorDef(
        sector_id="semiconductor.ai_memory",
        name="AI存储",
        keywords=(
            "HBM",
            "DRAM",
            "NAND",
            "存储芯片",
            "内存芯片",
            "内存",
            "闪存",
            "AI服务器内存",
            "存储颗粒",
        ),
        board=("存储板块", "存储股", "内存板块", "半导体", "芯片股"),
        supply=("存储涨价", "缺货", "扩产", "断供", "供应紧张"),
        subjects={
            "MU": "MU",
            "MICRON": "MU",
            "美光": "MU",
            "WDC": "WDC",
            "WESTERN DIGITAL": "WDC",
            "西部数据": "WDC",
            "STX": "STX",
            "SEAGATE": "STX",
            "希捷": "STX",
            "SNDK": "SNDK",
            "SANDISK": "SNDK",
            "SKHY": "SKHY",
            "SK HYNIX": "SKHY",
            "HYNIX": "SKHY",
            "海力士": "SKHY",
            "三星电子": "Samsung",
            "SAMSUNG": "Samsung",
        },
        core=("MU",),
        peers=("WDC", "STX", "SNDK", "SKHY", "Samsung"),
        half_life_h=24.0,
    ),
    "semiconductor.foundry": SectorDef(
        sector_id="semiconductor.foundry",
        name="晶圆代工",
        keywords=("先进制程", "3NM", "2NM", "晶圆代工", "代工厂", "晶圆厂", "COWOS"),
        board=("半导体", "芯片股", "费城半导体"),
        supply=("产能利用率", "扩产", "代工涨价", "断供"),
        subjects={
            "TSM": "TSM",
            "TSMC": "TSM",
            "台积电": "TSM",
            "INTC": "INTC",
            "INTEL": "INTC",
            "英特尔": "INTC",
            "GFS": "GFS",
            "GLOBALFOUNDRIES": "GFS",
            "格芯": "GFS",
        },
        core=("TSM",),
        peers=("INTC", "GFS"),
        half_life_h=48.0,
    ),
    "semiconductor.equipment": SectorDef(
        sector_id="semiconductor.equipment",
        name="半导体设备",
        keywords=("光刻机", "刻蚀", "量测", "薄膜沉积", "半导体设备", "EUV"),
        board=("半导体", "芯片股", "费城半导体"),
        supply=("出口管制", "设备订单", "扩产"),
        subjects={
            "ASML": "ASML",
            "阿斯麦": "ASML",
            "AMAT": "AMAT",
            "APPLIED MATERIALS": "AMAT",
            "应用材料": "AMAT",
            "LRCX": "LRCX",
            "LAM RESEARCH": "LRCX",
            "泛林": "LRCX",
            "KLAC": "KLAC",
            "KLA": "KLAC",
            "科磊": "KLAC",
        },
        core=("ASML",),
        peers=("AMAT", "LRCX", "KLAC"),
        half_life_h=36.0,
    ),
    "semiconductor.analog_mcu": SectorDef(
        sector_id="semiconductor.analog_mcu",
        name="模拟与MCU",
        keywords=("模拟芯片", "电源管理", "射频芯片", "MCU", "微控制器"),
        board=("半导体", "芯片股"),
        supply=("缺货", "涨价", "扩产"),
        subjects={
            "TXN": "TXN",
            "TEXAS INSTRUMENTS": "TXN",
            "德州仪器": "TXN",
            "ADI": "ADI",
            "ANALOG DEVICES": "ADI",
            "亚德诺": "ADI",
            "NXPI": "NXPI",
            "NXP": "NXPI",
            "恩智浦": "NXPI",
            "ONSEMI": "ON",
            "安森美": "ON",
            "STM": "STM",
            "STMICRO": "STM",
            "意法半导体": "STM",
        },
        core=(),
        peers=("TXN", "ADI", "NXPI", "ON", "STM"),
        half_life_h=36.0,
    ),
    "semiconductor.eda_ip": SectorDef(
        sector_id="semiconductor.eda_ip",
        name="EDA与IP",
        keywords=("EDA", "芯片设计工具", "IP授权", "指令集"),
        board=("半导体", "芯片股"),
        supply=("授权", "断供", "出口管制"),
        subjects={
            "ARM": "ARM",
            "CDNS": "CDNS",
            "CADENCE": "CDNS",
            "楷登": "CDNS",
            "SNPS": "SNPS",
            "SYNOPSYS": "SNPS",
            "新思": "SNPS",
        },
        core=("ARM",),
        peers=("CDNS", "SNPS"),
        half_life_h=48.0,
    ),
}


@dataclass(frozen=True)
class NarrativeRule:
    """赛道叙事规则（D11）：无主体新闻按叙事主题 + 赛道锚点定向。"""

    rule_id: str
    direction: str  # long / short
    keywords: tuple[str, ...]
    sectors: tuple[str, ...]
    min_hits: int = 1


NARRATIVE_RULES: tuple[NarrativeRule, ...] = (
    NarrativeRule(
        "ai_capex",
        "long",
        (
            "资本开支",
            "资本支出",
            "CAPEX",
            "数据中心",
            "算力",
            "AI服务器",
            "云计算",
            "军备竞赛",
            "AI基础设施",
        ),
        ("semiconductor.ai_memory", "semiconductor.foundry", "semiconductor.equipment"),
    ),
    NarrativeRule(
        "mem_tight",
        "long",
        ("涨价", "供不应求", "缺货", "减产", "合约价上涨", "供应紧张", "供应吃紧"),
        ("semiconductor.ai_memory",),
    ),
    NarrativeRule(
        "mem_weak",
        "short",
        (
            "降价",
            "走跌",
            "合约价下跌",
            "去库存",
            "库存调整",
            "库存高企",
            "砍单",
            "需求疲软",
            "需求能见度低",
        ),
        ("semiconductor.ai_memory",),
    ),
    NarrativeRule(
        "node_ramp",
        "long",
        ("2NM", "3NM", "先进制程", "量产", "良率", "先进封装", "COWOS"),
        ("semiconductor.foundry",),
    ),
    NarrativeRule(
        "export_control",
        "short",
        ("出口管制", "实体清单", "禁令", "限制出口", "许可证", "制裁"),
        ("semiconductor.equipment", "semiconductor.eda_ip"),
    ),
    NarrativeRule(
        "equip_orders",
        "long",
        ("设备订单", "订单积压", "订单回暖"),
        ("semiconductor.equipment",),
    ),
    NarrativeRule(
        "analog_destock",
        "short",
        ("去库存", "库存调整", "需求疲软", "砍单"),
        ("semiconductor.analog_mcu",),
    ),
)

_SECTOR_BY_CORE: dict[str, tuple[str, ...]] = {}


def _registry_symbols() -> set[str] | None:
    """读取 22 live 注册表；缺失 → None（回退静态 core）。"""
    try:
        payload = json.loads(_LIVE_SYMBOLS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    symbols = payload.get("symbols") if isinstance(payload, dict) else None
    if not isinstance(symbols, dict):
        return None
    return {str(k).upper() for k in symbols}


def core_symbols(sector_id: str) -> tuple[str, ...]:
    """赛道可交易 core（按 22 注册表裁剪；注册表缺失时用静态 core）。"""
    definition = SECTOR_DEFS.get(sector_id)
    if definition is None:
        return ()
    registry = _registry_symbols()
    if registry is None:
        return definition.core
    return tuple(s for s in definition.core if s in registry)


def sectors_of(symbol: str) -> tuple[str, ...]:
    """标的 → 所属赛道（仅 core）。"""
    if not _SECTOR_BY_CORE:
        for sector_id in SECTOR_DEFS:
            for symbol_id in core_symbols(sector_id):
                _SECTOR_BY_CORE.setdefault(symbol_id, ())
                _SECTOR_BY_CORE[symbol_id] += (sector_id,)
    base = base_symbol(symbol)
    return _SECTOR_BY_CORE.get(base, ())


def base_symbol(symbol: str) -> str:
    """``MU-USDT-SWAP`` → ``MU``。"""
    text = str(symbol or "").strip().upper()
    for suffix in ("-USDT-SWAP", "-USDT", "USDT"):
        if text.endswith(suffix) and text != suffix:
            text = text[: -len(suffix)]
            break
    return text.strip("-/ ")


@dataclass(frozen=True)
class SectorSignal:
    sector_id: str
    direction: str  # long / short
    polarity: str  # positive / negative
    confidence: float
    importance: float
    source_count: int
    leader_move: float | None
    matched: tuple[str, ...]
    dimensions: tuple[str, ...]
    event_id: str
    published_at: datetime | None
    core: tuple[str, ...]
    peers: tuple[str, ...]
    kind: str = "subject"  # subject / narrative（D11）
    narrative_ids: tuple[str, ...] = ()


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _alias_hit(text: str, alias: str) -> bool:
    if not alias:
        return False
    if alias.isascii():
        pattern = r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])"
        return re.search(pattern, text, flags=re.IGNORECASE) is not None
    return alias in text


def _subject_hits(title: str, entities: list[dict]) -> set[str]:
    hits: set[str] = set()
    for definition in SECTOR_DEFS.values():
        for alias, symbol_id in definition.subjects.items():
            if _alias_hit(title, alias):
                hits.add(symbol_id)
    for entity in entities:
        if not isinstance(entity, dict):
            continue
        symbol_id = str(entity.get("symbol") or "").upper()
        name = str(entity.get("name") or "")
        for definition in SECTOR_DEFS.values():
            if symbol_id and symbol_id in definition.subjects.values():
                hits.add(definition.subjects.get(symbol_id, symbol_id))
            elif name:
                for alias, mapped in definition.subjects.items():
                    if _alias_hit(name, alias):
                        hits.add(mapped)
                        break
    return hits


def _sentiment(item: dict) -> tuple[float | None, str | None]:
    block = item.get("sentiment")
    if isinstance(block, dict):
        try:
            score = float(block.get("score")) if block.get("score") is not None else None
        except (TypeError, ValueError):
            score = None
        label = str(block.get("label") or block.get("polarity") or "") or None
        return score, label
    if isinstance(block, (int, float)) and not isinstance(block, bool):
        return float(block), None
    return None, None


def _entity_confidence(entities: list[dict]) -> float:
    values = []
    for entity in entities:
        if not isinstance(entity, dict):
            continue
        try:
            values.append(float(entity.get("confidence")))
        except (TypeError, ValueError):
            continue
    if not values:
        return 0.6
    return sum(values) / len(values)


def _leader_move(title: str) -> float | None:
    match = _MOVE_RE.search(title or "")
    if not match:
        return None
    try:
        value = float(match.group(2)) / 100.0
    except (TypeError, ValueError):
        return None
    return -value if match.group(1) == "跌" else value


def _narrative_matches(title: str) -> list[tuple[NarrativeRule, tuple[str, ...]]]:
    """标题命中的叙事规则（同规则需 ≥ ``min_hits`` 个关键词）。"""
    matches: list[tuple[NarrativeRule, tuple[str, ...]]] = []
    for rule in NARRATIVE_RULES:
        hits = tuple(kw for kw in rule.keywords if _alias_hit(title, kw))
        if len(hits) >= rule.min_hits:
            matches.append((rule, hits))
    return matches


def classify(item: dict) -> list[SectorSignal]:
    """单条新闻 → 赛道信号（主体通道 + 叙事通道；方向矛盾 → 空）。

    主体通道（D5）：entities/标题命中赛道主体，≥2 维证据 + confidence≥0.6。
    叙事通道（D11）：无主体时按叙事主题定向，但必须命中赛道产品词锚点；
    单源叙事需 ≥3 维证据，方向由叙事规则决定而非新闻语气。
    """
    if not isinstance(item, dict):
        return []
    title = str(item.get("title") or "")
    upper_title = title.upper()
    entities = item.get("entities") if isinstance(item.get("entities"), list) else []
    tags = item.get("tags") if isinstance(item.get("tags"), dict) else {}

    try:
        importance = float(item.get("importance") or 0.0)
    except (TypeError, ValueError):
        importance = 0.0
    try:
        source_count = int(item.get("source_count") or 1)
    except (TypeError, ValueError):
        source_count = 1
    source_count = max(1, source_count)

    credibility = 0.6
    try:
        raw_cred = tags.get("credibility", item.get("credibility"))
        if raw_cred is not None:
            credibility = float(raw_cred)
    except (TypeError, ValueError):
        credibility = 0.6
    if credibility < 0.4:
        return []

    score, label = _sentiment(item)
    polarity = None
    if score is not None:
        if score > 0.55:
            polarity = "positive"
        elif score < 0.45:
            polarity = "negative"
    if polarity is None and label:
        if label in {"利好", "利多", "positive", "bullish"}:
            polarity = "positive"
        elif label in {"利空", "negative", "bearish"}:
            polarity = "negative"

    move = _leader_move(title)
    if polarity and move is not None:
        if (polarity == "positive") != (move > 0):
            return []  # 极性矛盾 → mixed，不生成
    if polarity is None and score is None and not label:
        return []

    subjects = _subject_hits(title, entities)
    narratives = _narrative_matches(title)
    event_id = str(item.get("event_id") or item.get("id") or "")
    published_at = _parse_ts(item.get("published_at") or item.get("ts"))

    signals: list[SectorSignal] = []
    for sector_id, definition in SECTOR_DEFS.items():
        sector_subjects = {s for s in subjects if s in definition.subjects.values()}
        sector_narr = [(rule, hits) for rule, hits in narratives if sector_id in rule.sectors]
        keyword_hits = [kw for kw in definition.keywords if _alias_hit(upper_title, kw)]
        board_hits = [kw for kw in definition.board if _alias_hit(title, kw)]
        supply_hits = [kw for kw in definition.supply if _alias_hit(title, kw)]

        if sector_subjects:
            # 主体通道：D5 口径不变
            dimensions = ["subject"]
            if keyword_hits:
                dimensions.append("product")
            if board_hits:
                dimensions.append("board")
            if supply_hits:
                dimensions.append("supply")
            if move is not None:
                dimensions.append("leader")
            if len(dimensions) < 2 or polarity is None:
                continue

            confidence = 0.0
            if score is not None:
                confidence += 0.6 * min(1.0, 2.0 * abs(score - 0.5))
            else:
                confidence += 0.3
            confidence += 0.4 * _entity_confidence(entities)
            if confidence < 0.6:
                continue

            direction = "long" if polarity == "positive" else "short"
            narrative_ids: tuple[str, ...] = ()
            if sector_narr:
                narr_dirs = {rule.direction for rule, _ in sector_narr}
                if len(narr_dirs) > 1 or next(iter(narr_dirs)) != direction:
                    continue  # 主体与叙事方向冲突 → mixed
                narrative_ids = tuple(rule.rule_id for rule, _ in sector_narr)
                dimensions.append("narrative")

            matched = tuple(sector_subjects) + tuple(keyword_hits) + tuple(board_hits)
            signals.append(
                SectorSignal(
                    sector_id=sector_id,
                    direction=direction,
                    polarity=polarity,
                    confidence=min(1.0, confidence),
                    importance=importance,
                    source_count=source_count,
                    leader_move=move,
                    matched=tuple(dict.fromkeys(matched))[:5],
                    dimensions=tuple(dimensions),
                    event_id=event_id,
                    published_at=published_at,
                    core=core_symbols(sector_id),
                    peers=definition.peers,
                    kind="subject",
                    narrative_ids=narrative_ids,
                )
            )
            continue

        # 叙事通道（D11）：无主体，但叙事主题 + 赛道产品锚点明确
        if not sector_narr or (score is None and not label):
            continue
        if credibility < 0.5:
            continue  # 叙事通道比主体通道更严（0.5 vs 0.4）
        narr_dirs = {rule.direction for rule, _ in sector_narr}
        if len(narr_dirs) > 1:
            continue  # 叙事自相矛盾 → 不生成
        direction = next(iter(narr_dirs))
        if not keyword_hits:
            continue  # 必须有赛道产品锚点，禁止仅凭"半导体板块"外溢
        if move is not None and ((direction == "long") != (move > 0)):
            continue  # 叙事方向与领涨方向矛盾 → mixed

        dimensions = ["narrative"]
        if keyword_hits:
            dimensions.append("product")
        if board_hits:
            dimensions.append("board")
        if supply_hits:
            dimensions.append("supply")
        if move is not None:
            dimensions.append("leader")
        if len(dimensions) < 2:
            continue
        if source_count < 2 and len(dimensions) < 3:
            continue  # 单源叙事必须 ≥3 维证据

        confidence = min(1.0, 0.6 + 0.15 * (len(dimensions) - 2) + 0.1 * (min(3, source_count) - 1))
        narr_tokens: list[str] = []
        for _rule, hits in sector_narr:
            narr_tokens.extend(hits)
        matched = tuple(dict.fromkeys(tuple(narr_tokens) + tuple(keyword_hits) + tuple(board_hits)))
        signals.append(
            SectorSignal(
                sector_id=sector_id,
                direction=direction,
                polarity="positive" if direction == "long" else "negative",
                confidence=confidence,
                importance=importance,
                source_count=source_count,
                leader_move=move,
                matched=matched[:5],
                dimensions=tuple(dimensions),
                event_id=event_id,
                published_at=published_at,
                core=core_symbols(sector_id),
                peers=definition.peers,
                kind="narrative",
                narrative_ids=tuple(rule.rule_id for rule, _ in sector_narr),
            )
        )
    return signals


def _leader_norm(move: float | None) -> float | None:
    if move is None:
        return None
    magnitude = abs(move)
    if magnitude >= 0.06:
        return 1.0
    if magnitude >= 0.04:
        return 0.6
    if magnitude >= 0.02:
        return 0.3
    return 0.1


def _breadth_norm(count: int) -> float:
    if count >= 3:
        return 1.0
    if count == 2:
        return 0.7
    return 0.4


def aggregate_sector_signals(
    items: Iterable[dict],
    *,
    now: datetime | None = None,
    window_h: float = DEFAULT_WINDOW_H,
    min_importance: float = MIN_IMPORTANCE,
) -> dict:
    """新闻条目 → ``sector_targets`` / ``symbol_targets``（未应用 on/off 阈值）。"""
    moment = now or datetime.now(timezone.utc)
    grouped: dict[str, list[SectorSignal]] = {}
    seen: set[tuple[str, str]] = set()
    direct_symbols: dict[str, SectorSignal] = {}

    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            importance = float(item.get("importance") or 0.0)
        except (TypeError, ValueError):
            importance = 0.0
        if importance < min_importance:
            continue
        published = _parse_ts(item.get("published_at") or item.get("ts"))
        if published is not None and (moment - published).total_seconds() > window_h * 3600:
            continue
        for signal in classify(item):
            key = (signal.sector_id, signal.event_id)
            if signal.event_id and key in seen:
                continue
            seen.add(key)
            grouped.setdefault(signal.sector_id, []).append(signal)
            # 直接命中的 core 标的 → symbol_targets（取最强信号）
            title_symbols = set(
                _subject_hits(str(item.get("title") or ""), item.get("entities") or [])
            )
            for symbol_id in signal.core:
                if symbol_id in title_symbols:
                    current = direct_symbols.get(symbol_id)
                    if current is None or importance > current.importance:
                        direct_symbols[symbol_id] = signal

    sector_targets: list[dict] = []
    for sector_id, signals in grouped.items():
        # 主体通道优先：赛道已有主体信号时，叙事信号只作补充，不参与方向投票
        subject_signals = [s for s in signals if s.kind == "subject"]
        if subject_signals:
            signals = subject_signals
        directions = {s.direction for s in signals}
        if len(directions) > 1:
            continue  # 方向矛盾 → 不生成（冲突由 runner 审计）
        representative = max(signals, key=lambda s: s.importance)
        definition = SECTOR_DEFS[sector_id]
        core = core_symbols(sector_id)
        if not core:
            continue

        importance_norm = min(1.0, representative.importance / 100.0)
        polarity_conf = sum(s.confidence for s in signals) / len(signals)
        corroboration = min(3, max(s.source_count for s in signals)) / 3.0
        leader = _leader_norm(representative.leader_move)
        breadth = _breadth_norm(len({m for s in signals for m in s.matched if m.isupper()}) or 1)

        if leader is None:
            total_weight = W_IMPORTANCE + W_POLARITY + W_CORROBORATION + W_BREADTH
            raw = (
                W_IMPORTANCE * importance_norm
                + W_POLARITY * polarity_conf
                + W_CORROBORATION * corroboration
                + W_BREADTH * breadth
            ) / total_weight
        else:
            raw = (
                W_IMPORTANCE * importance_norm
                + W_POLARITY * polarity_conf
                + W_CORROBORATION * corroboration
                + W_LEADER * leader
                + W_BREADTH * breadth
            )

        latest = max(
            (s.published_at for s in signals if s.published_at is not None),
            default=moment,
        )
        age_h = max(0.0, (moment - latest).total_seconds() / 3600.0)
        decay = math.pow(0.5, age_h / max(1.0, definition.half_life_h))
        strength = round(min(1.0, raw * decay), 4)
        expires_at = min(
            latest + timedelta(hours=definition.half_life_h),
            moment + timedelta(hours=EXPIRY_CAP_H),
        )

        matched: list[str] = []
        for signal in signals:
            for token in signal.matched:
                if token not in matched:
                    matched.append(token)
        dimensions = sorted({d for s in signals for d in s.dimensions})

        sector_targets.append(
            {
                "sector_id": sector_id,
                "direction": representative.direction,
                "strength": strength,
                "polarity": representative.polarity,
                "symbols": list(core),
                "peer_evidence": [p for p in definition.peers if p not in core],
                "event_ids": sorted({s.event_id for s in signals if s.event_id}),
                "evidence": {
                    "matched": matched[:5],
                    "dimensions": len(dimensions),
                    "breadth": len(core),
                    "leader_move": representative.leader_move,
                    "kind": sorted({s.kind for s in signals}),
                    "narrative_ids": sorted({nid for s in signals for nid in s.narrative_ids}),
                },
                "expires_at": expires_at.isoformat(),
            }
        )

    symbol_targets: list[dict] = []
    for symbol_id, signal in direct_symbols.items():
        sector_target = next(
            (t for t in sector_targets if t["sector_id"] == signal.sector_id),
            None,
        )
        strength = sector_target["strength"] if sector_target else round(signal.confidence, 4)
        symbol_targets.append(
            {
                "symbol": symbol_id,
                "direction": signal.direction,
                "strength": strength,
                "event_ids": [signal.event_id] if signal.event_id else [],
                "evidence": {
                    "matched": list(signal.matched)[:5],
                    "dimensions": len(signal.dimensions),
                    "kind": signal.kind,
                    "narrative_ids": list(signal.narrative_ids),
                },
                "expires_at": (
                    sector_target["expires_at"]
                    if sector_target
                    else (moment + timedelta(hours=EXPIRY_CAP_H)).isoformat()
                ),
            }
        )

    return {
        "sector_targets": sector_targets,
        "symbol_targets": symbol_targets,
        "signal_count": sum(len(v) for v in grouped.values()),
    }


def load_thresholds(path: str | Path | None = None) -> tuple[float, float, bool]:
    """读取赛道阈值；非法/缺失 → 先验 + degraded=True。"""
    target = Path(path) if path else _TERMS_PATH
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DEFAULT_SECTOR_ON, DEFAULT_SECTOR_OFF, True
    if not isinstance(payload, dict):
        return DEFAULT_SECTOR_ON, DEFAULT_SECTOR_OFF, True
    try:
        on = float(payload.get("on"))
        off = float(payload.get("off"))
    except (TypeError, ValueError):
        return DEFAULT_SECTOR_ON, DEFAULT_SECTOR_OFF, True
    if not (0.0 < off < on <= 1.0):
        return DEFAULT_SECTOR_ON, DEFAULT_SECTOR_OFF, True
    return on, off, False
