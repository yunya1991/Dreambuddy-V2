#!/usr/bin/env python3
"""NOAA SWPC 太阳黑子直采：raw 快照 + sha256（公共领域镜像，不直连 SILSO）。

口径（62 SPEC-62-太阳黑子周期板块 v0.5 §2.3/§五）：
  - 只消费 NOAA SWPC 公共领域端点；SILSO 仅以 NOAA 镜像形式署名；
  - raw 落 18/data/raw/solar/<yyyymmdd>.json + 同名 .sha256，保留 24 个月；
  - 端点失败：退出 0（保留上次好数据），不写半截文件。

云端为唯一写入口；本地只跑通脚本与测试。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DEFAULT_RAW_DIR = BASE / "data" / "raw" / "solar"
URL = "https://services.swpc.noaa.gov/json/solar-cycle/observed-solar-cycle-indices.json"
ATTRIBUTION = "Source: WDC-SILSO, Royal Observatory of Belgium, Brussels, DOI: 10.24414/qnza-ac80 (via NOAA SWPC)"


def fetch(url: str = URL, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "dreambuddy-solar/1.0"})
    with urllib.request.urlopen(
        req, timeout=timeout
    ) as resp:  # noqa: S310 — 固定公共领域 https 端点
        return resp.read()


def run(raw_dir=None, url: str = URL, keep_months: int = 24) -> int:
    try:
        payload = fetch(url)
    except Exception as exc:  # noqa: BLE001 — 采集失败不得阻塞任何链路
        print(f"[collect_solar] skip: {type(exc).__name__}: {exc}", flush=True)
        return 0
    try:
        observations = json.loads(payload)
    except json.JSONDecodeError as exc:
        print(f"[collect_solar] skip: bad json: {exc}", flush=True)
        return 0
    if not isinstance(observations, list) or not observations:
        print("[collect_solar] skip: empty observations", flush=True)
        return 0

    now = datetime.now(timezone.utc)
    doc = {
        "source": "noaa_swpc",
        "source_url": url,
        "license": "public_domain_us_gov",
        "attribution": ATTRIBUTION,
        "series_version": "silsov2_swpc",
        "retrieved_at": now.isoformat(),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "observations": observations,
    }
    directory = Path(raw_dir or DEFAULT_RAW_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{now.strftime('%Y%m%d')}.json"
    tmp = target.with_suffix(f".tmp.{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)
    (directory / f"{target.stem}.sha256").write_text(doc["sha256"], encoding="utf-8")
    prune(directory, keep_months)
    print(f"[collect_solar] ok rows={len(observations)} out={target}", flush=True)
    return 0


def prune(directory: Path, keep_months: int) -> None:
    files = sorted(directory.glob("*.json"))
    if len(files) <= keep_months:
        return
    for path in files[: len(files) - keep_months]:
        try:
            path.unlink()
            sidecar = path.with_suffix(".sha256")
            if sidecar.exists():
                sidecar.unlink()
        except OSError:
            continue


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="NOAA SWPC 太阳黑子直采（raw 快照 + sha256）")
    parser.add_argument("--raw-dir", default=None)
    parser.add_argument("--url", default=URL)
    parser.add_argument("--keep-months", type=int, default=24)
    args = parser.parse_args(argv)
    return run(args.raw_dir, args.url, args.keep_months)


if __name__ == "__main__":
    raise SystemExit(main())
