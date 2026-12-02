"""order_gate_metrics：开仓门/平仓门健康与影子计数。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from exporter.business_metrics_exporter import Collector  # noqa: E402


def _repo(tmp_path: Path, *, enabled: bool = True) -> Path:
    cfg_dir = tmp_path / "22-执行引擎中心/config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "order_gates.json").write_text(
        json.dumps(
            {
                "version": 1,
                "enabled": enabled,
                "gates": {
                    "event_opening_veto": {
                        "enabled": True,
                        "mode": "enforce",
                        "sources": ["50-nn"],
                        "actions": ["open"],
                    },
                    "event_closing_guard": {
                        "enabled": True,
                        "mode": "observe",
                        "sources": ["50-nn"],
                        "actions": ["close"],
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    runtime = tmp_path / "22-执行引擎中心/runtime"
    runtime.mkdir(parents=True)
    now = datetime.now(timezone.utc).isoformat()
    rows = [
        {
            "ts": now,
            "denied_by": "",
            "verdicts": [
                {
                    "gate": "event_opening_veto",
                    "decision": "error",
                    "degraded": True,
                    "evidence": {},
                }
            ],
        },
        {
            "ts": now,
            "denied_by": "",
            "verdicts": [
                {
                    "gate": "event_closing_guard",
                    "decision": "allow",
                    "evidence": {"would_deny": True, "would_close": True},
                }
            ],
        },
    ]
    (runtime / "order_gate_audit.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    return tmp_path


def _cfg(tmp_path: Path) -> Path:
    path = tmp_path / "monitoring.yaml"
    path.write_text(json.dumps({"artifacts": []}), encoding="utf-8")
    return path


def test_order_gate_health_and_shadow_counts(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    text = "\n".join(
        Collector(repo, _cfg(tmp_path), BASE / "config/domains.yaml").order_gate_metrics()
    )

    assert 'dreambuddy_order_gate_enabled{gate="event_opening_veto"} 1.0' in text
    # 插件异常 → 开仓门不健康（FAIL-OPEN 但需告警）
    assert 'dreambuddy_order_gate_health{gate="event_opening_veto"} 0.0' in text
    assert 'dreambuddy_order_gate_errors_total{gate="event_opening_veto"} 1.0' in text
    # 平仓门 observe 正常，且记录"本来会平"的影子样本
    assert 'dreambuddy_order_gate_health{gate="event_closing_guard"} 1.0' in text
    assert 'dreambuddy_order_gate_would_deny_total{gate="event_closing_guard"} 1.0' in text


def test_order_gate_disabled_flagged(tmp_path: Path) -> None:
    repo = _repo(tmp_path, enabled=False)
    text = "\n".join(
        Collector(repo, _cfg(tmp_path), BASE / "config/domains.yaml").order_gate_metrics()
    )
    assert 'dreambuddy_order_gate_enabled{gate="event_opening_veto"} 0.0' in text
    assert 'dreambuddy_order_gate_health{gate="event_opening_veto"} 0.0' in text
