"""P2 RED — gold / sft / manifest 携带跨资产监督目标（SPEC-65-跨资产 §5）。

覆盖：
- gold 行带 target_risk_on_24h / target_macro_24h / neutral_tau / schema_version；
- manifest 带 target_coverage / tau / baseline_lift / missing_reason_histogram，且过契约校验；
- sft assistant 带 targets，user 段不出现 target_（防泄漏）；
- 价格缓存缺失时降级为显式 null + 原因入库，覆盖率门禁拦住不发布 gold；
- target 为 null 的样本不进入 gold（SPEC §3.3）。

价格用合成日线，不依赖网络与真实缓存。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
CONTRACT = BASE / "contracts" / "label_manifest.v1.json"

DATES = ["2023-01-26", "2023-01-27", "2023-01-30", "2023-01-31", "2023-02-01"]
ANCHOR_INDEX = 2  # 2023-01-30 周一，T0 = 01-30 / 01-27
AS_OF = "2023-01-30T14:30:00Z"  # 09:30 ET → T0

RISK = {"SPY": 0.01, "QQQ": 0.01, "IWM": 0.01, "HYG": 0.01, "BTC-USD": 0.02, "ETH-USD": 0.02}
MACRO = {"SPY": 0.01, "TLT": 0.0, "GLD": 0.0, "UUP": 0.0}
EXPECTED_RISK_ON = sum(RISK.values()) / 6
EXPECTED_MACRO = (0.01 + 0.0 + 0.0 + 0.0) / 4

SYMBOLS = ["SPY", "QQQ", "IWM", "HYG", "TLT", "GLD", "UUP", "USO", "BTC-USD", "ETH-USD"]


def _schema():
    """v1.2.0 形状：人工标签 2 个 + 派生 direction + 两个 market_outcome target。"""
    return {
        "schema_id": "news_event_v1",
        "schema_version": "1.2.0",
        "labels": [
            {
                "name": "event_type",
                "values": ["monetary_policy", "macro_data", "unknown"],
                "mandatory": True,
                "rationale_required": True,
                "label_source_allowed": ["human_double", "arbitrated"],
            },
            {
                "name": "direction",
                "values": ["positive", "negative", "neutral"],
                "mandatory": True,
                "rationale_required": False,
                "label_source_allowed": ["market_outcome", "rule"],
            },
            {
                "name": "importance",
                "values": ["1", "2", "3", "4", "5"],
                "mandatory": True,
                "metric": "ordinal",
                "rationale_required": True,
                "label_source_allowed": ["human_double", "arbitrated"],
            },
            {
                "name": "target_risk_on_24h",
                "values": ["-0.5", "0.5"],
                "mandatory": True,
                "kind": "numeric",
                "rationale_required": False,
                "label_source_allowed": ["market_outcome"],
            },
            {
                "name": "target_macro_24h",
                "values": ["-0.5", "0.5"],
                "mandatory": True,
                "kind": "numeric",
                "rationale_required": False,
                "label_source_allowed": ["market_outcome"],
            },
        ],
        "quality_gate": {
            "min_alpha": 0.0,
            "min_agreement_vs_auto": 0.0,
            "min_samples_per_label": 1,
            "min_samples_per_value": 1,
            "leakage_policy": "time_split_strict",
        },
    }


def _write_prices(tmp_path: Path) -> Path:
    """合成日线：只有锚点日（01-30）相对前一日涨跌，其余持平。"""
    return_of = {**MACRO, **RISK}
    path = tmp_path / "cross-asset-daily.csv"
    lines = ["date,symbol,close"]
    for symbol in SYMBOLS:
        level = 100.0
        for index, date in enumerate(DATES):
            if index == ANCHOR_INDEX:
                level = level * (1 + return_of.get(symbol, 0.0))
            lines.append(f"{date},{symbol},{level:.6f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _seed(store_mod, db_path: Path, as_of: str = AS_OF, count: int = 2):
    store = store_mod.Store(str(db_path))
    for index in range(1, count + 1):
        task_id = f"T-20261225-{index:06d}"
        store.create_task(
            {
                "task_id": task_id,
                "schema_id": "news_event_v1",
                "schema_version": "1.2.0",
                "item": {
                    "item_id": f"e{index}",
                    "source": "29.event_samples",
                    "text": f"事件{index}：美联储宣布降息",
                    "context": {
                        "event_type_hint": "monetary_policy",
                        "split": "train",
                        "as_of": as_of,
                    },
                },
                "assignments": ["A"],
                "blind": True,
                "status": "pending",
                "created_at": "2026-12-25T00:00:00+08:00",
            }
        )
        store.add_record(
            {
                "record_id": f"R-{index:06d}-A",
                "task_id": task_id,
                "annotator": "A",
                "labels": {"event_type": "monetary_policy", "importance": "4"},
                "rationale": {"event_type": "主体美联储", "importance": "多资产显著"},
                "confidence": 0.8,
                "elapsed_ms": 1000,
                "label_source": "human_single",
            }
        )
    return store


def _gold(gate_mod, store):
    gold, _ = gate_mod.gold_records(store, "1.2.0")
    return gold


def test_gold_rows_carry_targets(export_mod, gate_mod, store_mod, tmp_path):
    store = _seed(store_mod, tmp_path / "a.db")
    gold = _gold(gate_mod, store)
    bundle = export_mod.derive_targets(store, gold, prices_path=_write_prices(tmp_path))

    assert bundle["coverage"] == 1.0
    assert bundle["tau"] == pytest.approx(0.001)

    result = gate_mod.evaluate(store, _schema(), targets=bundle)
    assert result["pass"] is True

    written = export_mod.export(
        store,
        _schema(),
        "sha256:aaaabbbb",
        result,
        result["gold"],
        tmp_path / "out",
        today="20261225",
        targets=bundle,
    )
    assert written["exit_code"] == 0
    rows = [
        json.loads(line) for line in Path(written["gold_path"]).read_text().splitlines() if line
    ]
    assert len(rows) == 2
    for row in rows:
        assert row["schema_version"] == "1.2.0"
        assert row["target_risk_on_24h"] == pytest.approx(EXPECTED_RISK_ON)
        assert row["target_macro_24h"] == pytest.approx(EXPECTED_MACRO)
        assert row["neutral_tau"] == pytest.approx(0.001)
    store.close()


def test_manifest_carries_target_stats_and_passes_contract(
    tmp_path, export_mod, gate_mod, store_mod
):
    from jsonschema import Draft202012Validator

    store = _seed(store_mod, tmp_path / "b.db")
    gold = _gold(gate_mod, store)
    bundle = export_mod.derive_targets(store, gold, prices_path=_write_prices(tmp_path))
    result = gate_mod.evaluate(store, _schema(), targets=bundle)

    written = export_mod.export(
        store,
        _schema(),
        "sha256:ccccdddd",
        result,
        result["gold"],
        tmp_path / "out2",
        today="20261225",
        targets=bundle,
    )
    manifest = written["manifest"]
    assert manifest["target_coverage"] == pytest.approx(1.0)
    assert manifest["tau"] == pytest.approx(0.001)
    assert manifest["baseline_lift"] == pytest.approx(0.034)
    assert manifest["missing_reason_histogram"] == {}
    Draft202012Validator(json.loads(CONTRACT.read_text(encoding="utf-8"))).validate(manifest)
    store.close()


def test_sft_assistant_has_targets_and_user_has_no_leak(tmp_path, export_mod, gate_mod, store_mod):
    store = _seed(store_mod, tmp_path / "c.db")
    gold = _gold(gate_mod, store)
    bundle = export_mod.derive_targets(store, gold, prices_path=_write_prices(tmp_path))
    result = gate_mod.evaluate(store, _schema(), targets=bundle)

    written = export_mod.export(
        store,
        _schema(),
        "sha256:eeeeffff",
        result,
        result["gold"],
        tmp_path / "out3",
        today="20261225",
        targets=bundle,
    )
    rows = [json.loads(line) for line in Path(written["sft_path"]).read_text().splitlines() if line]
    user = rows[0]["messages"][0]["content"]
    assistant = json.loads(rows[0]["messages"][1]["content"])
    assert assistant["targets"]["risk_on_24h"] == pytest.approx(EXPECTED_RISK_ON)
    assert assistant["targets"]["macro_24h"] == pytest.approx(EXPECTED_MACRO)
    for word in ("targets", "target_", "risk_on_24h", "macro_24h"):
        assert word not in user
    store.close()


def test_missing_price_cache_degrades_to_explicit_null(tmp_path, export_mod, gate_mod, store_mod):
    store = _seed(store_mod, tmp_path / "d.db")
    gold = _gold(gate_mod, store)
    bundle = export_mod.derive_targets(store, gold, prices_path=tmp_path / "not-pulled.csv")

    assert bundle["coverage"] == 0.0
    assert bundle["tau"] == pytest.approx(0.001)
    assert "prices_missing" in bundle["missing_reason_histogram"]

    result = gate_mod.evaluate(store, _schema(), targets=bundle)
    # 覆盖率 0 < 0.98：门禁拦下，不发布 gold
    assert result["pass"] is False
    coverage = next(row for row in result["checks"] if row["name"] == "G-target-coverage")
    assert coverage["applicable"] is True and coverage["pass"] is False

    written = export_mod.export(
        store,
        _schema(),
        "sha256:11223344",
        result,
        result["gold"],
        tmp_path / "out4",
        today="20261225",
        targets=bundle,
    )
    assert (written["exit_code"], written["gold_path"]) == (3, None)
    manifest = written["manifest"]
    assert manifest["target_coverage"] == pytest.approx(0.0)
    assert manifest["missing_reason_histogram"]["prices_missing"] == 2
    store.close()


def test_null_target_rows_excluded_from_gold(tmp_path, export_mod, gate_mod, store_mod):
    """一条有 target、一条锚点在数据起点前（不可算）→ 只导出可算那条。"""
    store = _seed(store_mod, tmp_path / "e.db", count=1)
    store.create_task(
        {
            "task_id": "T-20261225-000099",
            "schema_id": "news_event_v1",
            "schema_version": "1.2.0",
            "item": {
                "item_id": "e99",
                "source": "29.event_samples",
                "text": "事件99：数据起点之前的旧事件",
                "context": {
                    "event_type_hint": "monetary_policy",
                    "split": "train",
                    "as_of": "2020-01-02T14:30:00Z",
                },
            },
            "assignments": ["A"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-25T00:00:00+08:00",
        }
    )
    store.add_record(
        {
            "record_id": "R-000099-A",
            "task_id": "T-20261225-000099",
            "annotator": "A",
            "labels": {"event_type": "monetary_policy", "importance": "4"},
            "rationale": {"event_type": "主体美联储", "importance": "多资产显著"},
            "confidence": 0.8,
            "elapsed_ms": 1000,
            "label_source": "human_single",
        }
    )
    gold = _gold(gate_mod, store)
    bundle = export_mod.derive_targets(store, gold, prices_path=_write_prices(tmp_path))
    assert bundle["coverage"] == pytest.approx(0.5)

    result = gate_mod.evaluate(store, _schema(), targets=bundle)
    # 覆盖率 0.5 < 0.98，门禁失败：不允许把缺口样本当训练数据发布
    assert result["pass"] is False
    written = export_mod.export(
        store,
        _schema(),
        "sha256:55667788",
        result,
        result["gold"],
        tmp_path / "out5",
        today="20261225",
        targets=bundle,
    )
    assert written["exit_code"] == 3
    assert written["manifest"]["missing_reason_histogram"]
    store.close()
