"""65 · I-10 审计：29 域 `event_type` 分类规则偏差（只读、可复算）。

背景：39 域近 1 月有 2,053 条财政类新闻，29 域近 1,400 天仅 86 个 fiscal 事件。
本脚本用**关键词双向校验**判断 29 域是否存在系统性误判，输出证据供
`docs/AUDIT-29-event-type-bias.md` 复核。

纪律：
- 只读 29 域 jsonl，不写任何 29 域文件、不改其代码（修订需另立 SPEC）；
- 纯关键词匹配 + title 去重，**无随机采样**，重跑结果完全一致；
- 词表在代码内显式声明（可审计），调整词表必须同步更新审计文档的版本行。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

DEFAULT_SOURCE = (
    Path(__file__).resolve().parents[2]
    / "29-事件驱动策略系统"
    / "ml_data"
    / "experiments"
    / "event_samples_1400d_ev_micro_1h_labels.jsonl"
)

#: 财政类强特征词：出现在 monetary/macro 里即判为「疑似漏标（应为财政）」
FISCAL_STRONG: tuple[str, ...] = (
    "财政",
    "财政部",
    "预算",
    "税收",
    "税改",
    "减税",
    "增税",
    "国债",
    "赤字",
    "拨款",
    "补贴",
    "债务上限",
    "政府支出",
    "财政刺激",
    "主权债务",
    "转移支付",
)

#: 货币类强特征词：用于正向校验（monetary 里应大量出现）
MONETARY_STRONG: tuple[str, ...] = (
    "美联储",
    "央行",
    "降息",
    "加息",
    "利率",
    "fomc",
    "公开市场",
    "存款准备金",
    "缩表",
    "量化宽松",
    "货币政策",
    "mlf",
    "lpr",
)

#: 链上/协议词：出现在 fiscal 里即判为「疑似错标（应为 crypto_protocol）」
CRYPTO_PROTOCOL: tuple[str, ...] = (
    "makerdao",
    "compound",
    "d3m",
    "sparklend",
    "aave",
    "uniswap",
    "defi",
    "链上",
    "协议治理",
    "流动性池",
    "质押",
    "dao",
)

EVIDENCE_LIMIT = 50


def load_events(path: str | Path) -> tuple[dict[str, str], int]:
    """按 title 去重得到事件级表（保留首次出现的 event_type）；返回 (events, 坏行数)。"""
    events: dict[str, str] = {}
    bad_lines = 0
    with Path(path).open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                bad_lines += 1
                continue
            title = str(row.get("title") or "").strip()
            if not title:
                continue
            events.setdefault(title, str(row.get("event_type") or "unknown"))
    return events, bad_lines


def matched_keywords(title: str, vocabulary: Iterable[str]) -> list[str]:
    lowered = title.lower()
    return [word for word in vocabulary if word in lowered]


def audit(events: dict[str, str]) -> dict[str, Any]:
    """三组校验：A 漏标（monetary/macro 含财政词）、B 错标（fiscal 含链上词/货币词）、C 正向。"""
    totals = Counter(events.values())

    def suspects(event_type: str, vocabulary: Iterable[str]) -> list[str]:
        return [
            title
            for title, label in events.items()
            if label == event_type and matched_keywords(title, vocabulary)
        ]

    leak_monetary = suspects("monetary_policy", FISCAL_STRONG)
    leak_macro = suspects("macro_data", FISCAL_STRONG)
    fiscal_defi = suspects("fiscal_policy", CRYPTO_PROTOCOL)
    fiscal_monetary = suspects("fiscal_policy", MONETARY_STRONG)
    monetary_confirmed = len(
        [
            title
            for title, label in events.items()
            if label == "monetary_policy" and matched_keywords(title, MONETARY_STRONG)
        ]
    )

    def ratio(numerator: int, denominator: int) -> float:
        return round(numerator / denominator, 4) if denominator else 0.0

    monetary_total = totals.get("monetary_policy", 0)
    return {
        "n_titles": len(events),
        "distribution": dict(totals.most_common()),
        "A_leak": {
            "monetary_policy": {
                "n": len(leak_monetary),
                "ratio": ratio(len(leak_monetary), monetary_total),
                "evidence": leak_monetary[:EVIDENCE_LIMIT],
            },
            "macro_data": {
                "n": len(leak_macro),
                "ratio": ratio(len(leak_macro), totals.get("macro_data", 0)),
                "evidence": leak_macro[:EVIDENCE_LIMIT],
            },
        },
        "B_mislabel": {
            "fiscal_with_crypto_protocol": {
                "n": len(fiscal_defi),
                "ratio": ratio(len(fiscal_defi), totals.get("fiscal_policy", 0)),
                "evidence": fiscal_defi[:EVIDENCE_LIMIT],
            },
            "fiscal_with_monetary": {
                "n": len(fiscal_monetary),
                "ratio": ratio(len(fiscal_monetary), totals.get("fiscal_policy", 0)),
                "evidence": fiscal_monetary[:EVIDENCE_LIMIT],
            },
        },
        "C_positive": {
            "monetary_with_monetary_keyword": {
                "n": monetary_confirmed,
                "ratio": ratio(monetary_confirmed, monetary_total),
            }
        },
    }


def overall_mislabel_ratio(result: dict[str, Any]) -> float:
    """综合误判率 = (A 漏标 + B 错标) / 全部唯一 title，用于对照 15% 干预阈值。"""
    flagged = (
        result["A_leak"]["monetary_policy"]["n"]
        + result["A_leak"]["macro_data"]["n"]
        + result["B_mislabel"]["fiscal_with_crypto_protocol"]["n"]
        + result["B_mislabel"]["fiscal_with_monetary"]["n"]
    )
    return round(flagged / result["n_titles"], 4) if result["n_titles"] else 0.0


def render(result: dict[str, Any], threshold: float = 0.15) -> str:
    lines = [
        f"唯一 title：{result['n_titles']}",
        "事件分布："
        + "、".join(f"{name}={count}" for name, count in result["distribution"].items()),
        "",
        "A 漏标（monetary/macro 含财政强特征词）",
        f"  monetary_policy：{result['A_leak']['monetary_policy']['n']} "
        f"({result['A_leak']['monetary_policy']['ratio']:.1%})",
        f"  macro_data：{result['A_leak']['macro_data']['n']} "
        f"({result['A_leak']['macro_data']['ratio']:.1%})",
        "B 错标（fiscal 含链上/货币词）",
        f"  含链上协议词：{result['B_mislabel']['fiscal_with_crypto_protocol']['n']} "
        f"({result['B_mislabel']['fiscal_with_crypto_protocol']['ratio']:.1%})",
        f"  含货币政策词：{result['B_mislabel']['fiscal_with_monetary']['n']} "
        f"({result['B_mislabel']['fiscal_with_monetary']['ratio']:.1%})",
        "C 正向（monetary 含货币强特征词）",
        f"  {result['C_positive']['monetary_with_monetary_keyword']['n']} "
        f"({result['C_positive']['monetary_with_monetary_keyword']['ratio']:.1%})",
        "",
        f"综合疑似误判率：{overall_mislabel_ratio(result):.2%}（干预阈值 {threshold:.0%}）",
    ]
    verdict = (
        "无系统性偏差，hint 可作标注参考"
        if overall_mislabel_ratio(result) < threshold
        else "存在偏差，需修订 29 域分类规则"
    )
    lines.append(f"结论：{verdict}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 域 event_type 分类偏差审计（I-10）")
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    parser.add_argument("--json", dest="json_path", default=None, help="证据 JSON 落盘路径")
    parser.add_argument("--threshold", type=float, default=0.15)
    args = parser.parse_args(argv)

    source = Path(args.source)
    if not source.is_file():
        print(f"数据源不存在：{source}", file=sys.stderr)
        return 2

    events, bad_lines = load_events(source)
    report = audit(events)
    report["bad_lines"] = bad_lines
    print(render(report, args.threshold))
    if args.json_path:
        target = Path(args.json_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"证据已写入 {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
