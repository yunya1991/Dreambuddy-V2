#!/usr/bin/env python3
"""P1b 理论周期引擎：62 理论契约 → theory_cycle.json（P3）。

定位（62 SPEC §六 + 40 docs/RESEARCH-周期理论应用-v0.1.md §7）：
  - 独立引擎、独立产物；**不被 P1–P4b 读取**（第一阶段零耦合）；
  - 只输出相位标签 / 转折点 / 数据质量，**不含任何方向量**（direction 恒为 null）；
  - 康波只读契约人工相位表（禁止滤波/FFT 自算长波相位）；
  - 库兹涅茨 / 朱格拉 = CF 带通 + Bry-Boschan 转折点；
  - 基钦 = 库存/销售四阶段（销售由 BUSINV / ISRATIO 派生），shadow_record_only；
  - 减半（kitchin 分支）= halving_theory.cycle4y_theory（纯时间锚，40 为唯一计算源）；
  - 契约缺失 / schema 不符 / reviewed_at 过期 → fail-open：不输出任何相位，退出 0。

数据：只读 19-数据访问层 mm_metrics（本地为只读镜像、云端为权威），不写任何表。
输出：40-周期神经网络系统/theory_cycle.json（原子写 tmp + os.replace）
退出码：恒 0（异常写 degraded 版本，绝不阻塞日更流水线）
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from halving_theory import (
    cycle4y_theory,
    load_daily_closes,
    market_alignment,
)
from halving_theory import load_params as load_halving_params

SCHEMA = "theory_cycle.v1"

BASE = Path(__file__).resolve().parent.parent
REPO_ROOT = BASE.parent
DEFAULT_PARAMS = BASE / "config" / "theory_cycle_params.json"
DEFAULT_OUT = BASE / "theory_cycle.json"
DEFAULT_DAL = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_CONTRACT = REPO_ROOT / "62-周期理论研究" / "theory_contract.v1.json"

KONDRATIEFF_PHASES = ("recovery", "prosperity", "recession", "depression")


# ── 基础工具 ──────────────────────────────────────────────────────


def load_params(path=None) -> dict:
    with open(path or DEFAULT_PARAMS, encoding="utf-8") as f:
        return json.load(f)


def atomic_write_json(path, obj) -> None:
    """同目录 tmp 写入后 os.replace，避免跨进程读到半截 JSON。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _month_of(ts) -> str | None:
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m")
    except (TypeError, ValueError, OSError):
        return None


# ── 取数（只读） ──────────────────────────────────────────────────


