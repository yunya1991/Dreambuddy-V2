"""seed_pm_links CLI 接线测试：假 repository，验证记录构造与写库调用。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
for _path in (_PROJECT_ROOT / "19-数据访问层", _PROJECT_ROOT / "29-事件驱动策略系统" / "scripts"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))


class _FakeRepo:
    def __init__(self):
        self.records = []
        self.batch_id = None

    def write_market_links(self, records, *, batch_id):
        self.records = list(records)
        self.batch_id = batch_id
        return SimpleNamespace(written_count=len(self.records))


def _market(uid: str, venue: str, source_market_id: str, question: str):
    return SimpleNamespace(
        market_uid=uid,
        venue=venue,
        source_market_id=source_market_id,
        question=question,
        event_title="",
        description="",
        source_category="",
    )


def test_cli_writes_links_for_mappable_markets(tmp_path, monkeypatch):
    import seed_pm_links

    repo = _FakeRepo()
    markets = [
        _market("polymarket:fomc", "polymarket", "fomc", "Will the Fed cut interest rates?"),
        _market("polymarket:btc", "polymarket", "btc", "Will Bitcoin reach 100k?"),
        _market("polymarket:pol", "polymarket", "pol", "Who will win the presidential election?"),
    ]
    monkeypatch.setattr(seed_pm_links, "_load_markets", lambda _as_of: (repo, markets))
    out = tmp_path / "report.json"

    code = seed_pm_links.main(["--out", str(out)])

    assert code == 0
    assert repo.batch_id and repo.batch_id.startswith("pm-links:")
    targets = sorted(record.target_id for record in repo.records)
    assert targets == ["crypto_l1l2", "rates_credit"]
    assert all(record.target_type == "topic" for record in repo.records)
    assert all(record.status == "active" for record in repo.records)
    assert out.is_file()


def test_cli_dry_run_does_not_write(tmp_path, monkeypatch):
    import seed_pm_links

    repo = _FakeRepo()
    markets = [_market("polymarket:btc", "polymarket", "btc", "Bitcoin above 90k?")]
    monkeypatch.setattr(seed_pm_links, "_load_markets", lambda _as_of: (repo, markets))

    code = seed_pm_links.main(["--dry-run", "--out", str(tmp_path / "r.json")])

    assert code == 0
    assert repo.records == []
