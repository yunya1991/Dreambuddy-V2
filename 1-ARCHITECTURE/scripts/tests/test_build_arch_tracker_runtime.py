"""P2b 运行时指标采集：E3 shadow 停更状态 + decisions.jsonl 大小。

这两条原先是看板里硬编码的云端叙述（93MB / 停更 11-13），本地无法真实测量，
导致看板其余指标（本地实测）与这两条口径不一致。改为本地实测：
  - E3 shadow 停更时间 ← 40/shadow_status.json 的 generated_at
  - decisions.jsonl 大小 ← 50/runtime/decisions.jsonl 的文件大小
"""

import json
import os
import sys
from datetime import datetime

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TESTS_DIR)
sys.path.insert(0, SCRIPTS_DIR)

import build_arch_tracker as bat  # noqa: E402

# ── E3 shadow 停更状态 ──────────────────────────────────────────


def test_get_e3_shadow_state_reads_generated_at():
    """40/shadow_status.json 存在时应读出 generated_at（ISO 带时区）与 module。"""
    state = bat.get_e3_shadow_state()
    assert state["generated_at"] is not None
    ts = datetime.fromisoformat(state["generated_at"])
    assert ts.tzinfo is not None
    assert state["module"]  # 非空


def test_get_e3_shadow_state_derives_last_date_and_stale_days():
    """last_date = generated_at 的 MM-DD；stale_days = 今天 - 该日期（≥0）。"""
    state = bat.get_e3_shadow_state()
    assert state["last_date"] == state["generated_at"][5:10]  # MM-DD
    assert len(state["last_date"]) == 5 and state["last_date"][2] == "-"
    assert isinstance(state["stale_days"], int) and state["stale_days"] >= 0


# ── decisions.jsonl 大小 ─────────────────────────────────────────


def test_human_size_formats_bytes_kb_mb():
    """_human_size：B / K / MB 三档，与 ls -lh 口径一致（1024 进制）。"""
    assert bat._human_size(500) == "500B"
    assert bat._human_size(174 * 1024) == "174K"
    assert bat._human_size(93 * 1024 * 1024) == "93MB"
    assert bat._human_size(0) == "0B"


def test_get_decisions_jsonl_size_positive_and_human_matches_bytes():
    """本地 50/runtime/decisions.jsonl 存在：bytes>0，human 与 bytes 自洽。"""
    info = bat.get_decisions_jsonl_size()
    assert info["bytes"] > 0
    assert bat._human_size(info["bytes"]) == info["human"]


# ── 聚合：collect_metrics 含运行时字段 ───────────────────────────


def test_collect_metrics_includes_runtime_fields():
    m = bat.collect_metrics()
    for k in (
        "e3_shadow_generated_at",
        "e3_shadow_last_date",
        "e3_shadow_stale_days",
        "decisions_jsonl_bytes",
        "decisions_jsonl_size_human",
    ):
        assert k in m, f"collect_metrics 缺运行时字段 {k}"


# ── 集成：build() 产物不再残留硬编码运行时叙述 ─────────────────────


def _build_modules_by_id():
    out = bat.build()["data_js"]
    body = out.strip()[len("window.__ARCH_DATA__ = ") :].rstrip(";").strip()
    parsed = json.loads(body)
    return {mod["id"]: mod for mod in parsed["modules"]}


def test_build_module_40_drift_uses_measured_e3_date():
    """40 模块 drift/漂移风险 不应再硬编码 11-13，须使用实测 e3_shadow_last_date。"""
    mods = _build_modules_by_id()
    m = bat.collect_metrics()
    drift = mods["40"]["drift"]
    assert "11-13" not in drift, f"40 drift 仍残留硬编码 11-13：{drift}"
    assert m["e3_shadow_last_date"] in drift
    risk = mods["40"]["detail"]["漂移风险"]
    assert "11-13" not in risk
    assert m["e3_shadow_last_date"] in risk


def test_build_module_50_drift_uses_measured_decisions_size():
    """50 模块 drift/漂移风险 不应再硬编码 93MB，须使用实测 decisions_jsonl_size_human。"""
    mods = _build_modules_by_id()
    m = bat.collect_metrics()
    drift = mods["50"]["drift"]
    assert "93MB" not in drift, f"50 drift 仍残留硬编码 93MB：{drift}"
    assert m["decisions_jsonl_size_human"] in drift
    risk = mods["50"]["detail"]["漂移风险"]
    assert "93MB" not in risk
    assert m["decisions_jsonl_size_human"] in risk


def test_build_default_claimed_still_zero_mismatch():
    """新增运行时字段不进 DEFAULT_CLAIMED（属时变事实），build 不应产生新 mismatch。"""
    result = bat.build()
    mismatch = [r for r in result["validation"] if r["status"] == "mismatch"]
    assert mismatch == [], f"新增运行时字段不应引入漂移：{mismatch}"
