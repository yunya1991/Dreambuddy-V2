"""P1-2 拆分组件: EventReceiver

从 kline_event_handler.py 拆出的 K线事件接收 + L1 R向量 + AGI-A签名 + entry23 心跳职责。

来源: SPEC v0.3 §2.B — kline_event_handler 多职责缝合体拆分
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)


class EventReceiver:
    """K线事件接收器 — 从 KlineEventHandler 拆出的内聚组件.

    职责:
      1. receive_kline: L1 R向量计算 + AGI-A 路径签名
      2. write_heartbeat: entry23 独立心跳（原子写 runtime/entry23_heartbeat.json）
    """

    def __init__(self, mode: str = "MVP", router: Any = None) -> None:
        self.mode = mode
        # 延迟创建 EngineRouter，避免循环导入
        if router is not None:
            self._router = router
        else:
            from dreambuddy_evolution.engines.engine_router import EngineRouter

            self._router = EngineRouter()

    def receive_kline(
        self,
        kline_data: dict[str, Any],
        rv: Any = None,
        router: Any = None,
    ) -> dict[str, Any]:
        """接收 K线收盘事件 → L1 R向量 + AGI-A 签名.

        Args:
            kline_data: K线数据 dict
            rv: ResistanceVector 实例
            router: 可选 EngineRouter（覆盖 self._router）

        Returns:
            dict 含 symbol / r_vector / agi_signature
        """
        symbol = str(kline_data.get("symbol", "UNKNOWN"))
        _router = router or self._router

        # ============ 1. L1 R 向量计算 ============
        r_vector = rv.calculate(symbol, kline_data) if rv is not None else {}

        # ============ AGI 增强点 A: SignatureEngine 路径签名（只读） ============
        agi_signature = None
        try:
            closes_raw = kline_data.get("close", [])
            if isinstance(closes_raw, (list, np.ndarray)) and len(closes_raw) >= 10:
                sig_engine = _router.get_sig_engine()
                if sig_engine is not None:
                    path = np.array(closes_raw, dtype=float)
                    sig = _router.agi_enhance(
                        "enable_signature_engine",
                        fn=sig_engine.signature,
                        fallback=None,
                        path=path,
                    )
                    if sig is not None and len(sig) > 0:
                        agi_signature = {
                            "dim": int(len(sig)),
                            "norm": round(float(np.linalg.norm(sig)), 6),
                            "first": round(float(sig[0]), 6),
                        }
                        logger.debug(
                            "[AGI-A] %s signature dim=%d norm=%.4f",
                            symbol,
                            agi_signature["dim"],
                            agi_signature["norm"],
                        )
        except Exception as e:
            logger.debug("[FO-AGI-A] signature fail: %s", e)

        return {
            "symbol": symbol,
            "r_vector": r_vector,
            "agi_signature": agi_signature,
        }

    def write_heartbeat(self, symbol: str) -> None:
        """entry23 独立心跳（S1：与 29 事件影子状态解耦）.

        每次 K 线收盘原子写 ``runtime/entry23_heartbeat.json``，供 15 监控
        `entry23_heartbeat` 判定进程存活；可用 ``ENTRY23_HEARTBEAT_PATH`` 覆盖。
        FAIL-OPEN：任何异常只告警，不影响主链路。
        """
        try:
            override = os.getenv("ENTRY23_HEARTBEAT_PATH", "").strip()
            if override:
                path = Path(override)
            else:
                path = Path(__file__).resolve().parents[2] / "runtime" / "entry23_heartbeat.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "updated_at": datetime.now().isoformat(),
                "symbol": str(symbol or "UNKNOWN"),
                "mode": self.mode,
                "pid": os.getpid(),
            }
            tmp_path = path.with_suffix(path.suffix + ".tmp")
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_path, path)
        except Exception as e:
            logger.warning("[Heartbeat] write fail (FAIL-OPEN): %s", e)
