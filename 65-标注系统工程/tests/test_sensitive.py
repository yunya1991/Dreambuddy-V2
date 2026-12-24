"""N3 验收用例：敏感信息扫描（不阻断导出，只留痕）。"""

from __future__ import annotations


def test_phone_detected(sensitive_mod):
    assert "phone" in sensitive_mod.scan_text("请联系 13800138000 咨询")


def test_id_card_not_double_counted_as_bank_card(sensitive_mod):
    kinds = sensitive_mod.scan_text("身份证 110101199003071234")
    assert kinds == ["id_card"]


def test_email_detected(sensitive_mod):
    assert sensitive_mod.scan_text("写信到 luke@example.com") == ["email"]


def test_wallet_detected(sensitive_mod):
    assert sensitive_mod.scan_text("地址 0x1234567890abcdef1234567890abcdef12345678") == ["wallet"]


def test_bank_card_detected(sensitive_mod):
    assert sensitive_mod.scan_text("卡号 6222021234567890123") == ["bank_card"]


def test_normal_market_text_has_no_false_positive(sensitive_mod):
    assert sensitive_mod.scan_text("美联储宣布降息 50 个基点，2025-07-01 生效") == []
    assert sensitive_mod.scan_text("BTC 24 小时涨幅 3.2%，成交额 12 亿美元") == []
    assert sensitive_mod.scan_text("") == []


def test_scan_gold_reports_counts(sensitive_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "n3.db"))
    store.create_task(
        {
            "task_id": "T-20261224-000001",
            "schema_id": "news_event_v1",
            "schema_version": "1.1.0",
            "item": {
                "item_id": "e1",
                "source": "29.event_samples",
                "text": "某公司公告，联系电话 13800138000",
                "context": {"split": "train", "as_of": "2024-05-01T00:00:00"},
            },
            "assignments": ["A"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-24T00:00:00+08:00",
        }
    )
    store.create_task(
        {
            "task_id": "T-20261224-000002",
            "schema_id": "news_event_v1",
            "schema_version": "1.1.0",
            "item": {
                "item_id": "e2",
                "source": "29.event_samples",
                "text": "美联储维持利率不变",
                "context": {"split": "train", "as_of": "2024-05-02T00:00:00"},
            },
            "assignments": ["A"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-24T00:00:00+08:00",
        }
    )
    gold = [{"task_id": "T-20261224-000001"}, {"task_id": "T-20261224-000002"}]

    report = sensitive_mod.scan_gold(store, gold)

    assert report["n_scanned"] == 2
    assert report["n_hits"] == 1
    assert report["by_kind"] == {"phone": 1}
    assert report["sample"][0]["task_id"] == "T-20261224-000001"
    store.close()
