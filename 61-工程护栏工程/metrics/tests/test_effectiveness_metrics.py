"""GR-F4 有效性 metrics 采集回归测试（拦截率 / 返工率代理 / 白名单递减）。

SPEC-DUAL-GUARDRAIL-AUTONOMOUS-EVOLUTION §8 P2：有效性 metrics（拦截率/返工率/
白名单递减）监控扩展——61 metrics 侧采集骨架。

口径（诚实标注）：
  - SES 拦截率：eval_store.json reports 裁决分布，拦截 = 非 PASS（BLOCK/INCONCLUSIVE/OTHER）；
  - 返工率**代理**：接力账本 (rejected+blocked)/backlog 总数，非精确返工次数；
  - 白名单递减：B-003 白名单数据行数快照（D2 只减不增），趋势靠历史报告对比。

外部运行态（eval_store/ledger 在 ~/.local/share，CI 不存在）缺失必须 fail-open：
返回 None 并在报告中标注 unavailable，不得让 make metrics / make check 失败。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

METRICS_DIR = Path(__file__).resolve().parents[1]
MODULE_PATH = METRICS_DIR / "collect.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("collect_effectiveness", MODULE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


collect = _load_module()


# ── count_eval_verdicts（SES 拦截率）───────────────────────────────
def _write(path: Path, obj) -> Path:
    path.write_text(json.dumps(obj), encoding="utf-8")
    return path


def test_count_eval_verdicts_counts_and_rate(tmp_path):
    p = _write(
        tmp_path / "eval_store.json",
        {
            "reports": {
                "A": {"verdict": "PASS"},
                "B": {"verdict": "BLOCK"},
                "C": {"verdict": "INCONCLUSIVE"},
                "D": {"verdict": "pass"},  # 大小写不敏感
            }
        },
    )
    out = collect.count_eval_verdicts(p)
    assert out["total"] == 4
    assert out["by_verdict"]["PASS"] == 2
    assert out["by_verdict"]["BLOCK"] == 1
    assert out["by_verdict"]["INCONCLUSIVE"] == 1
    assert out["intercepted"] == 2  # 非 PASS 一律拦截口径
    assert out["interception_rate"] == 0.5


def test_count_eval_verdicts_empty_reports(tmp_path):
    p = _write(tmp_path / "eval_store.json", {"reports": {}})
    out = collect.count_eval_verdicts(p)
    assert out["total"] == 0
    assert out["interception_rate"] is None  # 除零保护：无裁决不报比率


def test_count_eval_verdicts_missing_file(tmp_path):
    assert collect.count_eval_verdicts(tmp_path / "nope.json") is None


def test_count_eval_verdicts_corrupt_json(tmp_path):
    p = tmp_path / "eval_store.json"
    p.write_text("not json", encoding="utf-8")
    assert collect.count_eval_verdicts(p) is None


# ── summarize_ledger（返工率代理）──────────────────────────────────
def test_summarize_ledger_status_and_rework(tmp_path):
    p = _write(
        tmp_path / "progress_ledger.json",
        {
            "backlog": [
                {"id": "a", "status": "done", "attempt_count": 1},
                {"id": "b", "status": "rejected", "attempt_count": 1},
                {"id": "c", "status": "blocked", "attempt_count": 0},
                {"id": "d", "status": "done", "attempt_count": 2},
            ]
        },
    )
    out = collect.summarize_ledger(p)
    assert out["total"] == 4
    assert out["by_status"] == {"done": 2, "rejected": 1, "blocked": 1}
    assert out["attempt_sum"] == 4
    assert out["rework_rate"] == 0.5  # (rejected+blocked)/total 代理


def test_summarize_ledger_tolerates_missing_fields(tmp_path):
    p = _write(
        tmp_path / "progress_ledger.json",
        {"backlog": [{"id": "x"}, {"status": "pending", "attempt_count": 1}]},
    )
    out = collect.summarize_ledger(p)
    assert out["total"] == 2
    assert out["by_status"].get("unknown") == 1
    assert out["attempt_sum"] == 1


def test_summarize_ledger_missing_file(tmp_path):
    assert collect.summarize_ledger(tmp_path / "nope.json") is None


# ── count_whitelist（白名单递减快照）───────────────────────────────
def test_count_whitelist_counts_data_lines_only(tmp_path):
    p = tmp_path / "sys_path_whitelist.tsv"
    p.write_text(
        "# 注释头\n\n/a.py\n/b.py\n  # 缩进注释\n\n/c.py\n",
        encoding="utf-8",
    )
    assert collect.count_whitelist(p) == 3


def test_count_whitelist_missing_file(tmp_path):
    assert collect.count_whitelist(tmp_path / "nope.tsv") is None


# ── collect_effectiveness（fail-open 组装）─────────────────────────
def test_collect_effectiveness_fail_open_when_external_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(collect, "EVAL_STORE", tmp_path / "no1.json")
    monkeypatch.setattr(collect, "PROGRESS_LEDGER", tmp_path / "no2.json")
    monkeypatch.setattr(collect, "WHITELIST_TSV", tmp_path / "no3.tsv")
    out = collect.collect_effectiveness()
    assert out == {"ses_verdicts": None, "ledger": None, "whitelist_lines": None}


def test_collect_effectiveness_real_whitelist_available():
    # 白名单是 61 域自有资产（入仓），必须真实可得且为正
    out = collect.collect_effectiveness()
    assert isinstance(out["whitelist_lines"], int)
    assert out["whitelist_lines"] > 0


# ── 报告渲染 ────────────────────────────────────────────────────────
def test_render_effectiveness_lines_with_data():
    lines = collect._render_effectiveness_lines(
        {
            "ses_verdicts": {
                "total": 8,
                "by_verdict": {"PASS": 2, "BLOCK": 1, "INCONCLUSIVE": 5, "OTHER": 0},
                "intercepted": 6,
                "interception_rate": 0.75,
            },
            "ledger": {
                "total": 12,
                "by_status": {"done": 4, "rejected": 5, "blocked": 3},
                "attempt_sum": 10,
                "rework_rate": 0.6667,
            },
            "whitelist_lines": 2222,
        }
    )
    text = "\n".join(lines)
    assert "拦截率" in text and "0.75" in text
    assert "0.6667" in text
    assert "2222" in text


def test_render_effectiveness_lines_unavailable():
    lines = collect._render_effectiveness_lines(
        {"ses_verdicts": None, "ledger": None, "whitelist_lines": None}
    )
    text = "\n".join(lines)
    assert "unavailable" in text  # 缺失必须显式标注，禁止臆造数字
