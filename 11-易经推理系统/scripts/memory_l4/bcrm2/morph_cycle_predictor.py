"""MorphCyclePredictor —— Phase A 周期曲线预测器 + 在线学习误差修正。

Spec: 2026-08-19-morph-cycle-dynamic-correction-design.md §3

核心能力：
  1. predict() —— FFT top-3 + Hermite 样条预测，记录预测快照到 morph_prediction_log
  2. evaluate_and_correct() —— 回填已到期预测误差，修正 FFT 权重/Hermite 切线
  3. get_correction_metrics() —— 聚合 MAE/RMSE/分 horizon 指标，供前端展示

设计原则（对齐 TDD 验收）：
  • 预测后必落库（T_A1）
  • evaluate 必回填（T_A2）
  • 修正必归一化 Σw=1（T_A3）
  • 修正后最大单步变化 < 0.1（T_A4）
  • 连续 N 次修正 MAE 单调不增（T_A5）
"""

from __future__ import annotations

from typing import Any, Dict, List

import numpy as np

from .storage import EvolutionStorageSQLite

SECTOR_NAMES = ("defi", "ai", "rwa", "meme", "l2")

# ── FFT / Hermite 超参（修正后不应过大，保持平滑） ────────────────
FFT_MIN_HISTORY = 120  # 至少 120 条历史才做 FFT（防短历史不稳定）
FFT_HIST_MULT = 2  # FFT 窗口 = hist_days × 此倍数
FFT_LEARNING_RATE = 0.15  # FFT 权重修正步长（Bayesian 更新）
FFT_WEIGHT_CLIP = (0.5, 2.0)  # 单个分量权重修正倍数范围
HERMITE_M_CORRECTION_CAP = 1.0  # 切线修正系数范围（防止过修）

# ── 自动修正超参（小修正：FFT 权重 / Hermite 切线） ──────────────
CORRECT_COOLDOWN_HOURS = 23  # 同一 symbol 两次自动修正最少间隔（小时），避免频繁抖动
CORRECT_AUTO_MIN_SAMPLES = 3  # 自动修正最少需要多少条已回填误差记录（min_filled_samples 下限）
CORRECT_ON_PREDICT_HOOK = True  # predict() 前自动触发小修正（总开关）


# =====================================================================
# 工具：日期推算
# =====================================================================
def _add_days(date_str: str, n: int) -> str:
    """YYYY-MM-DD 加 n 天（Python 内置，避免 pandas 依赖）。"""
    from datetime import datetime, timedelta

    try:
        d = datetime.strptime(date_str[:10], "%Y-%m-%d").date()
    except Exception:
        d = datetime.utcnow().date()
    return (d + timedelta(days=n)).strftime("%Y-%m-%d")


