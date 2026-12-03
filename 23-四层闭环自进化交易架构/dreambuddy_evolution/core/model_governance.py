"""模型治理设施：月度退化自检 + 上线门禁（系统内代码自动触发，无外部调度）.

治理规则（用户确认 2026-12-03，硬约束）：
  1. 评测台为固定设施：每月自动将【在线模型】与【基准 soft 等权】对比，
     退化（regressed=True）→ 标记 needs_retrain，提示走路线②③重训。
  2. 新模型上线必须过门禁：候选 ckpt 须同时优于【基准】与【在线】模型
     （夏普/回撤为主），否则不 promote 为主 ckpt。

设计：
  - 月度自检由 entry_runner 主循环按时间门控触发（后台线程，FAIL-OPEN，不阻塞巡检）。
  - 上线门禁由训练脚本在选版本时同步调用（离线，可接受较重回测）。
  - 状态持久化到 data/model_governance_state.json（进程重启不重复触发）。
"""

from __future__ import annotations

import argparse
import json
import logging
import threading
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
_STATE_PATH = _DATA_DIR / "model_governance_state.json"
DEFAULT_ONLINE_CKPT = str(_DATA_DIR / "neural_sde_v1.pt")
MONTH_SECONDS = 28 * 24 * 3600  # 月度≈28 天

# 进程内后台触发去重
_bg_lock = threading.Lock()
_bg_running = False


def _load_state() -> dict:
    try:
        if _STATE_PATH.exists():
            return json.loads(_STATE_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.debug("model_governance 状态读取失败: %s", exc)
    return {}


def _save_state(state: dict) -> None:
    try:
        _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        logger.debug("model_governance 状态写入失败: %s", exc)


def monthly_check_due(now: Optional[float] = None, state: Optional[dict] = None) -> bool:
    """距上次月度自检是否已 ≥28 天（纯函数，可测）."""
    now = time.time() if now is None else now
    state = _load_state() if state is None else state
    last = float(state.get("last_monthly_check", 0.0) or 0.0)
    return (now - last) >= MONTH_SECONDS


def _build_args(
    online_ckpt, candidate_ckpt, max_origins, out, ablate: bool = False
) -> argparse.Namespace:
    return argparse.Namespace(
        arms="hard,soft",
        ckpt=None,
        gate_online=online_ckpt,
        gate_candidate=candidate_ckpt,
        step=12,
        horizon=20,
        n_paths=200,
        test_frac=0.3,
        max_origins=max_origins,
        ablate=ablate,
        out=out,
    )


def run_monthly_check(online_ckpt: Optional[str] = None, max_origins: int = 60) -> dict:
    """同步跑一次月度退化自检（在线 vs 基准）。FAIL-OPEN，绝不抛异常."""
    try:
        from dreambuddy_evolution.scripts import oos_router_ab

        online = online_ckpt or DEFAULT_ONLINE_CKPT
        out = str(_DATA_DIR / "monthly_regression_report.json")
        args = _build_args(online, None, max_origins, out)
        report = oos_router_ab.run(args)
        regression = report.get("regression", {})
        logger.info(
            "[治理] 月度自检 regressed=%s reasons=%s",
            regression.get("regressed"),
            regression.get("reasons"),
        )
        state = _load_state()
        state["last_monthly_check"] = time.time()
        state["last_regression"] = regression
        _save_state(state)
        return regression
    except Exception as exc:  # noqa: BLE001 — 自检失败绝不影响交易
        logger.warning("[治理] 月度自检失败(FAIL-OPEN): %s", exc)
        state = _load_state()
        state["last_monthly_check"] = time.time()
        state["last_error"] = f"{type(exc).__name__}: {exc}"
        _save_state(state)
        return {"regressed": False, "needs_retrain": False, "error": str(exc)}


def maybe_run_monthly_check_async(online_ckpt: Optional[str] = None, max_origins: int = 60) -> bool:
    """若到期且未在跑，则后台线程触发月度自检。返回是否触发."""
    global _bg_running
    try:
        if not monthly_check_due():
            return False
        with _bg_lock:
            if _bg_running:
                return False
            _bg_running = True

        def _job():
            global _bg_running
            try:
                run_monthly_check(online_ckpt=online_ckpt, max_origins=max_origins)
            finally:
                _bg_running = False

        threading.Thread(target=_job, name="model-governance-monthly", daemon=True).start()
        logger.info("[治理] 月度退化自检已后台触发")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("[治理] 月度自检触发跳过: %s", exc)
        return False


def gate_candidate(
    candidate_ckpt: str,
    online_ckpt: Optional[str] = None,
    max_origins: int = 60,
    ablate: bool = False,
) -> dict:
    """上线门禁：候选必须同时优于基准与在线。FAIL-OPEN 默认**不**通过（保守）."""
    try:
        from dreambuddy_evolution.scripts import oos_router_ab

        online = online_ckpt or DEFAULT_ONLINE_CKPT
        out = str(_DATA_DIR / "promotion_gate_report.json")
        args = _build_args(online, candidate_ckpt, max_origins, out, ablate=ablate)
        report = oos_router_ab.run(args)
        promotion = report.get("promotion", {})
        logger.info(
            "[治理] 上线门禁 promote=%s reasons=%s",
            promotion.get("promote"),
            promotion.get("reasons"),
        )
        return promotion
    except Exception as exc:  # noqa: BLE001
        logger.warning("[治理] 上线门禁异常(FAIL-OPEN 不通过): %s", exc)
        return {"promote": False, "reasons": [f"门禁异常: {type(exc).__name__}: {exc}"]}
