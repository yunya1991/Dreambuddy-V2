#!/usr/bin/env python3
"""WP-F0 特征目录冻结：生成机器可读 catalog + 内容哈希（防钓鱼锚点）。

只读：仅读取 feature_layer.registry / dimension_mapping 枚举各维输入因子；
写入 docs/dimension_feature_catalog.v0.1.json（冻结件，非运行时数据）。

防篡改：
  content_sha256 = SHA256( canonical_json( 去掉 freeze 块后的全部内容 ) )
  任何字段改动都会改变哈希；冻结后增删特征即视为作废本轮结论，须另起版本。

用法：python3 scripts/wp_f0_freeze_catalog.py
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # 23-四层闭环自进化交易架构/
sys.path.insert(0, str(ROOT))

from dreambuddy_evolution.core.dimension_mapping import EIGHT_DIMS  # noqa: E402
from dreambuddy_evolution.feature_layer import registry as R  # noqa: E402

OUT = ROOT / "docs" / "dimension_feature_catalog.v0.1.json"


def collect_dimension_inputs() -> list[dict]:
    """枚举每个维度的输入因子（去重 (sub_category, metric_name)），排序保证哈希稳定。"""
    dims: list[dict] = []
    for dim in EIGHT_DIMS:
        seen: dict[tuple[str, str], str] = {}
        for fd in R.list_definitions(dimension=dim):
            sub = fd.input_schema.get("panel_sub_category")
            metric = fd.input_schema.get("panel_metric_name")
            if not sub or not metric:
                continue
            fname = fd.input_schema.get("factor_name", fd.metric_name)
            seen.setdefault((sub, metric), fname)
        factors = [
            {"factor": fname, "sub_category": sub, "metric": metric}
            for (sub, metric), fname in sorted(
                seen.items(), key=lambda kv: (kv[1], kv[0][0], kv[0][1])
            )
        ]
        dims.append({"dimension": dim, "factors": factors})
    return dims


def build_content() -> dict:
    return {
        "meta": {
            "name": "dimension_feature_catalog",
            "version": "0.1",
            "status": "frozen",
            "frozen_date": "2026-12-08",
            "spec": "docs/RESEARCH-20261208-维度特征工程-v0.1.md",
            "upstream": [
                "SPEC-20261207-Phase3-八维增量失败归因后的新假设只读研究-v0.1.md",
                "docs/WEIGHT-LEDGER-v0.1.md",
            ],
            "purpose": "八维维度特征工程：逐维 数据统计→清洗处理→特征提取 的冻结规格（WP-F0）",
        },
        "frequency": {
            "base": "1d_eod",
            "deferred": ["4h", "8h"],
            "defer_condition": "Stage0 A2 覆盖率>=0.80 且历史>=180d 才启用",
        },
        "causal_params": {
            "rz_window": 60,
            "rz_min": 20,
            "asof_max_age_days": 60,
            "halflife_days": 14,
            "align": "eod_day_end",
        },
        "missing_policy": {
            "fill": "none",
            "output": ["NaN", "observed_mask", "missing_indicator"],
            "interpolation": "forbidden",
            "cross_class_donor": "forbidden",
            "c6": "unavailable",
        },
        "polarity": {
            "convention": "+1=因子上升推动维度/价格向上；-1=反向（如 funding 高=拥挤多头→看空）",
            "status": "provisional",
            "default": 1,
            "note": "数值极性在 v0.2 结合 H7 回填与符号复核后锁定；本次冻结只锁输入集合与变换",
        },
        "dimensions": collect_dimension_inputs(),
        "feature_families": {
            "lvl": "水平/位置",
            "vel": "速度（一阶变化/斜率）",
            "acc": "加速度（二阶变化）",
            "curv": "曲率",
            "agree": "维内方向一致性（净/毛）",
            "disp": "维内离散度",
            "ta": "维度级技术指标（作用于 D_k，非价格）",
            "trj": "合成轨迹",
        },
        "features": [
            {
                "name": "lvl_rz",
                "family": "lvl",
                "definition": "robust_z_causal(D_k)",
                "params": {"window": 60, "min_samples": 20},
                "causal": True,
                "missing": "NaN+mask",
                "owner": "F",
            },
            {
                "name": "lvl_pct",
                "family": "lvl",
                "definition": "percentile_causal(D_k)",
                "params": {},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
            },
            {
                "name": "vel_{d}d",
                "family": "vel",
                "definition": "D_k(t) - D_k(t-d)",
                "params": {"d": [1, 7, 14]},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
            },
            {
                "name": "vel_slope_w",
                "family": "vel",
                "definition": "窗口 W 内 OLS 斜率（仅用 <=t 点）",
                "params": {"w": [7, 14]},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
            },
            {
                "name": "acc_{d}d",
                "family": "acc",
                "definition": "vel(t) - vel(t-d)",
                "params": {"d": [1, 7]},
                "causal": True,
                "missing": "NaN",
                "owner": "R.instability",
                "computed_once": True,
            },
            {
                "name": "curv",
                "family": "curv",
                "definition": "|acc| / (1+vel^2)^{3/2}（离散近似）",
                "params": {},
                "causal": True,
                "missing": "NaN",
                "owner": "R.instability",
                "computed_once": True,
            },
            {
                "name": "agree",
                "family": "agree",
                "definition": "|Σ w·s·x| / Σ|w·s·x| ∈ [0,1]",
                "params": {},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
            },
            {
                "name": "disp",
                "family": "disp",
                "definition": "std_j(s·x)",
                "params": {},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
            },
            {
                "name": "ta_ema_slope_{n}",
                "family": "ta",
                "definition": "Δ EMA_causal(D_k, n)",
                "params": {"n": [12, 26]},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
                "note": "作用于维度轨迹 D_k，不是价格",
            },
            {
                "name": "ta_rsi_14",
                "family": "ta",
                "definition": "RSI(D_k, 14)（Wilder 因果）",
                "params": {"n": 14},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
                "note": "作用于维度轨迹 D_k",
            },
            {
                "name": "ta_macd",
                "family": "ta",
                "definition": "EMA12-EMA26(D_k), signal=EMA9",
                "params": {"fast": 12, "slow": 26, "signal": 9},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
                "note": "作用于维度轨迹 D_k",
            },
            {
                "name": "ta_bb_width_20",
                "family": "ta",
                "definition": "rolling_std(D_k,20)/|rolling_mean(D_k,20)|",
                "params": {"n": 20},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
                "note": "作用于维度轨迹 D_k；OBV 类累积本轮不纳入（维度无成交量）",
            },
            {
                "name": "trj_equal",
                "family": "trj",
                "definition": "D_k = Σ w·s·x, w=1/n（极性对齐等权）",
                "params": {"weight": "equal"},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
                "role": "display_baseline",
            },
            {
                "name": "trj_pca1",
                "family": "trj",
                "definition": "维内因子滚动窗口 PCA 第一主成分（无监督）",
                "params": {"window": 60},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
                "role": "candidate_unsupervised",
            },
            {
                "name": "trj_entropy",
                "family": "trj",
                "definition": "熵权/CRITIC 加权 D_k（无监督客观赋权）",
                "params": {"method": "entropy|critic"},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
                "role": "candidate_unsupervised",
            },
            {
                "name": "trj_bayes",
                "family": "trj",
                "definition": "贝叶斯收缩权重 D_k（有监督，as-of 训练）",
                "params": {"prior": "shrink_to_equal"},
                "causal": True,
                "missing": "NaN",
                "owner": "F",
                "role": "challenger_only",
            },
        ],
        "composite": {
            "display": "trj_equal",
            "display_reason": "符号稳定、可解释、透明，便于人工辅判；PCA 符号逐窗任意不适合展示",
            "default_order": ["trj_equal", "trj_pca1", "trj_entropy", "trj_bayes"],
            "challenger": "trj_bayes",
            "retain_rule": "贝叶斯仅当 OOS 优于无监督基线（等权/PCA/熵权）才保留，否则弃用",
            "weight_constraint": "极性 s 先验固定；只学非负幅度；Σ|w|=1",
            "owner": "F（唯一计权点；禁止进 R 二次乘权）",
        },
        "ta_set": ["ta_ema_slope_12", "ta_ema_slope_26", "ta_rsi_14", "ta_macd", "ta_bb_width_20"],
        "regime_defs": {
            "volatility": {
                "feature": "realized_vol_20d",
                "method": "expanding_tercile",
                "bins": ["low", "mid", "high"],
                "causal": True,
            },
            "trend_strength": {
                "feature": "abs_slope_20d",
                "method": "expanding_median",
                "bins": ["weak", "strong"],
                "causal": True,
            },
            "macro_event_window": {
                "method": "calendar ±1 trading day",
                "feature": "macro_event_flag",
                "causal": True,
            },
            "min_oos_obs": 30,
            "undetermined_label": "不可判定",
        },
        "red_lines": [
            "PIT 无泄漏：只用 available_at<=as_of；特征/清洗/权重全部前缀不变，assert_prefix_invariant 必须通过",
            "因果去噪：禁居中滤波、全样本标准化、任何 shift(-k)",
            "单点计权：权重只在 F；contradiction_strength 归 R；acc/curv 归 R.instability，不得双算",
            "不伪造：缺失→NaN/unavailable，不填 0、不插值进锚、不跨类 donor，C6 保持 unavailable",
            "防钓鱼：本目录冻结后增删特征即作废本轮结论，须另起版本并重算哈希",
            "只读边界：不训练、不改 decide()/生产评分、不替换 ckpt、不自动 promote、不写生产表",
            "TA 是描述不是 alpha：维度级 TA 价值由下游净 Sharpe 不恶化判定，不看单特征 IC",
            "资产范围：权重/目标学习只在龙头宇宙；维度特征按市场级计算，方向相反须资产条件化",
        ],
        "governance": {
            "read_only": True,
            "a1_gate": "reports/20261208_dim_feature_a1/audit.md",
            "a1_verdict_at_freeze": "FAIL (aggregated 2/5: C3,C8)",
            "proceed_rule": "A1 聚合>=5 维前不进 WP-F2/H1 基准",
            "change_control": "任何字段变更须另起版本并重算 content_sha256；冻结后增删特征即作废本轮结论",
        },
    }


def canonical_sha256(obj: dict) -> str:
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(blob).hexdigest()


def main() -> int:
    content = build_content()
    content_hash = canonical_sha256(content)
    content["freeze"] = {
        "version": "0.1",
        "frozen_at": datetime.now(tz=timezone.utc).isoformat(),
        "content_sha256": content_hash,
        "frozen_by": "scripts/wp_f0_freeze_catalog.py",
        "verify": "reload -> pop('freeze') -> canonical_sha256 == content_sha256",
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")

    # 自校验：重载 → 去 freeze → 重算哈希
    reloaded = json.loads(OUT.read_text(encoding="utf-8"))
    fz = reloaded.pop("freeze")
    recomputed = canonical_sha256(reloaded)
    ok = recomputed == fz["content_sha256"]

    n_dims = len(content["dimensions"])
    n_factors = sum(len(d["factors"]) for d in content["dimensions"])
    print(f"frozen: {OUT}")
    print(f"content_sha256: {content_hash}")
    print(f"dims={n_dims} input_factors={n_factors} features={len(content['features'])}")
    print(f"verify: {'OK' if ok else 'MISMATCH'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
