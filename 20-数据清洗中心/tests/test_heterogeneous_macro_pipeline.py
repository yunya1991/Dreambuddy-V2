"""异构 macro（treasury_auction 等）走 Silver 时必须零篡改。

背景：treasury_auction 是「事件日戳 + 稀疏 + 同日多场」的异构 macro：
  - rec.timestamp 是拍卖日（90 天窗口含历史），不是采集时间 → freshness 应豁免；
  - 同日多场拍卖靠 cusip 区分 → stable_id 必须含 key 消歧，否则 DUPLICATE_DETECTED；
  - 绝对不能走 DedupAlign 的 TIMESERIES 模式（会按 timestamp 合并同日拍卖 + resample
    到 1h + ffill/linear 捏造数据），也不能被 Outlier3LFilter clip 真实尾差极值。

因此对这类 sub_category，Pipeline 必须跳过清洗链（dedup/outlier/fillna/resample），
仅保留 adapter 往返 + gate（契约校验），再交由 DalSink 写 mm_metrics。
"""

from __future__ import annotations

from datetime import timedelta

from data_center.core.contract import DataRecord  # type: ignore


def _auction_record(*, cusip: str, date: str, tail: float, btc: float, supply: float) -> DataRecord:
    return DataRecord(
        source="treasury",
        category="macro",
        sub_category="treasury_auction",
        timestamp=f"{date}T00:00:00+00:00",
        metrics={
            "tail_bp": tail,
            "bid_to_cover": btc,
            "long_supply_bn": supply,
            "date": date,
            "key": cusip,
            "security_term": "7-Year",
        },
        events=[],
        timeseries=[],
        raw={"cusip": cusip},
    )


def _three_auctions() -> list[DataRecord]:
    # 2026-11-25 同日两场（不同 cusip）+ 2026-11-26 一场
    return [
        _auction_record(cusip="91282CRX1", date="2026-11-25", tail=6.8, btc=2.43, supply=44.0),
        _auction_record(cusip="912797VT1", date="2026-11-25", tail=0.5, btc=3.10, supply=28.0),
        _auction_record(cusip="91282CFZ9", date="2026-11-26", tail=2.0, btc=2.20, supply=35.0),
    ]


class TestHeterogeneousMacroPipeline:
    def test_skip_cleaners_preserves_all_rows_and_values(self):
        """skip_cleaners=True：gate 通过、行数不变、数值零篡改（无 resample/clip/fillna）。"""
        from data_cleaning.pipeline import DataCleaningPipeline, PipelineConfig

        recs = _three_auctions()
        pipe = DataCleaningPipeline(
            PipelineConfig(
                enforce_hard_block=False,
                fail_open=True,
                freshness_threshold=timedelta(hours=48),
                category="macro",
                skip_cleaners=True,
            )
        )
        silver = pipe.clean(
            recs, source="treasury", category="macro", sub_category="treasury_auction"
        )

        assert (
            silver.gate_passed is True
        ), f"gate issues: {[i.code.value for i in silver.quality_report]}"
        # 行数守恒：3 场拍卖 = 3 行，不得被 resample 成小时网格
        assert len(silver.df) == len(recs) == 3
        # 数值零篡改：每场拍卖的 tail_bp 与输入完全一致
        tails = sorted(silver.df["tail_bp"].tolist())
        assert tails == sorted([6.8, 0.5, 2.0])

    def test_skip_cleaners_avoids_duplicate_and_freshness_block(self):
        """skip_cleaners=True 时 gate 不应有 DUPLICATE_DETECTED / TIMESTAMP_FRESHNESS。"""
        from data_cleaning.pipeline import DataCleaningPipeline, PipelineConfig

        recs = _three_auctions()
        pipe = DataCleaningPipeline(
            PipelineConfig(
                enforce_hard_block=False,
                fail_open=True,
                freshness_threshold=timedelta(hours=48),
                category="macro",
                skip_cleaners=True,
            )
        )
        silver = pipe.clean(
            recs, source="treasury", category="macro", sub_category="treasury_auction"
        )
        codes = {i.code.value for i in silver.quality_report}
        assert "DUPLICATE_DETECTED" not in codes
        assert "TIMESTAMP_FRESHNESS" not in codes
