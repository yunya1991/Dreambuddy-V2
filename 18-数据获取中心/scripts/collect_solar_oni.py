#!/usr/bin/env python3
"""NOAA CPC ONI 直采：raw 快照 + sha256（公共领域，3 月滑动海温异常）。

口径（62 SPEC-62-太阳黑子周期板块 v0.5 §四 M4）：
  - 只消费 NOAA CPC oni.ascii.txt（SEAS YR TOTAL ANOM），ANOM 即 ONI；
  - 季节 → 中心月：DJF→1 月、JFM→2 月 … NDJ→12 月（与 3 月滑动的中心月口径一致）；
  - raw 落 18/data/raw/solar_oni/<yyyymmdd>.json + 同名 .sha256，保留 24 个月；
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
DEFAULT_RAW_DIR = BASE / "data" / "raw" / "solar_oni"
URL = "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt"
ATTRIBUTION = "Source: NOAA CPC Oceanic Niño Index (ONI), public domain (US Government)"

# 3 月滑动窗口 → 中心月（同一季节只保留中心月一条，避免重复计入自相关）
SEASON_CENTER = {
    "DJF": 1,
    "JFM": 2,
    "FMA": 3,
    "MAM": 4,
    "AMJ": 5,
    "MJJ": 6,
    "JJA": 7,
    "JAS": 8,
    "ASO": 9,
    "SON": 10,
    "OND": 11,
    "NDJ": 12,
}


def fetch(url: str = URL, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "dreambuddy-solar/1.0"})
    with urllib.request.urlopen(
        req, timeout=timeout
    ) as resp:  # noqa: S310 — 固定公共领域 https 端点
        return resp.read()


def parse_oni(payload: bytes) -> list[dict]:
    """ONI ascii → [{"time-tag": "YYYY-MM", "oni": anom}]（season 落在中心月）。"""
    text = payload.decode("utf-8", errors="replace")
    observations: list[dict] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        season, year, _total, anom = parts[0].upper(), parts[1], parts[2], parts[3]
        month = SEASON_CENTER.get(season)
        if month is None or not year.isdigit():
            continue
        try:
            value = float(anom)
        except ValueError:
            continue
        observations.append({"time-tag": f"{int(year):04d}-{month:02d}", "oni": value})
    observations.sort(key=lambda row: row["time-tag"])
    return observations


def run(raw_dir=None, url: str = URL, keep_months: int = 24) -> int:
    try:
        payload = fetch(url)
    except Exception as exc:  # noqa: BLE001 — 采集失败不得阻塞任何链路
        print(f"[collect_solar_oni] skip: {type(exc).__name__}: {exc}", flush=True)
        return 0
    observations = parse_oni(payload)
    if not observations:
        print("[collect_solar_oni] skip: empty observations", flush=True)
        return 0

    now = datetime.now(timezone.utc)
    doc = {
        "source": "noaa_cpc_oni",
        "source_url": url,
        "license": "public_domain_us_gov",
        "attribution": ATTRIBUTION,
        "series_version": "oni_v5",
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
    print(f"[collect_solar_oni] ok rows={len(observations)} out={target}", flush=True)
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
    parser = argparse.ArgumentParser(description="NOAA CPC ONI 直采（raw 快照 + sha256）")
    parser.add_argument("--raw-dir", default=None)
    parser.add_argument("--url", default=URL)
    parser.add_argument("--keep-months", type=int, default=24)
    args = parser.parse_args(argv)
    return run(args.raw_dir, args.url, args.keep_months)


if __name__ == "__main__":
    raise SystemExit(main())
