"""challenger_direction — C1 方向头：跨组池化 Elastic-net 多分类 Logistic。

* 单一模型跨 21 组共享信息（event_type/bucket 经 one-hot + 交互入特征）；
* 超参 C / l1_ratio 用训练侧 TimeSeriesSplit 网格搜索选择，选参折不进入评估；
* 输出 {up, down, neutral} 概率（softmax 归一化），缺失类别补 0 后重归一化。
"""

from __future__ import annotations

from typing import Any

import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GridSearchCV, TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from event_driven.forecast_calibration import LABELS

__all__ = ["PooledElasticNetDirection"]

_PARAM_GRID = {
    "clf__C": [0.1, 1.0, 10.0],
    "clf__l1_ratio": [0.1, 0.5, 0.9],
}


class PooledElasticNetDirection:
    def __init__(self, random_state: int = 42) -> None:
        self.random_state = random_state
        self.model_: Pipeline | None = None
        self.best_params_: dict[str, Any] | None = None
        self.selector_: GridSearchCV | None = None
        self.classes_: list[str] | None = None

    def _make_pipeline(self) -> Pipeline:
        return Pipeline(
            [
                ("scaler", StandardScaler()),
                (
                    "clf",
                    LogisticRegression(
                        penalty="elasticnet",
                        solver="saga",
                        max_iter=5000,
                        random_state=self.random_state,
                    ),
                ),
            ]
        )

    def select_and_fit(self, X: pd.DataFrame, y: pd.Series) -> "PooledElasticNetDirection":
        n = len(X)
        if n < 6:
            # 样本极少：不做 CV，直接用默认参拟合全部训练数据（评估=目标事件仍不在 X 内）
            pipe = self._make_pipeline()
            pipe.fit(X, y)
            self.model_ = pipe
            self.classes_ = list(pipe.named_steps["clf"].classes_)
            self.best_params_ = {"clf__C": 1.0, "clf__l1_ratio": 0.5}
            return self
        n_splits = min(3, n - 1)
        search = GridSearchCV(
            self._make_pipeline(),
            _PARAM_GRID,
            cv=TimeSeriesSplit(n_splits=n_splits),
            scoring="accuracy",
            n_jobs=-1,
            refit=True,
        )
        search.fit(X, y)
        self.selector_ = search
        self.model_ = search.best_estimator_
        self.best_params_ = dict(search.best_params_)
        self.classes_ = list(self.model_.named_steps["clf"].classes_)
        return self

    def predict_proba_dict(self, X: pd.DataFrame) -> dict[str, float]:
        assert self.model_ is not None and self.classes_ is not None, "select_and_fit 未调用"
        proba = self.model_.predict_proba(X)
        classes = list(self.classes_)
        out: dict[str, float] = {}
        for label in LABELS:
            out[label] = float(proba[0, classes.index(label)]) if label in classes else 0.0
        total = sum(out.values())
        if total > 0:
            out = {label: value / total for label, value in out.items()}
        return out