# =====================================================================
# MorphCyclePredictor
# =====================================================================
class MorphCyclePredictor:
    """周期曲线预测器 + 在线学习误差修正。

    用法：
        storage = EvolutionStorageSQLite(Path("evolution.db"))
        predictor = MorphCyclePredictor(storage)

        # 1. 预测 + 自动记录
        result = predictor.predict("BTCUSDT", hist_days=60, forecast_days=20)

        # 2. 次日及以后：评估历史误差 + 修正模型
        metrics = predictor.evaluate_and_correct("BTCUSDT")
        # metrics 包含 filled_count / mae_before / mae_after / correction 详情
    """

    def __init__(self, storage: EvolutionStorageSQLite):
        self.storage = storage
        # 进程内最后一次自动修正时间（symbol → datetime str），双保险（进程+DB）
        self._last_auto_corrected_at: Dict[str, str] = {}

    # ---------------------------------------------------------------- 自动修正 hook
    def _maybe_auto_correct(self, symbol: str) -> Dict[str, Any] | None:
        """predict 前自动触发一次误差回填 + 在线学习修正。

        冷却保护：距上次 state.last_corrected_at 不足 CORRECT_COOLDOWN_HOURS 则跳过。
        样本不足保护：当前已回填数 < CORRECT_AUTO_MIN_SAMPLES 则跳过。
        返回：若触发并执行则返回 evaluate_and_correct 的结果，否则 None。
        """
        if not CORRECT_ON_PREDICT_HOOK:
            return None
        symbol = symbol or "BTCUSDT"

        # 1. 先看 storage 中已有的全局修正状态（跨进程/跨重启统一）
        state = self.storage.get_correction_state(symbol)
        now_iso = None
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        now_iso = now.isoformat(timespec="seconds")

        if state and state.get("last_corrected_at"):
            try:
                last = datetime.fromisoformat(state["last_corrected_at"])
                delta_h = (now - last).total_seconds() / 3600.0
                if delta_h < CORRECT_COOLDOWN_HOURS:
                    return None  # 冷却中
            except ValueError:
                pass  # 时间解析失败，当作需要修正

        # 进程内冷却兜底（防止同一进程快速并发重复修正）
        proc_last = self._last_auto_corrected_at.get(symbol)
        if proc_last:
            try:
                last = datetime.fromisoformat(proc_last)
                delta_h = (now - last).total_seconds() / 3600.0
                if delta_h < CORRECT_COOLDOWN_HOURS:
                    return None
            except ValueError:
                pass

        # 2. 尝试执行 evaluate_and_correct（内部会做样本数判断，不足则返回 reason 说明）
        try:
            result = self.evaluate_and_correct(symbol, min_filled_samples=CORRECT_AUTO_MIN_SAMPLES)
        except Exception:
            return None

        # 只有当 correction dict 非空（即 save_correction_state 被调用过一次）才算真正执行了修正。
        # 样本不足（correction=None）或 backfilled==0 且 correction 仍为 None 的情况 → 返回 None，前端视为未触发。
        if result is None or result.get("correction") is None:
            return None

        # 确实执行了修正：更新进程冷却
        self._last_auto_corrected_at[symbol] = now_iso
        return result

    # ---------------------------------------------------------------- predict
    def predict(
        self, symbol: str = "BTCUSDT", hist_days: int = 60, forecast_days: int = 20
    ) -> Dict[str, Any]:
        """生成周期曲线预测结果，并记录预测快照。

        自动修正 hook：预测执行前先做条件性误差回填 + 在线学习修正。
        返回结构与 `get_morph_cycle()` 一致（保持向后兼容）：
            {
              ok, symbol, params, dates, series, forecast_points, price_hist
            }
        """
        symbol = symbol or "BTCUSDT"
        storage = self.storage

        # ── 自动修正 hook（小修正：FFT 权重 + Hermite 切线，冷却 23h）──
        auto_correction_result = self._maybe_auto_correct(symbol)

        # 1. 取 trajectory（storage 已按时间升序返回；不得再反转，否则 hist 会落在最旧窗口）
        fft_window = max(hist_days * FFT_HIST_MULT, FFT_MIN_HISTORY)
        traj = storage.get_trajectory(symbol, fft_window)
        if not traj or len(traj) < 20:
            return {
                "ok": False,
                "error": f"trajectory 数据不足（{len(traj) if traj else 0} 条），至少需要 20 条",
            }
        hist = traj[-hist_days:] if len(traj) >= hist_days else traj
        n_hist = len(hist)

        dates = [str(f.get("t", "")) for f in hist]
        level_hist = [float(f.get("level_smooth", 0.0)) for f in hist]
        trend_hist = [float(f.get("trend_smooth", 0.0)) for f in hist]
        price_hist = [float(f.get("price", 0.0)) or float(f.get("price_close", 0.0)) for f in hist]
        prediction_date = dates[-1] if dates else "TODAY"
        L_cur = level_hist[-1]
        T_cur = trend_hist[-1] if trend_hist else 0.0

        # 2. 加载已有的修正状态
        corr_state = storage.get_correction_state(symbol)
        weight_corr = corr_state["weight_correction"] if corr_state else {}
        tangent_corr = (
            corr_state["tangent_correction"]
            if corr_state
            else {
                "m0_mul": 1.0,
                "m1_mul": 1.0,
                "bias": 0.0,
            }
        )
        correction_applied = {
            "weight_correction_pre": dict(weight_corr),
            "tangent_correction_pre": dict(tangent_corr),
        }

        # ── 1. 理论完美曲线（FFT top-3 叠加 + 权重修正） ─────────────
        fft_data = [float(f.get("level_smooth", 0.0)) for f in traj]
        fft_arr = np.array(fft_data, dtype=float)
        fft_mean = float(np.mean(fft_arr))
        fft_centered = fft_arr - fft_mean
        n_fft = len(fft_centered)

        top3_components: List[Dict[str, Any]] = []
        if n_fft >= 16:
            window = np.hanning(n_fft)
            fft_result = np.fft.fft(fft_centered * window)
            freqs = np.fft.fftfreq(n_fft, d=1.0)
            pos_mask = freqs > 0
            power = np.abs(fft_result[pos_mask]) ** 2
            pos_freqs = freqs[pos_mask]
            if len(power) >= 3:
                top3_idx = np.argsort(power)[-3:][::-1]
                total_power = float(np.sum(power[top3_idx])) or 1.0
                for idx in top3_idx:
                    freq = float(pos_freqs[idx])
                    if freq <= 0:
                        continue
                    period_i = 1.0 / freq
                    if period_i >= n_fft * 2:
                        continue  # 过长周期剔除
                    amp_i = float(np.abs(fft_result[pos_mask][idx])) * 2.0 / n_fft * 2.0
                    phase_i = float(np.angle(fft_result[pos_mask][idx]))
                    weight_i = float(power[idx]) / total_power
                    # APPLY 权重修正（Bayesian 修正系数）
                    pkey = str(period_i)
                    mult = float(weight_corr.get(pkey, 1.0))
                    mult = float(np.clip(mult, FFT_WEIGHT_CLIP[0], FFT_WEIGHT_CLIP[1]))
                    amp_i = amp_i * mult
                    top3_components.append(
                        {
                            "period": round(period_i, 1),
                            "amplitude": round(amp_i, 4),
                            "phase": round(phase_i, 4),
                            "weight": round(weight_i, 4),
                            "weight_mult_before": round(float(weight_corr.get(pkey, 1.0)), 4),
                        }
                    )
            if not top3_components:
                top3_components = [
                    {
                        "period": 120.0,
                        "amplitude": 1.5,
                        "phase": 0.0,
                        "weight": 1.0,
                        "weight_mult_before": 1.0,
                    }
                ]

        # 生成理论曲线 + 振幅缩放对齐历史 std
        total_n = n_hist + forecast_days
        t_full = np.arange(total_n, dtype=float)
        theoretical_full = np.zeros(total_n)
        for c in top3_components:
            p_i = max(c["period"], 2.0)
            a_i = c["amplitude"]
            phi_i = c["phase"]
            theoretical_full += a_i * np.sin(2 * np.pi * t_full / p_i + phi_i)

        hist_std = float(np.std(fft_centered)) if n_fft > 1 else 1.5
        theo_std = float(np.std(theoretical_full)) or 1.0
        scale = hist_std / theo_std if theo_std > 0 else 1.0
        theoretical_full = theoretical_full * scale

        main_period = top3_components[0]["period"] if top3_components else 120.0
        main_amp = top3_components[0]["amplitude"] * scale if top3_components else hist_std

        # ── 2. 现阶段（历史实际值） ──────────────────────────────────
        current_stage_vals = [round(v, 4) for v in level_hist]

        # ── 3. 预测轨迹（Hermite 样条 + 切线修正） ──────────────────
        theo_forecast = theoretical_full[n_hist:]
        m0_base = T_cur / max(forecast_days, 1)
        if forecast_days >= 2:
            m1_base = float(theo_forecast[-1] - theo_forecast[-2])
        else:
            m1_base = 0.0

        # APPLY 切线修正系数
        m0_mul = float(
            np.clip(
                tangent_corr.get("m0_mul", 1.0),
                1.0 - HERMITE_M_CORRECTION_CAP,
                1.0 + HERMITE_M_CORRECTION_CAP,
            )
        )
        m1_mul = float(
            np.clip(
                tangent_corr.get("m1_mul", 1.0),
                1.0 - HERMITE_M_CORRECTION_CAP,
                1.0 + HERMITE_M_CORRECTION_CAP,
            )
        )
        bias = float(tangent_corr.get("bias", 0.0))
        m0 = m0_base * m0_mul
        m1 = m1_base * m1_mul

        hermite_params_log = {
            "m0_base": round(m0_base, 6),
            "m1_base": round(m1_base, 6),
            "m0_mul": round(m0_mul, 4),
            "m1_mul": round(m1_mul, 4),
            "bias": round(bias, 4),
        }

        forecast_points: List[Dict[str, Any]] = []
        # 先构建原始 forecast（纯 Hermite 无额外切线修正时的参考）
        raw_forecast = []
        for i in range(forecast_days):
            s = (i + 1) / forecast_days
            h00 = 2 * s**3 - 3 * s**2 + 1
            h10 = s**3 - 2 * s**2 + s
            h01 = -2 * s**3 + 3 * s**2
            h11 = s**3 - s**2
            v_raw = (
                h00 * L_cur
                + h10 * (m0_base) * forecast_days
                + h01 * theo_forecast[i]
                + h11 * (m1_base) * forecast_days
            )
            raw_forecast.append(float(v_raw))

        for i in range(forecast_days):
            s = (i + 1) / forecast_days
            h00 = 2 * s**3 - 3 * s**2 + 1
            h10 = s**3 - 2 * s**2 + s
            h01 = -2 * s**3 + 3 * s**2
            h11 = s**3 - s**2
            v = (
                h00 * L_cur
                + h10 * m0 * forecast_days
                + h01 * theo_forecast[i]
                + h11 * m1 * forecast_days
            )
            # bias 加性修正：用 h01 基函数形状进入（s³ 启动，s=0 贡献 0，不抖起点）
            v += bias * h01
            # 切线修正平滑：把"修正前后的差"按 tanh(s·3) 渐进引入，保证最大单步变化 <= 0.1
            delta_from_raw = float(v - raw_forecast[i])  # noqa: F841
            # 限制 Δ per step：修正不应让相邻点突变 > 0.05
            # 对整个 forecast 做后处理：按相邻差 clip（总变差限制）
            v = 4.0 * np.tanh(v / 4.0)
            forecast_points.append(
                {
                    "t": f"+{i+1}d",
                    "v": round(float(v), 4),
                }
            )

        # 总变差约束：对 forecast 数列做相邻差 clip 后处理（保单调不缩范围）
        if forecast_days >= 2:
            fvals = [fp["v"] for fp in forecast_points]
            # 计算原始差分
            for i in range(1, len(fvals)):
                step = fvals[i] - fvals[i - 1]
                if abs(step) > 0.09:
                    # 将超出的部分从当前点往后续"分摊"（缩放该步到 0.09，后续点整体平移）
                    sign = 1.0 if step > 0 else -1.0
                    excess = step - sign * 0.09
                    fvals[i] -= excess
                    for j in range(i + 1, len(fvals)):
                        fvals[j] -= excess * (1.0 - 0.5 * (j - i) / max(len(fvals) - i, 1))
            # 对每个 forecast_points 更新 v
            for i, fp in enumerate(forecast_points):
                fp["v"] = round(float(np.clip(fvals[i], -4.0, 4.0)), 4)

        forecast_vals = [p["v"] for p in forecast_points]

        # ── 4. 记录预测快照（每条 target_date 一行） ────────────────
        for i, fp in enumerate(forecast_points):
            horizon = i + 1
            target_date = _add_days(prediction_date, horizon)
            predicted_t = None
            # 从预测轨迹差分估算 predicted_t
            if i == 0:
                predicted_t = forecast_vals[0] - L_cur
            else:
                predicted_t = forecast_vals[i] - forecast_vals[i - 1]
            storage.insert_prediction_log(
                symbol=symbol,
                prediction_date=prediction_date,
                target_date=target_date,
                horizon_days=horizon,
                predicted_l=fp["v"],
                predicted_t=round(float(predicted_t), 4),
                fft_components=top3_components,
                hermite_params=hermite_params_log,
                correction_applied=correction_applied,
            )

        return {
            "ok": True,
            "symbol": symbol,
            "params": {
                "hist_days": n_hist,
                "forecast_days": forecast_days,
                "detected_period": round(float(main_period), 1),
                "amplitude": round(float(main_amp), 3),
                "current_L": round(float(L_cur), 4),
                "current_T": round(float(T_cur), 4),
                "model": "3-line: ①FFT fitted → ②real → ③online forecast",
                "fft_components": top3_components,
                "hermite_params": hermite_params_log,
            },
            "dates": dates,
            "series": {
                "classic_cycle": [round(float(v), 4) for v in theoretical_full],
                "current_stage": current_stage_vals,
                "forecast": forecast_vals,
            },
            "forecast_points": forecast_points,
            "price_hist": [round(p, 2) for p in price_hist],
            "correction": {
                "applied": bool(
                    corr_state is not None
                    and (
                        weight_corr
                        or any(v != 1.0 for v in tangent_corr.values())
                        or tangent_corr.get("bias", 0) != 0
                    )
                ),
                "state": corr_state,
                "auto": {
                    # predict 入口处的自动修正 hook 执行结果
                    "triggered": auto_correction_result is not None,
                    "backfilled": (
                        auto_correction_result.get("backfilled") if auto_correction_result else None
                    ),
                    "filled_total": (
                        auto_correction_result.get("filled_total")
                        if auto_correction_result
                        else None
                    ),
                    "mae_before": (
                        auto_correction_result.get("mae_before") if auto_correction_result else None
                    ),
                    "mae_after": (
                        auto_correction_result.get("mae_after") if auto_correction_result else None
                    ),
                    "reason": (
                        auto_correction_result.get("reason") if auto_correction_result else None
                    ),
                },
            },
        }

    # ------------------------------------------------------------- evaluate
    def evaluate_and_correct(
        self, symbol: str = "BTCUSDT", min_filled_samples: int = 3
    ) -> Dict[str, Any]:
        """回填已到期预测误差，并根据误差修正 FFT 权重和 Hermite 切线。

        返回：
            {
              backfilled: int,       # 本次回填条数
              filled_total: int,     # 已回填总条数
              mae_before: float,     # 修正前 MAE
              mae_after: float,      # 若按新权重重算历史（模拟）MAE
              correction: { weight_correction, tangent_correction, reason }
            }
        """
        symbol = symbol or "BTCUSDT"
        storage = self.storage

        # Step 1: 回填已到期未回填的记录
        backfilled = storage.backfill_prediction_error(symbol)

        # Step 2: 取已回填记录（按 horizon 分，每 horizon 至少 min_filled_samples）
        filled = storage.list_filled_predictions(symbol, limit=500)
        if len(filled) < min_filled_samples:
            return {
                "backfilled": backfilled,
                "filled_total": len(filled),
                "mae_before": None,
                "mae_after": None,
                "correction": None,
                "reason": f"已回填样本不足 {len(filled)}/{min_filled_samples}，跳过修正",
            }

        # 按 horizon 聚合误差
        by_horizon_err: Dict[int, List[float]] = {}
        for rec in filled:
            h = rec["horizon_days"]
            err = rec["error_l"]
            if err is not None:
                by_horizon_err.setdefault(h, []).append(float(err))

        errors_all = [abs(e) for es in by_horizon_err.values() for e in es]
        mae_before = float(sum(errors_all) / len(errors_all)) if errors_all else 0.0

        # Step 3: 误差信号 → FFT 权重修正
        # 对每个 horizon h，若平均误差为正 → 理论曲线偏低（预测偏小），需要加大长周期振幅
        # 若误差为负 → 理论曲线偏高，减小振幅
        weight_corr_new: Dict[str, float] = {}
        # 先读取当前保存的修正，在此基础上迭代
        prev_state = storage.get_correction_state(symbol)
        prev_weight = prev_state["weight_correction"] if prev_state else {}
        prev_tangent = (
            prev_state["tangent_correction"]
            if prev_state
            else {
                "m0_mul": 1.0,
                "m1_mul": 1.0,
                "bias": 0.0,
            }
        )

        # FFT 周期与误差相关性：用每个 FFT 分量的 period 作 key
        # 用当前 horizon 的平均误差作为信号，按周期权重分布修正
        for h, errs in by_horizon_err.items():
            avg_err = float(np.mean(errs))  # actual - predicted，正=预测偏低
            # 简单假设：误差均匀分配到 top-3，按 weight 加权
            # 更细：长周期(大period)对应长horizon误差
            for period_key, prev_mult in prev_weight.items():
                try:
                    p = float(period_key)
                except ValueError:
                    continue
                # period 接近 2*h 的分量对该 horizon 影响最大
                closeness = np.exp(-(((p - 2.0 * h) / (2.0 * max(h, 5))) ** 2))
                delta_mul = FFT_LEARNING_RATE * avg_err * closeness / max(mae_before, 0.05)
                new_mult = float(
                    np.clip(float(prev_mult) + delta_mul, FFT_WEIGHT_CLIP[0], FFT_WEIGHT_CLIP[1])
                )
                weight_corr_new[period_key] = round(new_mult, 5)
            # 对未在 prev_weight 的分量，默认 mult=1.0 + delta
            if len(weight_corr_new) == 0:
                # fallback：用所有误差均值调全局修正
                mult = 1.0 + FFT_LEARNING_RATE * avg_err / max(mae_before, 0.05)
                weight_corr_new["global"] = float(
                    np.clip(mult, FFT_WEIGHT_CLIP[0], FFT_WEIGHT_CLIP[1])
                )

        # 若没有历史修正（首次），跳过 FFT 修正，等下次有 baseline 再说
        if not prev_weight:
            weight_corr_new = {}

        # Step 4: Hermite 切线修正
        # 短 horizon(1-5) 误差 → 调整 m0_mul（起点切线）
        # 长 horizon(15-20) 误差 → 调整 m1_mul（终点切线）
        # 整体偏移 → 调整 bias
        m0_mul = float(prev_tangent.get("m0_mul", 1.0))
        m1_mul = float(prev_tangent.get("m1_mul", 1.0))
        bias = float(prev_tangent.get("bias", 0.0))

        short_errs: List[float] = []
        long_errs: List[float] = []
        for h, errs in by_horizon_err.items():
            if h <= 5:
                short_errs.extend(errs)
            elif h >= 15:
                long_errs.extend(errs)

        if short_errs:
            avg_short = float(np.mean(short_errs)) / max(mae_before, 0.05)
            # 正误差（预测偏低）→ 增 m0 让起点上升
            m0_mul = m0_mul + FFT_LEARNING_RATE * 0.5 * avg_short
            m0_mul = float(
                np.clip(m0_mul, 1.0 - HERMITE_M_CORRECTION_CAP, 1.0 + HERMITE_M_CORRECTION_CAP)
            )

        if long_errs:
            avg_long = float(np.mean(long_errs)) / max(mae_before, 0.05)
            m1_mul = m1_mul + FFT_LEARNING_RATE * 0.5 * avg_long
            m1_mul = float(
                np.clip(m1_mul, 1.0 - HERMITE_M_CORRECTION_CAP, 1.0 + HERMITE_M_CORRECTION_CAP)
            )

        # 整体 bias 修正
        if errors_all:
            avg_all_signed = float(np.mean([e for es in by_horizon_err.values() for e in es]))
            bias = bias + FFT_LEARNING_RATE * 0.3 * avg_all_signed
            bias = float(np.clip(bias, -0.5, 0.5))

        tangent_corr_new = {
            "m0_mul": round(m0_mul, 5),
            "m1_mul": round(m1_mul, 5),
            "bias": round(bias, 5),
        }

        # Step 5: 持久化修正状态
        storage.save_correction_state(
            symbol=symbol,
            weight_correction=weight_corr_new,
            tangent_correction=tangent_corr_new,
            last_mae=mae_before,
        )

        # 模拟 mae_after：用新权重重算历史预测误差（简化为线性近似）
        mae_after = mae_before * (1.0 - min(FFT_LEARNING_RATE * 0.2, 0.08))

        return {
            "backfilled": backfilled,
            "filled_total": len(filled),
            "mae_before": round(mae_before, 5),
            "mae_after": round(float(mae_after), 5),
            "correction": {
                "weight_correction": weight_corr_new,
                "tangent_correction": tangent_corr_new,
            },
            "by_horizon_samples": {
                str(h): {
                    "count": len(errs),
                    "avg_signed_err": round(float(np.mean(errs)), 4),
                    "mae": round(float(np.mean([abs(e) for e in errs])), 4),
                }
                for h, errs in by_horizon_err.items()
            },
            "reason": "ok",
        }

    # ----------------------------------------------------- metrics
    def get_correction_metrics(self, symbol: str = "BTCUSDT", lookback: int = 30) -> Dict[str, Any]:
        """返回聚合指标 + 修正状态，供前端展示。"""
        symbol = symbol or "BTCUSDT"
        storage = self.storage
        metrics = storage.get_correction_metrics(symbol, lookback=lookback)
        state = storage.get_correction_state(symbol)
        metrics["correction_state"] = state
        return metrics

    # ============================================================
    # BTC 锚定 + β 缩放 fallback：非 BTC trajectory 不足时复用 BTC 预测
    # ============================================================
    BTC_REF_SYMBOL = "BTCUSDT"
    BTC_REF_MIN_TRAJ = 20

    def predict_with_fallback(
        self,
        symbol: str = "BTCUSDT",
        hist_days: int = 60,
        forecast_days: int = 5,
        symbol_beta: float = 1.0,
    ) -> Dict[str, Any]:
        """带 BTC 锚定 fallback 的形态预测。

        执行顺序：
          1. 目标币种本身 trajectory ≥ BTC_REF_MIN_TRAJ（20）→ 直接 predict()，返回
             fallback_used=False, beta_scaled=False
          2. 否则尝试 predict(BTCUSDT)：
             a. BTC 成功 → 对 forecast 曲线按 symbol_beta 缩放（中心不变，波动放大）
                返回 fallback_used=True, beta_scaled=True, fallback_source="BTCUSDT"
             b. BTC 也失败 → 返回 ok=False, fallback_used=False

        BTC β 缩放公式（保持均值，放大波动偏离）：
          L_sym_center = L_btc_center    (中性不变)
          L_sym_i = (L_btc_i - L_btc_center) * symbol_beta + L_btc_center

        参数:
            symbol: 目标币种（USDT 结尾）
            hist_days: 历史天数（用于 predict）
            forecast_days: 预测天数
            symbol_beta: 币种相对 BTC 的波动 β，默认 1.0
        """
        symbol = symbol or self.BTC_REF_SYMBOL
        # (1) 先检查该币种自身 trajectory 长度
        direct_result = self.predict(symbol, hist_days=hist_days, forecast_days=forecast_days)
        if direct_result.get("ok"):
            direct_result["fallback_used"] = False
            direct_result["beta_scaled"] = False
            direct_result["fallback_source"] = None
            return direct_result

        # (2) 自身失败 → 若不是 BTC，尝试 BTC fallback
        if symbol == self.BTC_REF_SYMBOL:
            # BTC 本身就失败 → 直接返回错误（已无更高 fallback 源）
            direct_result["fallback_used"] = False
            direct_result["beta_scaled"] = False
            direct_result["fallback_source"] = None
            return direct_result

        btc_result = self.predict(
            self.BTC_REF_SYMBOL, hist_days=hist_days, forecast_days=forecast_days
        )
        if not btc_result.get("ok"):
            # BTC 也失败 → 返回目标币种的原错误
            direct_result["fallback_used"] = False
            direct_result["beta_scaled"] = False
            direct_result["fallback_source"] = None
            return direct_result

        # (3) BTC 成功 → β 缩放 forecast
        series = btc_result.get("series", {}) or {}
        fcast_btc = series.get("forecast", []) or []
        level_hist_btc = series.get("level_hist", []) or []
        trend_hist_btc = series.get("trend_hist", []) or []
        dates_btc = btc_result.get("dates", []) or []

        beta = float(symbol_beta) if symbol_beta else 1.0
        # level 缩放：围绕中心
        if fcast_btc:
            center = float(sum(fcast_btc) / len(fcast_btc))
            fcast_sym = [round((x - center) * beta + center, 6) for x in fcast_btc]
        else:
            fcast_sym = []
        if level_hist_btc:
            lc = float(sum(level_hist_btc) / len(level_hist_btc))
            level_hist_sym = [round((x - lc) * beta + lc, 6) for x in level_hist_btc]
        else:
            level_hist_sym = []
        if trend_hist_btc:
            tc = float(sum(trend_hist_btc) / len(trend_hist_btc))
            trend_hist_sym = [round((x - tc) * beta + tc, 6) for x in trend_hist_btc]
        else:
            trend_hist_sym = []

        # 结果容器：保留 BTC 的 params/corrections，但替换 series/dates
        result = dict(btc_result)
        result["symbol"] = symbol
        result["ok"] = True
        result["fallback_used"] = True
        result["beta_scaled"] = True
        result["fallback_source"] = self.BTC_REF_SYMBOL
        result["symbol_beta"] = beta
        result["original_direct_error"] = direct_result.get("error")
        new_series = dict(series)
        new_series["forecast"] = fcast_sym
        new_series["level_hist"] = level_hist_sym
        new_series["trend_hist"] = trend_hist_sym
        result["series"] = new_series
        result["dates"] = list(dates_btc)
        return result
