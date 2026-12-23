"""S4 校准件：platt / isotonic / temperature（SPEC §6 S4、C5）。

口径：
- 只允许在 **train 段** 拟合（``fit_on`` 固定 ``train_only``），传其他值直接拒绝；
- 校准参数以 JSON 可序列化 dict 返回，落 manifest ``calibration`` 字段；
- 纯 Python 确定性实现（固定迭代/固定网格），不引入 sklearn 等外部依赖；
- 任一类样本缺失 → 拒绝拟合，不用"看起来能跑"的结果冒充校准。
- 通用方法只实现 ``none / platt / isotonic / temperature``；``window_threshold`` /
  ``weak_band`` / ``platt_per_regime`` 是 11/40/23 的域内特定方法，64 只保留契约枚举，
  不代为实现（C1：训练口径件放通用域，业务语义留域内）。
"""

from __future__ import annotations

import math
from typing import Sequence

METHODS = ("none", "platt", "isotonic", "temperature")
FIT_ON = "train_only"
EPS = 1e-6


def _check_inputs(probabilities: Sequence[float], labels: Sequence[int]) -> None:
    if len(probabilities) != len(labels):
        raise ValueError("probabilities 与 labels 长度不一致")
    if not probabilities:
        raise ValueError("样本为空，无法拟合校准")
    for value in probabilities:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError("probabilities 含非数值")
        if not 0.0 <= float(value) <= 1.0:
            raise ValueError(f"概率越界: {value}")
    for value in labels:
        if value not in (0, 1):
            raise ValueError(f"标签必须是 0/1，当前 {value!r}")
    if len(set(labels)) < 2:
        raise ValueError("只有单一类别，校准不可定义（拒绝编造校准曲线）")


def log_loss(probabilities: Sequence[float], labels: Sequence[int]) -> float:
    if len(probabilities) != len(labels) or not probabilities:
        raise ValueError("log_loss 入参非法")
    total = 0.0
    for prob, label in zip(probabilities, labels, strict=True):
        clipped = min(max(float(prob), EPS), 1 - EPS)
        total += -(label * math.log(clipped) + (1 - label) * math.log(1 - clipped))
    return total / len(probabilities)


def _logit(prob: float) -> float:
    clipped = min(max(float(prob), EPS), 1 - EPS)
    return math.log(clipped / (1 - clipped))


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp_value = math.exp(value)
    return exp_value / (1.0 + exp_value)


def _validate_fit_on(fit_on: str) -> None:
    if fit_on != FIT_ON:
        raise ValueError(f"校准只允许在 {FIT_ON} 上拟合（C5 禁止全量拟合），当前 {fit_on!r}")


def fit_platt(
    probabilities: Sequence[float],
    labels: Sequence[int],
    *,
    iterations: int = 500,
    learning_rate: float = 0.1,
) -> dict:
    """q = sigmoid(a * logit(p) + b)，用固定步数梯度下降求解（确定性）。"""
    _check_inputs(probabilities, labels)
    if iterations < 1:
        raise ValueError("iterations 必须 ≥1")
    if learning_rate <= 0:
        raise ValueError("learning_rate 必须 >0")
    xs = [_logit(prob) for prob in probabilities]
    n = len(xs)
    slope, intercept = 1.0, 0.0
    for _ in range(iterations):
        grad_slope = 0.0
        grad_intercept = 0.0
        for x, label in zip(xs, labels, strict=True):
            predicted = _sigmoid(slope * x + intercept)
            error = predicted - label
            grad_slope += error * x
            grad_intercept += error
        slope -= learning_rate * grad_slope / n
        intercept -= learning_rate * grad_intercept / n
    return {
        "method": "platt",
        "fit_on": FIT_ON,
        "n_samples": n,
        "params": {"slope": round(slope, 10), "intercept": round(intercept, 10)},
    }


def apply_platt(calibration: dict, probabilities: Sequence[float]) -> list[float]:
    params = _params(calibration, "platt")
    slope = float(params["slope"])
    intercept = float(params["intercept"])
    return [_sigmoid(slope * _logit(prob) + intercept) for prob in probabilities]


def fit_isotonic(probabilities: Sequence[float], labels: Sequence[int]) -> dict:
    """PAVA 保序回归：输出单调不减的分段映射（分箱均值 + 线性插值）。"""
    _check_inputs(probabilities, labels)
    pairs = sorted(zip(probabilities, labels, strict=True), key=lambda item: float(item[0]))
    blocks: list[dict] = []
    for prob, label in pairs:
        blocks.append({"sum": float(label), "count": 1, "x": float(prob)})
        while len(blocks) >= 2 and (
            blocks[-2]["sum"] / blocks[-2]["count"] > blocks[-1]["sum"] / blocks[-1]["count"]
        ):
            merged = {
                "sum": blocks[-2]["sum"] + blocks[-1]["sum"],
                "count": blocks[-2]["count"] + blocks[-1]["count"],
                "x": blocks[-2]["x"],
            }
            blocks[-2:] = [merged]
    xs = [round(block["x"], 10) for block in blocks]
    ys = [round(block["sum"] / block["count"], 10) for block in blocks]
    return {
        "method": "isotonic",
        "fit_on": FIT_ON,
        "n_samples": len(probabilities),
        "params": {"x": xs, "y": ys},
    }


