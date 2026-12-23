"""aux_context 四维辅证入口单测（SPEC-29 §3.2 / §3.3 / §3.4 / §3.6，PLAN T2）。

覆盖：
* 严格 as_of：as_of 之后的数据（含暴跌/放量）不得影响任何一维，``n_truncated`` 计数；
* 微观维默认关闭（``AUX_DIM_MICRO_ENABLED=0``，训练/生产双侧同开关）；
* 广度维桶数 <3 → 降级 ``insufficient_n``，不臆造；
* 宏观维：40 产物缺失 → 走 19 DAL 兜底；产物不可用/未来 → 明确 ``no_macro_product``；
* 全缺失 → ``available_n=0`` 且不抛错；provider 异常 FAIL-OPEN；
* 返回结构含 SPEC §3.2 要求的全部键（含仅宏观维产出的 ``tighten_mult``）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.aux_context import AUX_DIMS, AuxProvider, aux_context
from event_driven.dal_features import DalFeatureBuilder

_UTC = timezone.utc
START = datetime(2026, 1, 1, tzinfo=_UTC)
AS_OF = datetime(2026, 11, 18, tzinfo=_UTC)

_DIM_KEYS = {
    "available",
    "support",
    "tighten_mult",
    "degraded",
    "source",
    "as_of",
    "detail",
}


@pytest.fixture(autouse=True)
def _clear_aux_env(monkeypatch):
    """默认关闭是硬约束：每个用例都从「两个开关均未设置」起跑。"""
    monkeypatch.delenv("AUX_DIM_MICRO_ENABLED", raising=False)
    monkeypatch.delenv("AUX_DIM_MACRO_ENABLED", raising=False)


def _bars(
    closes: list[float], *, start: datetime = START, volume: float = 1000.0
) -> list[tuple[datetime, float, float, float, float, float]]:
    """构造日线 bar：``(ts, open, high, low, close, volume)``（high>low，量能恒定）。"""
    rows = []
    for index, close in enumerate(closes):
        rows.append(
            (
                start + timedelta(days=index),
                float(close),
                float(close) * 1.01,
                float(close) * 0.99,
                float(close),
                volume,
            )
        )
    return rows


def _book(buckets: dict[str, list[float]]) -> dict[str, list]:
    return {name: _bars(closes) for name, closes in buckets.items()}


class _BoomProvider:
    """故意抛异常的 provider，用于验证 FAIL-OPEN。"""

    name = "boom"

    def support(self, bucket, as_of, context):
        raise RuntimeError("provider down")


class _FakeRepo:
    """按 (sub_category, metric_name) 返回序列的只读 DAL repo（对齐 test_dal_features 口径）。"""

    def __init__(self, series: dict[tuple[str, str], list[tuple[datetime, float]]]) -> None:
        self.series = series

    def query_metric_by_time(self, sub_category, metric_name, start_ts, end_ts):
        points = self.series.get((sub_category, metric_name), [])
        return [
            ("test", metric_name, value, moment)
            for moment, value in points
            if start_ts <= moment < end_ts
        ]


# ----------------------------------------------------------------------
# ① 严格 as_of 截断
# ----------------------------------------------------------------------
def test_as_of_cuts_off_future_bars():
    """as_of 之后塞入暴跌 + 放量，技术/广度两维结果必须与「截断到 as_of」完全一致。"""
    closes = [100.0 + 0.2 * index for index in range(250)]
    closes += [max(55.0, 300.0 - 5.0 * index) for index in range(50)]
    bars = _bars(closes)
    t0 = START + timedelta(days=250)

    full = aux_context("crypto_l1l2", t0, bars_by_bucket={"crypto_l1l2": bars})
    truncated = aux_context(
        "crypto_l1l2",
        t0,
        bars_by_bucket={"crypto_l1l2": [bar for bar in bars if bar[0] <= t0]},
    )

    assert full["dims"]["tech"]["available"] is True
    assert full["dims"]["tech"]["support"] == truncated["dims"]["tech"]["support"]
    assert full["dims"]["tech"]["detail"]["n_truncated"] == 49
    assert truncated["dims"]["tech"]["detail"]["n_truncated"] == 0

    # 未来数据若可见（把 as_of 推到最后一根）结果必然不同 —— 证明截断真的在起作用
    later = aux_context(
        "crypto_l1l2", START + timedelta(days=299), bars_by_bucket={"crypto_l1l2": bars}
    )
    assert later["dims"]["tech"]["support"] != full["dims"]["tech"]["support"]


# ----------------------------------------------------------------------
# ② 微观维默认关闭
# ----------------------------------------------------------------------
def test_micro_dim_disabled_by_default():
    result = aux_context("crypto_l1l2", AS_OF, bars_by_bucket=_book({"crypto_l1l2": [100.0] * 30}))
    micro = result["dims"]["micro"]
    assert micro["available"] is False
    assert micro["support"] == 0.5
    assert micro["degraded"] == "not_enabled"
    assert "AUX_DIM_MICRO_ENABLED" in micro["detail"]["reason"]
    assert any(item.startswith("micro:") for item in result["degraded"])


def test_micro_dim_enabled_only_for_crypto_bucket(monkeypatch):
    """开关打开后只对 crypto_l1l2 生效；其他桶降级为 no_series（不臆造）。"""
    monkeypatch.setenv("AUX_DIM_MICRO_ENABLED", "1")
    bars = [(AS_OF - timedelta(days=39 - index), 0.01 * (index % 5)) for index in range(40)]
    oi = [(moment, 1000.0 + index * 40.0) for index, (moment, _) in enumerate(bars)]
    repo = _FakeRepo(
        {
            ("funding_rate", "funding_rate_pct"): bars,
            ("derivatives_spot", "fut_open_interest_usd"): oi,
        }
    )
    builder = DalFeatureBuilder(repo, query_end=AS_OF + timedelta(days=1))

    crypto = aux_context("crypto_l1l2", AS_OF, dal=builder)["dims"]["micro"]
    assert crypto["available"] is True
    assert 0.0 <= crypto["support"] <= 1.0
    assert "dal_funding_z" in crypto["detail"]["values"]
    assert crypto["detail"]["missing_terms"] == []

    fx = aux_context("fx", AS_OF, dal=builder)["dims"]["micro"]
    assert fx["available"] is False
    assert fx["degraded"] == "no_series"


# ----------------------------------------------------------------------
# ③ 广度维桶数不足降级
# ----------------------------------------------------------------------
def test_breadth_degrades_when_buckets_lt_3():
    result = aux_context(
        "crypto_l1l2",
        AS_OF,
        bars_by_bucket=_book({"crypto_l1l2": [100.0 + index for index in range(30)]}),
    )
    breadth = result["dims"]["breadth"]
    assert breadth["available"] is False
    assert breadth["degraded"] == "insufficient_n"
    assert breadth["support"] == 0.5
    assert breadth["detail"]["n_buckets"] == 1


def test_breadth_support_is_extremity_of_breadth():
    """3 涨 1 跌 → ev_x_breadth=0.75 → support=|0.75−0.5|·2=0.5。"""
    book = _book(
        {
            "crypto_l1l2": [100.0 + index for index in range(30)],
            "us_index": [200.0 + index for index in range(30)],
            "energy": [80.0 + index for index in range(30)],
            "precious_metal": [50.0 - index for index in range(30)],
        }
    )
    breadth = aux_context("crypto_l1l2", AS_OF, bars_by_bucket=book)["dims"]["breadth"]
    assert breadth["available"] is True
    assert breadth["detail"]["breadth"] == pytest.approx(0.75)
    assert breadth["support"] == pytest.approx(0.5)
    assert "ev_x_matrix_corr" in breadth["detail"]["cross_agg"]  # 只进 detail


# ----------------------------------------------------------------------
# ④ 宏观维：40 产物缺失 → DAL 兜底；产物不可用 → 明确缺口
# ----------------------------------------------------------------------
def test_macro_degrades_when_product_missing_and_dal_empty(monkeypatch):
    monkeypatch.setenv("AUX_DIM_MACRO_ENABLED", "1")
    macro = aux_context("crypto_l1l2", AS_OF, macro=lambda: {})["dims"]["macro"]
    assert macro["available"] is False
    assert macro["degraded"] == "no_macro_product"
    assert macro["tighten_mult"] == 1.0


def test_macro_falls_back_to_dal_magnitude_mapping(monkeypatch):
    monkeypatch.setenv("AUX_DIM_MACRO_ENABLED", "1")
    macro = aux_context(
        "crypto_l1l2",
        AS_OF,
        macro=lambda: {"prob_change_7d": 0.2, "dfii10_delta_5d_bp": 25.0},
    )["dims"]["macro"]
    assert macro["available"] is True
    assert macro["source"] == "dal/fedwatch+DFII10"
    assert 0.6 <= macro["tighten_mult"] < 1.0
    assert macro["support"] == 0.5  # 宏观维不产出双向 support
    assert set(macro["detail"]["used_terms"]) == {"prob_change_7d", "dfii10_delta_5d_bp"}


def test_macro_product_state_mapping_and_future_product_ignored(monkeypatch):
    monkeypatch.setenv("AUX_DIM_MACRO_ENABLED", "1")
    product = {"state": "risk_off", "as_of": "2026-11-01T00:00:00Z"}
    macro = aux_context("crypto_l1l2", AS_OF, macro=product)["dims"]["macro"]
    assert macro["available"] is True
    assert macro["tighten_mult"] == pytest.approx(0.6)
    assert macro["source"] == "40/macro_constraint.json"
    assert macro["detail"]["state"] == "risk_off"

    future = {"state": "risk_on", "as_of": "2026-12-01T00:00:00Z"}
    ignored = aux_context("crypto_l1l2", AS_OF, macro=future)["dims"]["macro"]
    assert ignored["available"] is False
    assert ignored["degraded"] == "no_macro_product"


def test_macro_disabled_by_default():
    macro = aux_context("crypto_l1l2", AS_OF)["dims"]["macro"]
    assert macro["available"] is False
    assert macro["degraded"] == "not_enabled"
    assert macro["tighten_mult"] == 1.0


# ----------------------------------------------------------------------
# ⑤ 全缺失 + 异常 FAIL-OPEN
# ----------------------------------------------------------------------
def test_all_missing_returns_zero_available_without_raising():
    result = aux_context("fx", AS_OF)
    assert result["available_n"] == 0
    assert result["degraded"]
    for name in AUX_DIMS:
        assert result["dims"][name]["available"] is False
        assert result["dims"][name]["support"] == 0.5


def test_provider_exception_is_fail_open():
    result = aux_context("crypto_l1l2", AS_OF, providers=[_BoomProvider()])
    assert result["available_n"] == 0
    assert "boom:provider_error" in result["degraded"]
    assert set(AUX_DIMS) <= set(result["dims"])  # 缺省维度补齐，结构不破


# ----------------------------------------------------------------------
# ⑥ 返回结构契约 + 技术维 v0 公式
# ----------------------------------------------------------------------
def test_result_contract_keys():
    book = _book(
        {
            "crypto_l1l2": [100.0] * 260,
            "us_index": [200.0 + index for index in range(260)],
            "energy": [80.0 - index for index in range(260)],
        }
    )
    result = aux_context("crypto_l1l2", AS_OF, bars_by_bucket=book)
    assert set(result) == {"bucket", "as_of", "dims", "available_n", "degraded"}
    assert set(result["dims"]) == set(AUX_DIMS)
    for name, dim in result["dims"].items():
        assert set(dim) == _DIM_KEYS, name
        assert 0.0 <= dim["support"] <= 1.0
        assert 0.0 < dim["tighten_mult"] <= 1.0
        assert isinstance(dim["detail"], dict)
    assert result["available_n"] == 2  # 当前只有技术/广度两维有数据
    assert result["as_of"] == AS_OF.isoformat()


def test_tech_support_rank_saturates_on_constant_series():
    """常数序列（MA200 偏离 0、ATR 比 1、量比 1）→ 日频 raw 恒 0 → 分位 rank 恒 1.0。

    rank 口径是「过去窗口内 raw ≤ 当日 raw 的占比」（SPEC §3.3 rank 映射），常数序列里
    当日值与全部历史并列，故取 1.0——这是位置度量，**不是**「中性 = 0.5」的线性映射。
    """
    tech = aux_context("crypto_l1l2", AS_OF, bars_by_bucket=_book({"crypto_l1l2": [100.0] * 260}))[
        "dims"
    ]["tech"]
    assert tech["available"] is True
    assert tech["support"] == pytest.approx(1.0)
    assert tech["detail"]["raw"] == pytest.approx(0.0)
    assert tech["detail"]["rank"] == pytest.approx(1.0)
    assert tech["detail"]["missing_terms"] == []


def test_tech_support_rises_above_long_term_mean():
    """站上长期均线并持续走强 → 当日 raw 高于窗口内多数交易日（rank > 0.5）。"""
    closes = [100.0] * 220 + [100.0 + index for index in range(1, 41)]
    tech = aux_context("crypto_l1l2", AS_OF, bars_by_bucket=_book({"crypto_l1l2": closes}))["dims"][
        "tech"
    ]
    assert tech["available"] is True
    assert tech["support"] == pytest.approx(tech["detail"]["rank"])
    assert tech["support"] > 0.5


def test_tech_rank_window_uses_only_bars_up_to_as_of():
    """分位 rank 的窗口只用 ``ts ≤ as_of`` 的日频 raw：未来更极端的 raw 不得影响 support。"""
    calm = [100.0] * 280
    spike = [160.0]
    back = [100.0] * 40
    crash = [max(40.0, 160.0 - 8.0 * index) for index in range(40)]
    bars = _bars(calm + spike + back + crash)
    t0 = START + timedelta(days=320)  # 尖峰之后已回到常态，未来还有暴跌段

    full = aux_context("crypto_l1l2", t0, bars_by_bucket={"crypto_l1l2": bars})["dims"]["tech"]
    truncated = aux_context(
        "crypto_l1l2",
        t0,
        bars_by_bucket={"crypto_l1l2": [bar for bar in bars if bar[0] <= t0]},
    )["dims"]["tech"]

    assert full["available"] is True and truncated["available"] is True
    assert full["support"] == truncated["support"]
    assert full["detail"]["window_end"] == truncated["detail"]["window_end"] == t0.isoformat()
    assert full["detail"]["n_truncated"] == 40
    assert truncated["detail"]["n_truncated"] == 0
    assert full["detail"]["window_n"] == 120, "窗口满 120 个交易日，超出部分必须向前滚动而非扩张"
    assert full["detail"]["rank"] < 1.0, "尖峰日 raw 比当日更极端 → 当日不是窗口最大值"

    # 把 as_of 推到暴跌段末尾：未来极端 raw 进了窗口 → support 必须变（证明截断真的在起作用）
    later = aux_context(
        "crypto_l1l2",
        START + timedelta(days=len(bars) - 1),
        bars_by_bucket={"crypto_l1l2": bars},
    )["dims"]["tech"]
    assert later["support"] != full["support"]


def test_tech_degrades_when_rank_window_lt_20():
    """可算日频 raw 的观测 < 20 → ``available=false, degraded="insufficient_n"``（不臆造 rank）。"""
    tech = aux_context("crypto_l1l2", AS_OF, bars_by_bucket=_book({"crypto_l1l2": [100.0] * 30}))[
        "dims"
    ]["tech"]
    assert tech["available"] is False
    assert tech["degraded"] == "insufficient_n"
    assert tech["support"] == 0.5
    assert tech["detail"]["window_n"] == 11  # 30 根：ATR20 从第 20 根起可算
    assert tech["detail"]["rank"] is None


def test_invalid_as_of_degrades_every_dim():
    result = aux_context("crypto_l1l2", "not-a-date")
    assert result["available_n"] == 0
    assert result["as_of"] is None
    assert all(result["dims"][name]["degraded"] == "as_of_invalid" for name in AUX_DIMS)


def test_protocol_is_structural():
    """``AuxProvider`` 只要求 name + support，结构即可满足（不强制继承）。"""
    provider: AuxProvider = _BoomProvider()
    assert provider.name == "boom"
