"""65 · DPO pair 构造（SPEC I-09）。

数据事实（2026-12-24 全量探查 482,343 行，见 SPEC I-09）：
- 字段只有 `symbol / state(6 维) / action / reward / next_state(空)`，无时间戳、无价格；
- `reward` 98.1% 为 0（稀疏），action 78% 是 `WAIT`；
- 按 `(symbol, round(state,3))` 分组后仅 527 组含 ≥2 种 action，其中 279 组 reward 差 ≥0.05。

因此本模块的定位是**候选 pair 生成器 + 人工核对抽样**，不是"已清洗好的训练集"：

1. 只做「同一离散状态、不同动作、收益差达阈值」的对比，不做跨状态比较（reward 不可比）；
2. prompt 只含 state 与动作候选，**严禁注入 reward / next_state**（否则标签泄漏）；
3. 不编造理由：chosen/rejected 只给动作名（数据里没有 rationale 来源）；
4. 同一组内同动作的多条样本不构成偏好对（只留 reward 最高者），并在统计里显式计数；
5. 输出确定性（按 symbol + state 排序、pair_id 用 sha256），可复算。
"""

from __future__ import annotations

import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

DEFAULT_SOURCE = (
    Path(__file__).resolve().parents[2]
    / "23-四层闭环自进化交易架构"
    / "dreambuddy_evolution"
    / "gene_data"
    / "shadow_rl_samples.jsonl"
)

#: reward 差阈值：低于此值视为噪声（探查显示 279/283 组差 ≥0.05）。
MIN_GAP = 0.05
#: state 离散化位数：位数越高组越碎；3 位是探查后能产出 pair 的档位。
STATE_DIGITS = 3


def parse_state(raw: Any) -> dict[str, float] | None:
    """把 state 解析为「键名 → float」；非数值或空对象返回 None（该行废弃）。"""
    if not isinstance(raw, dict) or not raw:
        return None
    state: dict[str, float] = {}
    for name in sorted(raw):
        try:
            state[name] = float(raw[name])
        except (TypeError, ValueError):
            return None
    return state


def state_key(state: dict[str, float], digits: int = STATE_DIGITS) -> tuple[float, ...]:
    """离散化 state 作为分组键（确定性：按字段名排序）。"""
    return tuple(round(state[name], digits) for name in sorted(state))