def apply_isotonic(calibration: dict, probabilities: Sequence[float]) -> list[float]:
    params = _params(calibration, "isotonic")
    xs = [float(value) for value in params["x"]]
    ys = [float(value) for value in params["y"]]
    if not xs or len(xs) != len(ys):
        raise ValueError("isotonic 参数缺 x/y 或长度不一致")
    for left, right in zip(xs, xs[1:], strict=False):
        if right < left:
            raise ValueError("isotonic x 必须单调不减")
    return [_interp(xs, ys, float(prob)) for prob in probabilities]


def _interp(xs: Sequence[float], ys: Sequence[float], value: float) -> float:
    if value <= xs[0]:
        return ys[0]
    if value >= xs[-1]:
        return ys[-1]
    for index in range(1, len(xs)):
        if value <= xs[index]:
            left, right = xs[index - 1], xs[index]
            if right == left:
                return ys[index]
            ratio = (value - left) / (right - left)
            return ys[index - 1] + ratio * (ys[index] - ys[index - 1])
    return ys[-1]


def fit_temperature(
    probabilities: Sequence[float],
    labels: Sequence[int],
    *,
    grid: Sequence[float] | None = None,
) -> dict:
    """q = sigmoid(logit(p) / T)，T 在固定网格上取 NLL 最小（确定性）。"""
    _check_inputs(probabilities, labels)
    candidates = list(grid) if grid is not None else [0.05 * step for step in range(1, 201)]
    if not candidates or any(temp <= 0 for temp in candidates):
        raise ValueError("温度网格必须全为正")
    best_temp = candidates[0]
    best_loss = math.inf
    for temp in sorted(candidates):
        calibrated = [_sigmoid(_logit(prob) / temp) for prob in probabilities]
        loss = log_loss(calibrated, labels)
        if loss < best_loss:
            best_loss = loss
            best_temp = temp
    return {
        "method": "temperature",
        "fit_on": FIT_ON,
        "n_samples": len(probabilities),
        "params": {"temperature": round(best_temp, 10), "log_loss": round(best_loss, 10)},
    }


def apply_temperature(calibration: dict, probabilities: Sequence[float]) -> list[float]:
    params = _params(calibration, "temperature")
    temp = float(params["temperature"])
    if temp <= 0:
        raise ValueError("temperature 必须 >0")
    return [_sigmoid(_logit(prob) / temp) for prob in probabilities]


def fit(
    method: str,
    probabilities: Sequence[float],
    labels: Sequence[int],
    *,
    fit_on: str = FIT_ON,
) -> dict:
    """统一入口：域侧只传方法名与 train 段样本，禁传全量。"""
    _validate_fit_on(fit_on)
    if method not in METHODS:
        raise ValueError(f"method 必须是 {METHODS}，当前 {method!r}")
    if method == "none":
        _check_inputs(probabilities, labels)
        return {"method": "none", "fit_on": FIT_ON, "n_samples": len(probabilities), "params": {}}
    if method == "platt":
        return fit_platt(probabilities, labels)
    if method == "isotonic":
        return fit_isotonic(probabilities, labels)
    return fit_temperature(probabilities, labels)


def apply(calibration: dict, probabilities: Sequence[float]) -> list[float]:
    if not isinstance(calibration, dict):
        raise ValueError("calibration 必须是对象")
    method = calibration.get("method")
    if method == "none":
        for value in probabilities:
            if not 0.0 <= float(value) <= 1.0:
                raise ValueError(f"概率越界: {value}")
        return [float(value) for value in probabilities]
    if method == "platt":
        return apply_platt(calibration, probabilities)
    if method == "isotonic":
        return apply_isotonic(calibration, probabilities)
    if method == "temperature":
        return apply_temperature(calibration, probabilities)
    raise ValueError(f"未知校准方法: {method!r}")


def _params(calibration: dict, method: str) -> dict:
    if not isinstance(calibration, dict):
        raise ValueError("calibration 必须是对象")
    if calibration.get("method") != method:
        raise ValueError(f"校准方法不匹配：期望 {method}，实际 {calibration.get('method')!r}")
    params = calibration.get("params")
    if not isinstance(params, dict) or not params:
        raise ValueError(f"{method} 校准缺 params")
    required = {
        "platt": ("slope", "intercept"),
        "isotonic": ("x", "y"),
        "temperature": ("temperature",),
    }[method]
    missing = [key for key in required if key not in params]
    if missing:
        raise ValueError(f"{method} 校准缺参数: {missing}")
    return params