def load_series(dal_path, series_id: str, metric_name: str = "value") -> dict[str, float]:
    """只读 DAL mm_metrics → {"YYYY-MM": value}（同月多条取最后一条）。"""
    path = Path(dal_path)
    if not path.exists():
        return {}
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute(
            "SELECT timestamp, metric_value FROM mm_metrics "
            "WHERE sub_category = ? AND metric_name = ? ORDER BY timestamp ASC",
            (series_id, metric_name),
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    out: dict[str, float] = {}
    for ts, value in rows:
        if value is None:
            continue
        month = _month_of(ts)
        if month is None:
            continue
        out[month] = float(value)
    return out


def coverage(series: dict[str, float]) -> dict:
    if not series:
        return {"first": None, "last": None, "n": 0}
    keys = sorted(series)
    return {"first": keys[0], "last": keys[-1], "n": len(keys)}


def yoy(series: dict[str, float], months: int = 12) -> dict[str, float]:
    keys = sorted(series)
    out: dict[str, float] = {}
    for i in range(months, len(keys)):
        base = series[keys[i - months]]
        if not base:
            continue
        out[keys[i]] = (series[keys[i]] / base - 1.0) * 100.0
    return out


# ── 计算：带通 + 转折点 ───────────────────────────────────────────


def periods_per_year(keys: list[str], months_per_period: int = 12) -> int:
    """从中位观测间隔推断每年观测数（月频 12 / 季频 4 / 年频 1）。

    通带与最短相位必须以「观测数」表达，否则季频序列（GPDI）会被当成月频，
    7–11 年通带退化为 21–33 年（2026-12-18 实测踩坑）。
    """
    if len(keys) < 4:
        return months_per_period
    idx = [_month_index(k) for k in keys]
    gaps = sorted(
        b - a
        for a, b in zip(idx, idx[1:], strict=False)
        if a is not None and b is not None and b > a
    )
    if not gaps:
        return months_per_period
    median = gaps[len(gaps) // 2]
    if median <= 0:
        return months_per_period
    return max(1, min(months_per_period, int(round(12.0 / median))))


def bandpass(
    series: dict[str, float], band_years, periods_per_period: int = 12
) -> dict[str, float]:
    """Christiano-Fitzgerald 带通（通带 = 该层周期长度），端点必然偏差。"""
    keys = sorted(series)
    low = int(band_years[0] * periods_per_period)
    high = int(band_years[1] * periods_per_period)
    if low < 2 or len(keys) < high * 2:
        return {}
    import numpy as np
    from statsmodels.tsa.filters.cf_filter import cffilter

    x = np.asarray([series[k] for k in keys], dtype=float)
    try:
        cyc, _ = cffilter(x, low=low, high=high, drift=False)
    except Exception:
        return {}
    return {k: float(v) for k, v in zip(keys, np.asarray(cyc, dtype=float), strict=False)}


def turning_points(
    cyc: dict[str, float],
    min_phase_obs: int,
    min_half_obs: int | None = None,
    endpoint_guard_obs: int | None = None,
) -> list[dict]:
    """简化 Bry-Boschan：窗口极值 → 峰谷交替 → 最短相位 + 半周期硬校验 + 端点保护。

    三条 2026-12-18 修复（端点伪信号）：
      1. 端点保护（**首尾对称**）：首尾各 `endpoint_guard_obs` 个观测不参与极值识别——
         否则末端单调下行时最后一个点必然是窗口最小值，被误判成「谷」，相位假翻转为
         「扩张」；序列首点同理会把「数据起点恰好是本窗口最大」判成峰；
      2. 半周期硬校验：峰↔谷间隔 < 半周期且振幅未扩大 → 视为同一相位内噪声，丢弃；
      3. 最短相位 = 周期中值 × min_phase_ratio，同类连续只保留更极端者。
    """
    keys = sorted(cyc)
    half = max(1, min_phase_obs // 2)
    guard = max(1, endpoint_guard_obs if endpoint_guard_obs is not None else half)
    half_period = max(min_phase_obs, min_half_obs or min_phase_obs)
    if len(keys) < max(min_phase_obs * 4, guard * 2 + half * 2):
        return []
    values = [cyc[k] for k in keys]
    index_of = {k: i for i, k in enumerate(keys)}
    first_evaluable = guard
    last_evaluable = len(values) - 1 - guard

    # 窗口极值（不要求穿越零轴：CF 分量非严格零均值，穿越判据会漏掉整段谷）
    candidates: list[tuple[int, str]] = []
    for i, v in enumerate(values):
        if i < first_evaluable:
            continue
        if i > last_evaluable:
            break
        lo = max(0, i - half)
        hi = min(len(values), i + half + 1)
        window = values[lo:hi]
        if v == max(window):
            candidates.append((i, "peak"))
        elif v == min(window):
            candidates.append((i, "trough"))

    out: list[dict] = []
    for i, typ in candidates:
        if not out:
            out.append({"t": keys[i], "type": typ})
            continue
        last_i = index_of[out[-1]["t"]]
        if out[-1]["type"] == typ:
            # 同类连续（平台/噪声）：保留更极端者
            better = values[i] > values[last_i] if typ == "peak" else values[i] < values[last_i]
            if better:
                out[-1] = {"t": keys[i], "type": typ}
            continue
        gap = i - last_i
        if gap < min_phase_obs:
            continue
        if gap < half_period:
            # 半周期硬校验：振幅必须显著大于前一极值才允许翻转，否则视为噪声
            if len(out) < 2:
                continue
            prev_i = index_of[out[-2]["t"]]
            if abs(values[i] - values[prev_i]) <= abs(values[last_i] - values[prev_i]):
                continue
        out.append({"t": keys[i], "type": typ})
    return out


def cycles_from_turning_points(tps: list[dict]) -> dict:
    troughs = [tp for tp in tps if tp["type"] == "trough"]
    n_cycles = max(0, len(troughs) - 1)
    mean_years = None
    if n_cycles >= 1:
        first = _month_index(troughs[0]["t"])
        last = _month_index(troughs[-1]["t"])
        if first is not None and last is not None and last > first:
            mean_years = round((last - first) / 12.0 / n_cycles, 2)
    return {"n_cycles": n_cycles, "mean_cycle_years": mean_years}


def _month_index(month: str) -> int | None:
    try:
        year, mon = month.split("-")[:2]
        return int(year) * 12 + int(mon) - 1
    except (AttributeError, ValueError):
        return None


def _month_str(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _projection_from_mean(mean_years, anchor_month: str, method: str, note: str) -> dict | None:
    """投影 = 纯时间窗口（历史均长外推），不含价格、不计权。

    窗口 = 锚点 + 均长/2 ± 均长/4，只回答「下一次转折大致落在哪几个月」。
    """
    anchor = _month_index(anchor_month)
    if not mean_years or anchor is None:
        return None
    half = mean_years / 2.0
    quarter = mean_years / 4.0
    start = anchor + int(round((half - quarter) * 12))
    end = anchor + int(round((half + quarter) * 12))
    return {
        "method": method,
        "anchor": anchor_month,
        "window": [_month_str(start), _month_str(end)],
        "counts_weight": False,
        "basis": "history_only",
        "note": note,
    }


def _downsample(points: list[dict], max_points: int) -> list[dict]:
    if max_points <= 0 or len(points) <= max_points:
        return points
    step = len(points) / float(max_points)
    picked = [points[int(i * step)] for i in range(max_points)]
    if picked[-1] != points[-1]:
        picked[-1] = points[-1]
    return picked


def bandpass_layer(name: str, series: dict[str, float], cfg: dict, params: dict) -> dict:
    """库兹涅茨 / 朱格拉：带通 + 转折点 → 当前相位（phase_prior，direction 恒 null）。"""
    months_per_period = int(params["data"]["months_per_period"])
    endpoint_n = int(params["endpoint_low_conf_periods"])
    band = cfg["band_years"]
    # 通带与最短相位一律按「观测数」表达：先按数据实际频率推断每年观测数
    ppy = periods_per_year(sorted(series), months_per_period) if series else months_per_period
    # 最短相位 / 半周期 / 端点保护均以「观测数」折算，不再用 band[0]/2 的过松口径：
    #   最短相位 = 周期中值 × min_phase_ratio（方案3，juglar 9y×0.25=2.25y）
    #   半周期下限 = 通带下沿 × min_half_phase_ratio（峰谷距短于此且振幅未扩大 → 噪声）
    #   端点保护 = 最短相位的一半（首尾对称）
    center_years = (float(band[0]) + float(band[1])) / 2.0
    min_phase_obs = max(1, int(round(center_years * ppy * cfg["min_phase_ratio"])))
    min_half_obs = max(
        min_phase_obs, int(round(float(band[0]) * ppy * cfg.get("min_half_phase_ratio", 0.4)))
    )
    guard_obs = max(1, min_phase_obs // 2)

    block: dict = {
        "method": "bry_boschan_bandpass",
        "series_name": cfg["series"],
        "band_years": band,
        "periods_per_year": ppy,
        "mode": "phase_prior",
        "phase": None,
        "last_confirmed_phase": None,
        "last_confirmed_turning_point": None,
        "turning_point": None,
        "months_since_turn": None,
        "n_cycles": 0,
        "mean_cycle_years": None,
        "confidence": "none",
        "gate": "degraded",
        "endpoint_low_conf_periods": endpoint_n,
        "endpoint_low_conf": True,
        "min_phase_obs": min_phase_obs,
        "min_half_phase_obs": min_half_obs,
        "endpoint_guard_obs": guard_obs,
        "series": [],
        "turning_points": [],
        "direction": None,
        "projection": None,
        "degraded": None,
    }
    if not series:
        block["degraded"] = "data_not_collected"
        return block

    cyc = bandpass(series, band, ppy)
    if not cyc:
        block["degraded"] = "insufficient_span"
        return block

    tps = turning_points(cyc, min_phase_obs, min_half_obs, guard_obs)
    counts = cycles_from_turning_points(tps)
    keys = sorted(cyc)

    block.update(
        {
            "n_cycles": counts["n_cycles"],
            "mean_cycle_years": counts["mean_cycle_years"],
            "as_of_period": keys[-1],
            "turning_points": tps[-4:],
            "series": _downsample(
                [{"t": k, "v": round(cyc[k], 4)} for k in keys],
                int(params["series_max_points"]),
            ),
        }
    )

    gate_ok = counts["n_cycles"] >= cfg["gate_n_cycles"]
    # 相位确认窗口 = max(配置的末端低置信观测数, 极值识别禁区+1)。转折点至少要比识别
    # 边界再早一个观测才算「已确认」；否则（刚好落在边界上＝刚发生）相位一律写未定。
    confirm_obs = max(endpoint_n, guard_obs + 1)
    phase = None
    months_since = None
    last_confirmed_phase = None
    last_confirmed_tp = None
    if tps:
        last_tp = tps[-1]
        idx_last = keys.index(last_tp["t"])
        obs_since = len(keys) - 1 - idx_last
        # months_since_turn 必须是「日历月」：季频/年频下观测数会被误标为月份
        mi_now = _month_index(keys[-1])
        mi_tp = _month_index(last_tp["t"])
        months_since = (mi_now - mi_tp) if (mi_now is not None and mi_tp is not None) else obs_since
        last_confirmed_tp = last_tp["t"]
        last_confirmed_phase = "expansion" if last_tp["type"] == "trough" else "contraction"
        # 端点降级：转折点落在末端低置信区时不得宣称扩张/收缩
        endpoint_low_conf = obs_since < confirm_obs
        phase = "undetermined_endpoint" if endpoint_low_conf else last_confirmed_phase
    else:
        endpoint_low_conf = True
    block.update(
        {
            "phase": phase,
            "last_confirmed_phase": last_confirmed_phase,
            "last_confirmed_turning_point": last_confirmed_tp,
            "turning_point": last_confirmed_tp,
            "months_since_turn": months_since,
        }
    )

    block["endpoint_low_conf"] = endpoint_low_conf
    block["gate"] = "ok" if gate_ok else "degraded"
    if not gate_ok:
        block["degraded"] = "insufficient_cycles"
    if tps:
        block["confidence"] = "medium" if gate_ok and not endpoint_low_conf else "low"
    block["projection"] = _projection_from_mean(
        counts["mean_cycle_years"],
        last_confirmed_tp,
        "historical_mean_half_cycle",
        "仅时间窗口（前缀转折点 + 均长/2 ± 均长/4），不含价格、不计权",
    )
    return block


# ── 计算：基钦四阶段 ─────────────────────────────────────────────


def kitchin_phase_of(inventory_yoy: float, sales_yoy: float) -> str | None:
    """四阶段映射：库存同比 × 销售同比（需求）方向组合。"""
    if inventory_yoy is None or sales_yoy is None:
        return None
    if inventory_yoy >= 0 and sales_yoy >= 0:
        return "active_restock"
    if inventory_yoy >= 0 and sales_yoy < 0:
        return "passive_restock"
    if inventory_yoy < 0 and sales_yoy >= 0:
        return "passive_destock"
    return "active_destock"


def kitchin_layer(
    businv: dict[str, float], isratio: dict[str, float], cfg: dict, params: dict
) -> dict:
    """基钦（US 口径）：库存/销售比 × 销售变动 → 四阶段，shadow_record_only。"""
    block: dict = {
        "method": "inventory_sales_ratio_4phase_us",
        "proxy_domain": "US",
        "series_name": cfg["inventory_series"],
        "ratio_series": cfg["ratio_series"],
        "mode": "shadow_record_only",
        "counts_weight": False,
        "phase": None,
        "phase_since": None,
        "phase_months": None,
        "as_of_period": None,
        "data_lag_months": cfg["data_lag_months"],
        "confirmed": False,
        "confidence": "none",
        "gate": "degraded",
        "structural_break": cfg["structural_break"],
        "series": [],
        "projection": None,
        "direction": None,
        "degraded": None,
    }
    if not businv or not isratio:
        block["degraded"] = "data_not_collected"
        return block

    sales = {m: businv[m] / isratio[m] for m in sorted(businv) if isratio.get(m)}
    inv_yoy = yoy(businv, cfg["yoy_months"])
    sales_yoy = yoy(sales, cfg["yoy_months"])
    months = sorted(set(inv_yoy) & set(sales_yoy))
    if len(months) < cfg["yoy_months"] * 2:
        block["degraded"] = "insufficient_span"
        return block

    phases = [(m, kitchin_phase_of(inv_yoy[m], sales_yoy[m])) for m in months]
    current = phases[-1][1]
    run = 0
    for _, phase in reversed(phases):
        if phase == current:
            run += 1
        else:
            break
    since = None
    for m, phase in reversed(phases):
        if phase != current:
            since = m
            break

    block.update(
        {
            "phase": current,
            "phase_since": since,
            "phase_months": run if current else 0,
            "as_of_period": months[-1],
            "confirmed": bool(current) and run >= cfg["phase_confirm_n"],
            "series": _downsample(
                [
                    {
                        "t": m,
                        "inventory_yoy": round(inv_yoy[m], 2),
                        "sales_yoy": round(sales_yoy[m], 2),
                    }
                    for m in months
                ],
                int(params["series_max_points"]),
            ),
        }
    )

    # 轮次估算：一个完整库存周期经过 4 个相位 → 切换次数 / 4
    switches = sum(1 for i in range(1, len(phases)) if phases[i][1] != phases[i - 1][1])
    n_cycles = switches // 4
    gate_ok = n_cycles >= cfg["gate_n_cycles"] and block["confirmed"]
    block["n_cycles"] = n_cycles
    span_months = (_month_index(months[-1]) or 0) - (_month_index(months[0]) or 0)
    block["mean_cycle_years"] = round(span_months / 12.0 / n_cycles, 2) if n_cycles else None
    block["projection"] = _projection_from_mean(
        block["mean_cycle_years"],
        months[-1],
        "phase_duration_quarter",
        "相位窗口（shadow_record_only：只记录、不计权，不含价格）",
    )
    block["gate"] = "ok" if gate_ok else "degraded"
    if n_cycles < cfg["gate_n_cycles"]:
        block["degraded"] = "insufficient_cycles"
    elif not block["confirmed"]:
        block["degraded"] = "phase_unconfirmed"
    block["confidence"] = "low" if block["gate"] == "degraded" else "medium"
    return block


# ── 契约（fail-open） ────────────────────────────────────────────


def load_contract(path, max_age_days: int) -> tuple[dict | None, str | None]:
    """→ (contract, degraded_reason)。缺失 / schema 不符 / 过期都返回 None + 原因。"""
    p = Path(path)
    if not p.exists():
        return None, "contract_missing"
    try:
        contract = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, "contract_unparsable"
    if contract.get("schema") != "theory_contract.v1":
        return None, "contract_schema_mismatch"
    reviewed_at = contract.get("reviewed_at")
    try:
        reviewed = datetime.fromisoformat(str(reviewed_at)).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None, "contract_reviewed_at_invalid"
    age_days = (datetime.now(timezone.utc) - reviewed).days
    if age_days > max_age_days:
        return None, f"contract_stale({age_days}d>{max_age_days}d)"
    return contract, None


def kondratieff_layer(contract: dict | None) -> dict:
    """康波：只读契约人工相位表，background_label + direction=null。"""
    block: dict = {
        "method": "literature_phase_table",
        "mode": "background_label",
        "phase": None,
        "phase_from": None,
        "phase_to": None,
        "turning_point": None,
        "disputed": True,
        "phase_table_version": None,
        "confidence": "background_only",
        "gate": "background_only",
        "series": [],
        "projection": None,
        "direction": None,
        "degraded": None,
    }
    kd = ((contract or {}).get("cycles") or {}).get("kondratieff") or {}
    table = kd.get("phase_table") or {}
    phases = table.get("phases") or []
    if not phases:
        block["degraded"] = "contract_missing"
        return block
    block["phase_table_version"] = kd.get("phase_table_version")
    block["disputed"] = bool(table.get("disputed", True))
    year = datetime.now(timezone.utc).year
    current = None
    for item in phases:
        try:
            if int(str(item.get("from"))[:4]) <= year < int(str(item.get("to"))[:4]):
                current = item
                break
        except (TypeError, ValueError):
            continue
    if current is None:
        block["degraded"] = "year_out_of_table"
        return block
    block.update(
        {
            "phase": current.get("phase"),
            "phase_from": current.get("from"),
            "phase_to": current.get("to"),
        }
    )
    return block


def halving_layer(
    contract: dict | None,
    contract_degraded: str | None = None,
    params: dict | None = None,
    dal_path=None,
) -> dict:
    """减半（kitchin 分支）：40 计算纯时间锚理论曲线，契约不可用时降级不输出曲线。"""
    halving = ((contract or {}).get("cycles") or {}).get("halving") or {}
    source = halving.get("canonical_source") or {}
    block: dict = {
        "parent_cycle": halving.get("parent_cycle", "kitchin"),
        "is_branch": bool(halving.get("is_branch", True)),
        "mode": "shadow_record_only",
        "counts_weight": False,
        "computed_by_40": False,
        "method": "halving_aligned_pchip",
        "canonical_source": {
            "domain": source.get("domain", "40-周期神经网络系统"),
            "module": source.get("module", "scripts/halving_theory.py::cycle4y_theory"),
            "artifact": source.get("artifact", "40-周期神经网络系统/theory_cycle.json#halving"),
            "note": source.get("note", "40 为唯一计算源；62 只定口径；前端/43 只读透传，不重算"),
        },
        "total_days": None,
        "anchor": {},
        "milestones": [],
        "param_ranges": [],
        "t_rel_current": None,
        "progress": None,
        "current_level": None,
        "current_stage_name": None,
        "series": {"t_rel": [], "level": []},
        "direction": None,
        "degraded": contract_degraded,
        "note": "仅背景/影子用途，不计权；不含价格目标与方向票（62 契约 cycles.halving）",
    }
    if contract is None:
        return block
    try:
        theory = cycle4y_theory()
    except Exception as exc:  # noqa: BLE001 — 单层失败不得拖垮整份产物
        block["degraded"] = f"halving_error:{type(exc).__name__}"
        return block
    for key in (
        "as_of",
        "total_days",
        "anchor",
        "milestones",
        "param_ranges",
        "t_rel_current",
        "progress",
        "current_level",
        "current_stage_name",
        "series",
    ):
        block[key] = theory[key]
    block["computed_by_40"] = True
    block["degraded"] = None

    # 实际曲线 / 偏差 / 有界校准（只读 19 DAL 日线；失败不影响理论曲线）
    try:
        hp = load_halving_params()
        market_cfg = hp.get("market") or {}
        closes = load_daily_closes(
            dal_path or DEFAULT_DAL,
            market_cfg.get("dal_sub_category", "BTC/USDT"),
            market_cfg.get("metric_name", "close_1d"),
        )
        block.update(market_alignment(block, closes, hp))
    except Exception as exc:  # noqa: BLE001 — 校准失败降级，不拖垮理论曲线
        block["actual"] = {"degraded": f"market_alignment_error:{type(exc).__name__}"}
        block["deviation"] = None
        block["calibration"] = None
    return block


# ── 一致性 ──────────────────────────────────────────────────────


def check_nesting(layers: dict, params: dict) -> dict:
    cfg = params["nesting"]
    implied: dict = {}
    violations: list = []
    for name, expected in cfg["expected_cycle_years"].items():
        mean = (layers.get(name) or {}).get("mean_cycle_years")
        if mean is None:
            continue
        implied[name] = mean
        deviation = abs(mean - expected) / expected
        if deviation > cfg["deviation_limit"]:
            violations.append(
                {
                    "layer": name,
                    "mean_cycle_years": mean,
                    "expected_cycle_years": expected,
                    "deviation_pct": round(deviation * 100, 1),
                }
            )
    return {
        "ratio": cfg["ratio"],
        "implied_cycle_years": implied,
        "violations": violations,
        "consistent": not violations,
        "note": "比例仅作一致性校验，不作相位推断",
    }


# ── 组装产物 ────────────────────────────────────────────────────


def build_artifact(
    params: dict,
    contract: dict | None,
    series_map: dict,
    contract_degraded: str | None = None,
    coverage_map: dict | None = None,
    dal_path=None,
) -> dict:
    now = datetime.now(timezone.utc)
    degraded: list[str] = []
    if contract_degraded:
        degraded.append(contract_degraded)

    if contract is None:
        kondratieff = kondratieff_layer(None)
        kuznets = {
            "mode": "phase_prior",
            "phase": None,
            "direction": None,
            "gate": "degraded",
            "degraded": contract_degraded,
            "series": [],
        }
        juglar = dict(kuznets)
        kitchin = {
            "mode": "shadow_record_only",
            "phase": None,
            "direction": None,
            "gate": "degraded",
            "degraded": contract_degraded,
            "series": [],
            "counts_weight": False,
        }
        layers = {
            "kondratieff": kondratieff,
            "kuznets": kuznets,
            "juglar": juglar,
            "kitchin": kitchin,
        }
    else:
        kuznets = bandpass_layer(
            "kuznets", series_map.get("kuznets") or {}, params["kuznets"], params
        )
        juglar = bandpass_layer("juglar", series_map.get("juglar") or {}, params["juglar"], params)
        kitchin = kitchin_layer(
            series_map.get("kitchin_inventory") or {},
            series_map.get("kitchin_ratio") or {},
            params["kitchin"],
            params,
        )
        layers = {
            "kondratieff": kondratieff_layer(contract),
            "kuznets": kuznets,
            "juglar": juglar,
            "kitchin": kitchin,
        }

    for block in layers.values():
        if block.get("degraded"):
            degraded.append(f"{block.get('series_name') or 'layer'}:{block['degraded']}")
        block.setdefault("direction", None)

    halving = halving_layer(contract, contract_degraded, params, dal_path)
    if halving.get("degraded"):
        degraded.append(f"halving:{halving['degraded']}")

    data_cutoffs = [c.get("last") for c in (coverage_map or {}).values() if c.get("last")]
    cutoff = max(data_cutoffs) if data_cutoffs else None

    artifact = {
        "schema": SCHEMA,
        "generated_at": now.isoformat(),
        "params_version": params.get("version"),
        "contract_version": (contract or {}).get("version"),
        "contract_reviewed_at": (contract or {}).get("reviewed_at"),
        "contract_ok": contract is not None,
        "data_cutoff": cutoff,
        "disclaimer": "周期理论为背景与先验，不构成方向判断；康波样本不足两轮，禁止统计推断；基钦/减半只做影子记录、不计权。",
        "direction_policy": "62 契约红线：本产物不含任何方向量，direction 恒为 null",
        "cycles": layers,
        "halving": halving,
        "nesting": check_nesting(layers, params),
        "divergence": {
            "vs_real_cycle": "not_computed",
            "vs_merrill": "not_computed",
            "detail": "背离等级需对照 cycle_state / P2 象限；P3 阶段只登记字段，不做方向推断",
        },
        "data_quality": {
            "coverage": coverage_map or {},
            "degraded": degraded,
            "contract_degraded": contract_degraded,
            "endpoint_low_conf_periods": params["endpoint_low_conf_periods"],
            "endpoint_low_conf": any(
                bool(b.get("endpoint_low_conf"))
                for b in layers.values()
                if "endpoint_low_conf" in b
            ),
        },
        "degraded": bool(degraded),
    }
    return artifact


def run(dal_path=None, out_path=None, params_path=None, contract_path=None) -> int:
    params = load_params(params_path)
    contract, contract_degraded = load_contract(
        contract_path or DEFAULT_CONTRACT, int(params["contract"]["max_age_days"])
    )
    dal = dal_path or DEFAULT_DAL

    series_map: dict = {}
    cov: dict = {}
    if contract is not None:
        kuznets_series = load_series(
            dal, params["kuznets"]["series"], params["data"]["metric_name"]
        )
        juglar_series = load_series(dal, params["juglar"]["series"], params["data"]["metric_name"])
        businv = load_series(
            dal, params["kitchin"]["inventory_series"], params["data"]["metric_name"]
        )
        isratio = load_series(dal, params["kitchin"]["ratio_series"], params["data"]["metric_name"])
        series_map = {
            "kuznets": kuznets_series,
            "juglar": juglar_series,
            "kitchin_inventory": businv,
            "kitchin_ratio": isratio,
        }
        cov = {
            params["kuznets"]["series"]: coverage(kuznets_series),
            params["juglar"]["series"]: coverage(juglar_series),
            params["kitchin"]["inventory_series"]: coverage(businv),
            params["kitchin"]["ratio_series"]: coverage(isratio),
        }
    artifact = build_artifact(
        params, contract, series_map, contract_degraded, cov, dal_path=dal_path
    )
    atomic_write_json(out_path or DEFAULT_OUT, artifact)
    print(
        f"[p1b_theory_cycle] contract_ok={artifact['contract_ok']} degraded={artifact['degraded']} "
        f"cutoff={artifact['data_cutoff']} out={out_path or DEFAULT_OUT}",
        flush=True,
    )
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="P1b 理论周期引擎（62 契约 → theory_cycle.json）")
    parser.add_argument("--dal", default=None, help="mm_metrics SQLite 路径（只读）")
    parser.add_argument("--out", default=None, help="产物路径")
    parser.add_argument("--params", default=None, help="参数文件")
    parser.add_argument("--contract", default=None, help="theory_contract.v1.json 路径")
    args = parser.parse_args(argv)
    try:
        return run(args.dal, args.out, args.params, args.contract)
    except Exception as exc:  # noqa: BLE001 — fail-open：任何异常都不得阻塞日更
        print(f"[p1b_theory_cycle] fail-open: {type(exc).__name__}: {exc}", flush=True)
        try:
            fallback = {
                "schema": SCHEMA,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "params_version": None,
                "contract_version": None,
                "contract_ok": False,
                "data_cutoff": None,
                "disclaimer": "引擎异常降级产物；不输出任何相位",
                "direction_policy": "direction 恒为 null",
                "cycles": {},
                "halving": {
                    "computed_by_40": False,
                    "counts_weight": False,
                    "direction": None,
                    "degraded": f"engine_error:{type(exc).__name__}",
                },
                "nesting": {},
                "divergence": {},
                "data_quality": {
                    "degraded": [f"engine_error:{type(exc).__name__}"],
                    "coverage": {},
                },
                "degraded": True,
            }
            atomic_write_json(args.out or DEFAULT_OUT, fallback)
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