def load_rl_samples(
    path: str | Path = DEFAULT_SOURCE,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """流式读取 RL 样本；坏行/坏 state 跳过并计数，不中断（实测存在 1 条坏 JSON）。"""
    samples: list[dict[str, Any]] = []
    stats = Counter()
    with Path(path).open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            stats["n_lines"] += 1
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                stats["n_bad_json"] += 1
                continue
            state = parse_state(raw.get("state"))
            if state is None:
                stats["n_bad_state"] += 1
                continue
            try:
                reward = float(raw.get("reward"))
            except (TypeError, ValueError):
                stats["n_bad_reward"] += 1
                continue
            action = str(raw.get("action") or "").strip()
            if not action:
                stats["n_bad_action"] += 1
                continue
            samples.append(
                {
                    "symbol": str(raw.get("symbol") or "unknown"),
                    "state": state,
                    "action": action,
                    "reward": reward,
                }
            )
    stats["n_samples"] = len(samples)
    return samples, dict(stats)


def _pair_id(symbol: str, key: tuple[float, ...], chosen: str, rejected: str) -> str:
    payload = f"{symbol}|{key}|{chosen}>{rejected}".encode("utf-8")
    return "dpo-" + hashlib.sha256(payload).hexdigest()[:16]


def build_pairs(
    samples: Iterable[dict[str, Any]],
    min_gap: float = MIN_GAP,
    digits: int = STATE_DIGITS,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """按「symbol + 离散 state」分组，取组内 reward 最高/最低**不同动作**构成一对。

    返回 (pairs, stats)。stats 里显式记录丢弃原因与动作组合，便于人工核对覆盖面。
    """
    groups: dict[tuple[str, tuple[float, ...]], dict[str, dict[str, Any]]] = defaultdict(dict)
    for sample in samples:
        key = (sample["symbol"], state_key(sample["state"], digits))
        slot = groups[key]
        current = slot.get(sample["action"])
        if current is None or sample["reward"] > current["reward"]:
            slot[sample["action"]] = sample

    pairs: list[dict[str, Any]] = []
    stats = Counter()
    stats["n_groups"] = len(groups)
    for key in sorted(groups):
        slot = groups[key]
        if len(slot) < 2:
            stats["drop_single_action"] += 1
            continue
        stats["n_multi_action"] += 1
        ordered = sorted(slot.values(), key=lambda item: (-item["reward"], item["action"]))
        chosen, rejected = ordered[0], ordered[-1]
        gap = chosen["reward"] - rejected["reward"]
        if gap < min_gap:
            stats["drop_small_gap"] += 1
            continue
        symbol, state_tuple = key
        pairs.append(
            {
                "pair_id": _pair_id(symbol, state_tuple, chosen["action"], rejected["action"]),
                "symbol": symbol,
                "state": chosen["state"],
                "chosen_action": chosen["action"],
                "rejected_action": rejected["action"],
                "chosen_reward": round(chosen["reward"], 6),
                "rejected_reward": round(rejected["reward"], 6),
                "reward_gap": round(gap, 6),
            }
        )
        stats["n_pairs"] += 1
        stats[f"chosen:{chosen['action']}"] += 1
        stats[f"rejected:{rejected['action']}"] += 1

    stats["gap_median"] = (
        round(sorted(pair["reward_gap"] for pair in pairs)[len(pairs) // 2], 4) if pairs else 0.0
    )
    # 方向噪声提示：short>long 与 long>short 同时大量存在时，state 与收益的因果关系可疑
    short_over_long = sum(
        1
        for pair in pairs
        if pair["chosen_action"] == "short" and pair["rejected_action"] == "long"
    )
    long_over_short = sum(
        1
        for pair in pairs
        if pair["chosen_action"] == "long" and pair["rejected_action"] == "short"
    )
    stats["short_over_long"] = short_over_long
    stats["long_over_short"] = long_over_short
    stats["opposing_direction_pairs"] = min(short_over_long, long_over_short)
    return pairs, {"counts": dict(stats)}


def render_state_text(state: dict[str, float]) -> str:
    parts = [f"{name}={state[name]:.4f}" for name in sorted(state)]
    return "、".join(parts)


def render_prompt(pair: dict[str, Any], action_vocab: tuple[str, ...] | None = None) -> str:
    """prompt 只含 symbol + state + 动作候选；**禁止 reward / next_state**（标签泄漏）。"""
    vocab = action_vocab or (
        "WAIT",
        "long",
        "short",
        "hold",
        "light_long",
        "adjust_sl_tp",
        "trailing",
        "force_close",
    )
    return (
        f"你是 {pair['symbol']} 的自进化交易决策器。当前市场状态（六维，取值约在 [-1, 1]）：\n"
        f"{render_state_text(pair['state'])}\n\n"
        f"请选择一个动作：{' / '.join(vocab)}。\n"
        "只输出动作名，不要解释。"
    )


def to_dpo(pair: dict[str, Any], action_vocab: tuple[str, ...] | None = None) -> dict[str, Any]:
    """转成训练侧 DPO 行；reward 只进 meta（审计用），不进 prompt。"""
    return {
        "pair_id": pair["pair_id"],
        "prompt": render_prompt(pair, action_vocab),
        "chosen": pair["chosen_action"],
        "rejected": pair["rejected_action"],
        "meta": {
            "symbol": pair["symbol"],
            "chosen_reward": pair["chosen_reward"],
            "rejected_reward": pair["rejected_reward"],
            "reward_gap": pair["reward_gap"],
            "source": "23.shadow_rl_samples",
        },
    }


def sample_pairs(pairs: list[dict[str, Any]], count: int, seed: int = 42) -> list[dict[str, Any]]:
    """确定性抽样（固定 seed，可复算）；不足 count 时全取。"""
    if count >= len(pairs):
        return list(pairs)
    return random.Random(seed).sample(pairs, count)


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> int:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with target.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            written += 1
    return written
