#!/usr/bin/env python3
"""visual_eight_dim_health.py — 八维数据健康矩阵快速入口（Task 6 / AC-6）。

供 ``/api/visual/eight-dim/health`` Next.js API Route 调用：输出 35 因子的元数据-only
健康矩阵（status / coverage / age / pit / degenerate / vvs / first / last 等），**不**
做全量投影（无 force / 价格关系 / 序列分页），冷启动目标 <2s。

性能：
  - 全程 torch-free（health_matrix 强制 registry 走 AST，取数走 source_policy）；
  - 面板库带 idx_mm_sub_metric_ts 索引时，35 因子取数 ~0.13s；无索引回退全表扫描 ~1.2s；
  - 磁盘缓存（DB mtime+size / as_of / 注册表定义版本 / feature_layer 源码指纹）命中时
    仅 import + 读 JSON，~1s 内返回。

约定：只读，FAIL-OPEN：任何异常输出 ``{ok: false}``，由前端降级空态。
"""

import argparse
import hashlib
import json
import os
import sys
import time
import traceback

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.normpath(os.path.join(_SCRIPT_DIR, "..", ".."))
# 23 域：八维特征层（torch-free 可独立导入）
_DOMAIN23_DIR = os.path.join(_REPO_ROOT, "23-四层闭环自进化交易架构")
if _DOMAIN23_DIR not in sys.path:
    sys.path.insert(0, _DOMAIN23_DIR)  # noqa: guard-sys-path

_CACHE_DIR = os.path.join(_DOMAIN23_DIR, "data", "materialized")
_DEFAULT_PANEL_DB = os.path.join(_DOMAIN23_DIR, "data", "factor_panel_v1.db")


def _feature_layer_source_fingerprint() -> str:
    """feature_layer 源码指纹（mtime_ns+size），源码改动即失效缓存。"""
    try:
        import dreambuddy_evolution.feature_layer as fl

        pkg_dir = os.path.dirname(os.path.abspath(fl.__file__))
    except Exception:
        return "no_fl"
    h = hashlib.sha256()
    try:
        for name in sorted(os.listdir(pkg_dir)):
            if not name.endswith(".py"):
                continue
            fp = os.path.join(pkg_dir, name)
            st = os.stat(fp)
            h.update(f"{name}:{st.st_mtime_ns}:{st.st_size}\n".encode())
    except OSError:
        return "err"
    return h.hexdigest()[:12]


def _cache_key(db_path: str, as_of: int) -> str:
    st = os.stat(db_path)
    try:
        from dreambuddy_evolution.feature_layer import registry as R

        defs_hash = hashlib.sha256("|".join(sorted(R.all_definition_ids())).encode()).hexdigest()[
            :8
        ]
    except Exception:
        defs_hash = "unknown"
    src_hash = _feature_layer_source_fingerprint()
    raw = f"{st.st_mtime_ns}:{st.st_size}:{as_of}:{defs_hash}:{src_hash}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _cache_read(key: str):
    p = os.path.join(_CACHE_DIR, f"eight_dim_health_{key}.json")
    if not os.path.isfile(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _cache_write(key: str, payload) -> None:
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        p = os.path.join(_CACHE_DIR, f"eight_dim_health_{key}.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
    except Exception:
        pass


def _build(db_path: str, as_of_arg):
    # 延迟导入：保持模块级 import 最小（torch-free）
    from dreambuddy_evolution.feature_layer import macro_current as MC
    from dreambuddy_evolution.feature_layer.health_matrix import build_eight_dim_health_matrix

    as_of = int(as_of_arg) if as_of_arg is not None else None
    payload = build_eight_dim_health_matrix(db_path, as_of=as_of)
    # 当下方向是独立的展示语义，不改变 status / 覆盖 / 缺口等历史健康判定。
    effective_as_of = payload.get("as_of") or as_of
    for factor in payload.get("factors", []):
        if factor.get("dimension") != "C4":
            continue
        try:
            factor["current_assessment"] = MC.load_current_assessment(
                db_path,
                factor["factor"],
                as_of=effective_as_of,
                display_mode=True,
            )
        except Exception:  # noqa: BLE001  单因子 fail-open
            factor["current_assessment"] = None
    return payload


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--panel-db", default=_DEFAULT_PANEL_DB)
    parser.add_argument("--as-of", type=int, default=None)
    parser.add_argument("--no-cache", action="store_true", help="跳过磁盘缓存读写")
    args = parser.parse_args(argv)

    db_path = args.panel_db
    try:
        if not os.path.isfile(db_path):
            print(
                json.dumps(
                    {"ok": False, "error": f"panel db not found: {db_path}"}, ensure_ascii=False
                )
            )
            return 0
        # as_of 先解析（用于缓存键）；None 时由 build 内部取面板最新时间戳
        if args.as_of is not None:
            as_of = int(args.as_of)
        else:
            from dreambuddy_evolution.feature_layer.health_matrix import _panel_latest_timestamp

            as_of = _panel_latest_timestamp(db_path)

        key = _cache_key(db_path, as_of)
        cached = None if args.no_cache else _cache_read(key)
        if cached is not None:
            cached["cached"] = True
            cached["ok"] = True
            print(json.dumps(cached, ensure_ascii=False))
            return 0

        t0 = time.perf_counter()
        payload = _build(db_path, args.as_of)
        payload["cached"] = False
        payload["build_seconds"] = round(time.perf_counter() - t0, 3)
        payload["ok"] = True
        if not args.no_cache:
            _cache_write(key, payload)
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    except Exception as e:  # noqa: BLE001  FAIL-OPEN
        print(
            json.dumps(
                {"ok": False, "error": str(e), "trace": traceback.format_exc()[-2000:]},
                ensure_ascii=False,
            )
        )
        return 0


if __name__ == "__main__":
    sys.exit(main())
