"""Persistent exploration decisions and settlement accumulators.

The upstream decision id is the stable learning key. Execution and exit ids are
stored for tracing only. SQLite transactions make retries and cross-process
settlement idempotent; this module never writes the trading ledger.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

_SCHEMA_VERSION = 1
_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


class ExplorationDecisionStore:
    """Small SQLite state store shared by entry and exit processes."""

    def __init__(
        self,
        path: str | Path,
        *,
        busy_timeout_ms: int = 5000,
        read_only: bool = False,
    ):
        self.path = Path(path)
        self.read_only = bool(read_only)
        if not self.read_only:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.busy_timeout_ms = int(busy_timeout_ms)
        self.init_error: str | None = None
        try:
            if not self.read_only:
                self._initialize()
            else:
                self._verify_read_only_schema()
        except sqlite3.DatabaseError as exc:
            # Read paths fail closed (case_count=unknown); writes re-raise so the
            # application can emit state_unavailable instead of silently using 0.
            self.init_error = f"{type(exc).__name__}: {exc}"
            if self.read_only:
                raise

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with _LOCK:
            target = (
                f"file:{self.path.resolve().as_posix()}?mode=ro"
                if self.read_only
                else str(self.path)
            )
            conn = sqlite3.connect(
                target,
                uri=self.read_only,
                timeout=self.busy_timeout_ms / 1000.0,
            )
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            conn.execute("PRAGMA foreign_keys=ON")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS exploration_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS exploration_decisions (
                    upstream_decision_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL DEFAULT '',
                    direction TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL,
                    signal_ri REAL,
                    normal_probe_threshold REAL,
                    case_count INTEGER,
                    case_count_source TEXT,
                    exploration_enabled INTEGER NOT NULL DEFAULT 0,
                    admission_mode TEXT NOT NULL DEFAULT 'normal',
                    admission_reason TEXT NOT NULL DEFAULT '',
                    epsilon_admission REAL NOT NULL DEFAULT 0,
                    ftc_id TEXT,
                    ftc_track TEXT,
                    ftc_selection_mode TEXT NOT NULL DEFAULT 'none',
                    epsilon_ftc REAL NOT NULL DEFAULT 0,
                    track_multiplier REAL NOT NULL DEFAULT 1,
                    track_multiplier_shadow REAL,
                    track_sizing_applied INTEGER NOT NULL DEFAULT 0,
                    ess_id TEXT NOT NULL DEFAULT '',
                    cluster_id TEXT NOT NULL DEFAULT '',
                    learning_snapshot_json TEXT NOT NULL DEFAULT '{}',
                    total_decision_qty REAL,
                    execution_notional REAL,
                    finalized_at TEXT,
                    realized_pnl REAL NOT NULL DEFAULT 0,
                    fees REAL NOT NULL DEFAULT 0,
                    settled_qty REAL NOT NULL DEFAULT 0,
                    remaining_decision_qty REAL,
                    finalize_version INTEGER NOT NULL DEFAULT 0,
                    learning_status TEXT NOT NULL DEFAULT 'pending',
                    learning_attempts INTEGER NOT NULL DEFAULT 0,
                    learning_claimed_at REAL,
                    learned_at TEXT,
                    learning_error TEXT NOT NULL DEFAULT '',
                    learning_reason TEXT NOT NULL DEFAULT '',
                    learning_result_json TEXT NOT NULL DEFAULT '{}',
                    counts_as_case INTEGER NOT NULL DEFAULT 0,
                    ftc_epsilon_status TEXT NOT NULL DEFAULT 'pending',
                    ftc_epsilon_updated_at TEXT,
                    ftc_epsilon_error TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS admission_shadow (
                    upstream_decision_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL DEFAULT '',
                    direction TEXT NOT NULL DEFAULT '',
                    signal_ri REAL,
                    observed_at TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL,
                    evaluation_status TEXT NOT NULL DEFAULT 'observing',
                    evaluation_json TEXT NOT NULL DEFAULT '{}',
                    evaluated_at TEXT,
                    FOREIGN KEY (upstream_decision_id)
                        REFERENCES exploration_decisions(upstream_decision_id)
                );

                CREATE TABLE IF NOT EXISTS unresolved_close_fills (
                    fill_id TEXT PRIMARY KEY,
                    reason_code TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    details_json TEXT NOT NULL DEFAULT '{}',
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    occurrence_count INTEGER NOT NULL DEFAULT 1,
                    resolved_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_unresolved_close_status
                    ON unresolved_close_fills(status,first_seen_at);

                CREATE TABLE IF NOT EXISTS exploration_execution_ids (
                    upstream_decision_id TEXT NOT NULL,
                    execution_decision_id TEXT NOT NULL,
                    bound_at TEXT NOT NULL,
                    PRIMARY KEY (upstream_decision_id, execution_decision_id),
                    FOREIGN KEY (upstream_decision_id)
                        REFERENCES exploration_decisions(upstream_decision_id)
                );

                CREATE TABLE IF NOT EXISTS exploration_allocations (
                    upstream_decision_id TEXT NOT NULL,
                    execution_decision_id TEXT NOT NULL DEFAULT '',
                    exit_fill_id TEXT NOT NULL,
                    lot_id TEXT NOT NULL,
                    qty REAL NOT NULL,
                    realized_pnl REAL NOT NULL,
                    allocated_fee REAL NOT NULL,
                    entry_px REAL,
                    exit_px REAL,
                    remaining_decision_qty REAL,
                    received_at TEXT NOT NULL,
                    PRIMARY KEY (exit_fill_id, lot_id),
                    FOREIGN KEY (upstream_decision_id)
                        REFERENCES exploration_decisions(upstream_decision_id)
                );

                CREATE TABLE IF NOT EXISTS exploration_finalize_events (
                    upstream_decision_id TEXT PRIMARY KEY,
                    settlement_version INTEGER NOT NULL,
                    realized_pnl REAL NOT NULL,
                    fees REAL NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_exploration_finalized
                    ON exploration_decisions(finalized_at);
                CREATE INDEX IF NOT EXISTS idx_execution_upstream
                    ON exploration_execution_ids(execution_decision_id);
                """)
            columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(exploration_decisions)").fetchall()
            }
            additions = {
                "learning_snapshot_json": "TEXT NOT NULL DEFAULT '{}'",
                "total_decision_qty": "REAL",
                "execution_notional": "REAL",
                "learning_status": "TEXT NOT NULL DEFAULT 'pending'",
                "learning_attempts": "INTEGER NOT NULL DEFAULT 0",
                "learning_claimed_at": "REAL",
                "learned_at": "TEXT",
                "learning_error": "TEXT NOT NULL DEFAULT ''",
                "learning_reason": "TEXT NOT NULL DEFAULT ''",
                "learning_result_json": "TEXT NOT NULL DEFAULT '{}'",
                "counts_as_case": "INTEGER NOT NULL DEFAULT 0",
                "ftc_epsilon_status": "TEXT NOT NULL DEFAULT 'pending'",
                "ftc_epsilon_updated_at": "TEXT",
                "ftc_epsilon_error": "TEXT NOT NULL DEFAULT ''",
                "track_multiplier_shadow": "REAL",
                "track_sizing_applied": "INTEGER NOT NULL DEFAULT 0",
            }
            allocation_columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(exploration_allocations)").fetchall()
            }
            if "execution_decision_id" not in allocation_columns:
                conn.execute(
                    "ALTER TABLE exploration_allocations "
                    "ADD COLUMN execution_decision_id TEXT NOT NULL DEFAULT ''"
                )
            for price_column in ("entry_px", "exit_px"):
                if price_column not in allocation_columns:
                    conn.execute(
                        f"ALTER TABLE exploration_allocations " f"ADD COLUMN {price_column} REAL"
                    )
            for name, ddl in additions.items():
                if name not in columns:
                    conn.execute(f"ALTER TABLE exploration_decisions ADD COLUMN {name} {ddl}")
            if "ftc_epsilon_status" not in columns:
                # 旧版本没有独立 ε 状态，无法证明是否已更新；禁止升级后重放。
                conn.execute(
                    "UPDATE exploration_decisions SET ftc_epsilon_status='backfill_unknown' "
                    "WHERE finalized_at IS NOT NULL"
                )
            conn.execute(
                "INSERT OR IGNORE INTO exploration_meta(key,value,updated_at) VALUES(?,?,?)",
                ("schema_version", str(_SCHEMA_VERSION), _now()),
            )

    @staticmethod
    def _require_id(upstream_decision_id: str) -> str:
        value = str(upstream_decision_id or "").strip()
        if not value:
            raise ValueError("upstream_decision_id is required")
        return value

    @staticmethod
    def _float_or_default(value: Any, default: float) -> float:
        return default if value is None else float(value)

    @staticmethod
    def _validate_number(name: str, value: Any) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name} must be numeric") from exc
        if not math.isfinite(number):
            raise ValueError(f"{name} must be finite")
        return number

    def _verify_read_only_schema(self) -> None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master " "WHERE type='table' AND name='exploration_decisions'"
            ).fetchone()
            if row is None:
                raise sqlite3.DatabaseError(
                    "exploration_decisions schema not found; refusing to initialize "
                    "a database in read-only audit mode"
                )

    def get_or_create(self, upstream_decision_id: str, snapshot: dict[str, Any]) -> dict[str, Any]:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM exploration_decisions WHERE upstream_decision_id=?", (did,)
            ).fetchone()
            created = row is None
            if row is None:
                ri = snapshot.get("signal_ri")
                ri_value = None if ri is None else self._validate_number("signal_ri", ri)
                now = _now()
                conn.execute(
                    """
                    INSERT INTO exploration_decisions(
                        upstream_decision_id,symbol,direction,created_at,snapshot_json,
                        signal_ri,normal_probe_threshold,case_count,case_count_source,
                        exploration_enabled,admission_mode,admission_reason,
                        epsilon_admission,ftc_id,ftc_track,ftc_selection_mode,
                        epsilon_ftc,track_multiplier,track_multiplier_shadow,
                        track_sizing_applied,ess_id,cluster_id
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        did,
                        str(snapshot.get("symbol") or ""),
                        str(snapshot.get("direction") or ""),
                        now,
                        _json(snapshot),
                        ri_value,
                        snapshot.get("normal_probe_threshold"),
                        snapshot.get("case_count"),
                        str(snapshot.get("case_count_source") or "unknown"),
                        int(bool(snapshot.get("exploration_enabled"))),
                        str(snapshot.get("admission_mode") or "normal"),
                        str(snapshot.get("admission_reason") or snapshot.get("reason") or ""),
                        self._float_or_default(
                            snapshot.get("epsilon_admission"),
                            self._float_or_default(snapshot.get("epsilon"), 0.0),
                        ),
                        snapshot.get("ftc_id"),
                        snapshot.get("ftc_track"),
                        str(snapshot.get("ftc_selection_mode") or "none"),
                        self._float_or_default(snapshot.get("epsilon_ftc"), 0.0),
                        self._float_or_default(snapshot.get("track_multiplier"), 1.0),
                        (
                            None
                            if snapshot.get("track_multiplier_shadow") is None
                            else self._validate_number(
                                "track_multiplier_shadow",
                                snapshot["track_multiplier_shadow"],
                            )
                        ),
                        int(bool(snapshot.get("track_sizing_applied"))),
                        str(snapshot.get("ess_id") or ""),
                        str(snapshot.get("cluster_id") or ""),
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM exploration_decisions WHERE upstream_decision_id=?", (did,)
                ).fetchone()
            result = self._hydrate(conn, row)
            result["created"] = created
            return result

    def record_admission_shadow(self, upstream_decision_id: str, snapshot: dict[str, Any]) -> bool:
        """Persist a below-threshold hit for observation, never as a live case."""
        did = self._require_id(upstream_decision_id)
        try:
            observed_epoch = float(snapshot.get("observed_at_epoch"))
            time_valid = math.isfinite(observed_epoch) and observed_epoch > 0
        except (TypeError, ValueError):
            time_valid = False
        evaluation_status = "observing" if time_valid else "unevaluable"
        evaluation = (
            {}
            if time_valid
            else {
                "reason_code": "missing_event_time",
                "reason": (
                    "No trustworthy market event timestamp; "
                    "wall clock is not a historical anchor"
                ),
            }
        )
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO admission_shadow(
                    upstream_decision_id,symbol,direction,signal_ri,
                    observed_at,snapshot_json,evaluation_status,evaluation_json
                ) VALUES(?,?,?,?,?,?,?,?)
                """,
                (
                    did,
                    str(snapshot.get("symbol") or ""),
                    str(snapshot.get("direction") or ""),
                    snapshot.get("signal_ri"),
                    str(observed_epoch) if time_valid else "",
                    _json(snapshot),
                    evaluation_status,
                    _json(evaluation),
                ),
            )
            return cursor.rowcount > 0

    def get_admission_shadow(self, upstream_decision_id: str) -> dict[str, Any] | None:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM admission_shadow WHERE upstream_decision_id=?", (did,)
            ).fetchone()
            if row is None:
                return None
            result = dict(row)
            result["snapshot"] = json.loads(result.pop("snapshot_json") or "{}")
            result["evaluation"] = json.loads(result.pop("evaluation_json") or "{}")
            return result

    def evaluate_admission_shadows(
        self,
        price_fn: Any,
        *,
        now: float | None = None,
        limit: int = 100,
    ) -> dict[str, int]:
        """Evaluate hypothetical below-threshold directions at fixed horizons.

        This writes only ``admission_shadow.evaluation_json``. It never creates
        executions, realized PnL, cases, ESS updates or FTC epsilon events.
        """
        current = float(now if now is not None else time.time())
        report = {"due": 0, "evaluated": 0, "pending": 0, "failed": 0}
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT upstream_decision_id FROM admission_shadow
                WHERE evaluation_status IN ('observing','partially_evaluated')
                ORDER BY observed_at,upstream_decision_id LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
        for row in rows:
            did = str(row["upstream_decision_id"])
            shadow = self.get_admission_shadow(did) or {}
            snapshot = shadow.get("snapshot") or {}
            evaluation = shadow.get("evaluation") or {}
            horizons = evaluation.get("horizons")
            if not isinstance(horizons, dict):
                horizons = {}
            observed_at = snapshot.get("observed_at_epoch")
            entry_px = snapshot.get("entry_px")
            try:
                observed_at = float(observed_at)
                entry = float(entry_px)
                if not math.isfinite(observed_at) or observed_at <= 0:
                    raise ValueError("missing observed_at_epoch")
                if not math.isfinite(entry) or entry <= 0:
                    raise ValueError("missing entry_px")
            except (TypeError, ValueError):
                # Unlike a temporarily missing future candle, an absent anchor
                # can never become evaluable by scanning the same row again.
                self._set_admission_shadow_status(did, "unevaluable", horizons)
                continue
            direction = str(shadow.get("direction") or "").lower()
            if direction not in {"long", "short"}:
                self._set_admission_shadow_status(did, "unevaluable", horizons)
                continue
            raw_horizons = snapshot.get("horizons_min") or [60, 240, 1440]
            try:
                horizon_minutes = sorted({int(value) for value in raw_horizons if int(value) > 0})
            except (TypeError, ValueError):
                horizon_minutes = [60, 240, 1440]
            if not horizon_minutes:
                self._set_admission_shadow_status(did, "unevaluable", horizons)
                continue

            for horizon in horizon_minutes:
                key = str(horizon)
                prior = horizons.get(key)
                if isinstance(prior, dict) and prior.get("status") == "evaluated":
                    continue
                if current < observed_at + horizon * 60:
                    continue
                report["due"] += 1
                try:
                    price_result = price_fn(
                        str(shadow.get("symbol") or snapshot.get("symbol") or ""),
                        observed_at,
                        horizon,
                    )
                    if isinstance(price_result, dict):
                        sample_evidence = dict(price_result)
                        exit_px = sample_evidence.get("exit_px")
                    else:
                        sample_evidence = {"selection": "legacy_price_callback"}
                        exit_px = price_result
                    if exit_px is None:
                        report["pending"] += 1
                        continue
                    exit_price = float(exit_px)
                    if not math.isfinite(exit_price) or exit_price <= 0:
                        raise ValueError("invalid evaluation price")
                    sign = 1.0 if direction == "long" else -1.0
                    return_pct = sign * (exit_price / entry - 1.0)
                    outcome = {
                        "status": "evaluated",
                        "observed_at": observed_at,
                        "evaluated_at": _now(),
                        "entry_px": entry,
                        "exit_px": exit_price,
                        "return_pct": return_pct,
                        "correct": int(return_pct > 0),
                        "evidence_source": "admission_shadow_hypothetical",
                        "sampling": sample_evidence,
                    }
                    changed = self._save_admission_shadow_horizon(
                        did, horizon, horizon_minutes, outcome
                    )
                    if changed:
                        report["evaluated"] += 1
                        horizons[key] = outcome
                except Exception as exc:  # noqa: BLE001 — keep other horizons alive
                    report["failed"] += 1
                    logger = __import__("logging").getLogger(__name__)
                    logger.warning(
                        "[EXPLORATION_SHADOW] evaluation failed %s/%s: %s",
                        did,
                        horizon,
                        exc,
                    )
        return report

    def _set_admission_shadow_status(self, did: str, status: str, horizons: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE admission_shadow SET evaluation_status=?,evaluation_json=? "
                "WHERE upstream_decision_id=?",
                (status, _json({"horizons": horizons}), did),
            )

    def _save_admission_shadow_horizon(
        self,
        did: str,
        horizon: int,
        expected_horizons: list[int],
        outcome: dict[str, Any],
    ) -> bool:
        """Merge one horizon under BEGIN IMMEDIATE to avoid lost updates."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT evaluation_json FROM admission_shadow " "WHERE upstream_decision_id=?",
                (did,),
            ).fetchone()
            if row is None:
                return False
            evaluation = json.loads(row["evaluation_json"] or "{}")
            horizons = evaluation.get("horizons")
            if not isinstance(horizons, dict):
                horizons = {}
            key = str(horizon)
            if (horizons.get(key) or {}).get("status") == "evaluated":
                return False
            horizons[key] = {**outcome, "horizon_min": horizon}
            complete = all(
                (horizons.get(str(h)) or {}).get("status") == "evaluated" for h in expected_horizons
            )
            status = "evaluated" if complete else "partially_evaluated"
            evaluated_at = _now() if complete else None
            conn.execute(
                "UPDATE admission_shadow SET evaluation_status=?,"
                "evaluation_json=?,evaluated_at=COALESCE(?,evaluated_at) "
                "WHERE upstream_decision_id=?",
                (status, _json({"horizons": horizons}), evaluated_at, did),
            )
            return True

    def record_close_attribution_issue(
        self,
        fill_id: str | int,
        *,
        reason_code: str,
        details: dict[str, Any] | None = None,
    ) -> bool:
        """Persist an unattributed close by its 22 fill key, without guessing."""
        fill = str(fill_id or "").strip()
        reason = str(reason_code or "").strip()
        if not fill or not reason:
            return False
        now = _now()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO unresolved_close_fills(
                    fill_id,reason_code,status,details_json,
                    first_seen_at,last_seen_at,occurrence_count
                ) VALUES(?,?, 'pending',?,?,?,1)
                ON CONFLICT(fill_id) DO UPDATE SET
                    reason_code=excluded.reason_code,
                    status='pending',
                    details_json=excluded.details_json,
                    last_seen_at=excluded.last_seen_at,
                    resolved_at=NULL,
                    occurrence_count=unresolved_close_fills.occurrence_count+1
                """,
                (fill, reason, _json(details or {}), now, now),
            )
            return cursor.rowcount > 0

    def resolve_close_attribution_issue(self, fill_id: str | int) -> bool:
        fill = str(fill_id or "").strip()
        if not fill:
            return False
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE unresolved_close_fills
                SET status='resolved',resolved_at=?
                WHERE fill_id=? AND status='pending'
                """,
                (_now(), fill),
            )
            return cursor.rowcount > 0

    def unresolved_close_fills(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM unresolved_close_fills
                WHERE status='pending'
                ORDER BY first_seen_at,fill_id LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["details"] = json.loads(item.pop("details_json") or "{}")
            result.append(item)
        return result

    def bind_execution(self, upstream_decision_id: str, execution_decision_id: str) -> bool:
        did = self._require_id(upstream_decision_id)
        eid = str(execution_decision_id or "").strip()
        if not eid:
            return False
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO exploration_execution_ids(
                    upstream_decision_id,execution_decision_id,bound_at
                ) VALUES(?,?,?)
                """,
                (did, eid, _now()),
            )
        return True

    def upstream_for_execution(self, execution_decision_id: str) -> str | None:
        eid = str(execution_decision_id or "").strip()
        if not eid:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT upstream_decision_id FROM exploration_execution_ids "
                "WHERE execution_decision_id=? ORDER BY bound_at LIMIT 1",
                (eid,),
            ).fetchone()
        return str(row["upstream_decision_id"]) if row else None

    def execution_ids(self, upstream_decision_id: str) -> list[str]:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT execution_decision_id FROM exploration_execution_ids "
                "WHERE upstream_decision_id=? ORDER BY bound_at,execution_decision_id",
                (did,),
            ).fetchall()
            return [str(row[0]) for row in rows]

    def get(self, upstream_decision_id: str) -> dict[str, Any] | None:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM exploration_decisions WHERE upstream_decision_id=?", (did,)
            ).fetchone()
            return self._hydrate(conn, row) if row else None

    @staticmethod
    def _hydrate(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["snapshot"] = json.loads(result.pop("snapshot_json") or "{}")
        result["learning_snapshot"] = json.loads(result.pop("learning_snapshot_json") or "{}")
        result["learning_result"] = json.loads(result.pop("learning_result_json") or "{}")
        result["exploration_enabled"] = bool(result["exploration_enabled"])
        result["counts_as_case"] = bool(result["counts_as_case"])
        result["track_sizing_applied"] = bool(result["track_sizing_applied"])
        ids = conn.execute(
            "SELECT execution_decision_id FROM exploration_execution_ids "
            "WHERE upstream_decision_id=? ORDER BY bound_at,execution_decision_id",
            (result["upstream_decision_id"],),
        ).fetchall()
        result["execution_decision_ids"] = [str(r[0]) for r in ids]
        return result

    def get_close_fill_cursor(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM exploration_meta WHERE key='close_fill_cursor'"
            ).fetchone()
        return int(row["value"]) if row is not None else 0

    def set_close_fill_cursor(self, fill_id: int) -> None:
        value = max(0, int(fill_id))
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO exploration_meta(key,value,updated_at) "
                "VALUES('close_fill_cursor',?,?) "
                "ON CONFLICT(key) DO UPDATE SET "
                "value=CAST(MAX(CAST(excluded.value AS INTEGER),"
                " CAST(exploration_meta.value AS INTEGER)) AS TEXT),"
                "updated_at=excluded.updated_at",
                (str(value), _now()),
            )

    def mark_case_count_ready(self, baseline: int, *, source: str) -> None:
        count = int(baseline)
        if count < 0:
            raise ValueError("baseline must be >= 0")
        value = json.dumps(
            {"baseline": count, "source": str(source), "marked_at": _now()},
            ensure_ascii=False,
        )
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO exploration_meta(key,value,updated_at) VALUES('case_count_baseline',?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                (value, _now()),
            )

    def case_count(self) -> tuple[int | None, str]:
        """Return (count, source). Before explicit baseline registration: unknown."""
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT value FROM exploration_meta WHERE key='case_count_baseline'"
                ).fetchone()
                if row is None:
                    return None, "unknown"
                baseline = json.loads(row["value"])
                learned = conn.execute(
                    "SELECT COUNT(*) AS n FROM exploration_decisions WHERE counts_as_case=1"
                ).fetchone()["n"]
                return int(baseline["baseline"]) + int(learned), "settled_decisions"
        except Exception:
            return None, "unknown"

    def record_allocation(
        self,
        upstream_decision_id: str,
        *,
        exit_fill_id: str,
        lot_id: str,
        qty: float,
        realized_pnl: float,
        allocated_fee: float,
        execution_decision_id: str = "",
        entry_px: float | None = None,
        exit_px: float | None = None,
        remaining_decision_qty: float | None = None,
    ) -> bool:
        """Insert one lot allocation. Returns True only for a new event."""
        did = self._require_id(upstream_decision_id)
        exit_id = str(exit_fill_id or "").strip()
        lot = str(lot_id or "").strip()
        if not exit_id or not lot:
            raise ValueError("exit_fill_id and lot_id are required")
        qty = self._validate_number("qty", qty)
        pnl = self._validate_number("realized_pnl", realized_pnl)
        fee = self._validate_number("allocated_fee", allocated_fee)
        entry_price = None if entry_px is None else self._validate_number("entry_px", entry_px)
        exit_price = None if exit_px is None else self._validate_number("exit_px", exit_px)
        remaining = (
            None
            if remaining_decision_qty is None
            else self._validate_number("remaining_decision_qty", remaining_decision_qty)
        )
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            decision = conn.execute(
                "SELECT finalized_at FROM exploration_decisions WHERE upstream_decision_id=?",
                (did,),
            ).fetchone()
            if decision is None:
                raise KeyError(f"unknown upstream_decision_id: {did}")
            existing = conn.execute(
                "SELECT 1 FROM exploration_allocations "
                "WHERE upstream_decision_id=? AND exit_fill_id=? AND lot_id=?",
                (did, exit_id, lot),
            ).fetchone()
            if decision["finalized_at"] is not None:
                if existing is not None:
                    # 已处理事件的重复回调必须保持幂等；新事实不得改写终态。
                    return False
                raise ValueError("decision_already_finalized")
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO exploration_allocations(
                    upstream_decision_id,execution_decision_id,exit_fill_id,lot_id,
                    qty,realized_pnl,allocated_fee,entry_px,exit_px,
                    remaining_decision_qty,received_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    did,
                    str(execution_decision_id or ""),
                    exit_id,
                    lot,
                    qty,
                    pnl,
                    fee,
                    entry_price,
                    exit_price,
                    remaining,
                    _now(),
                ),
            )
            if cursor.rowcount == 0:
                return False
            conn.execute(
                """
                UPDATE exploration_decisions SET
                    realized_pnl=realized_pnl+?,
                    fees=fees+?,
                    settled_qty=settled_qty+?,
                    remaining_decision_qty=COALESCE(?,remaining_decision_qty)
                WHERE upstream_decision_id=?
                """,
                (pnl, fee, qty, remaining, did),
            )
            return True

    def settlement_price_vwap(
        self, upstream_decision_id: str
    ) -> tuple[float | None, float | None, str]:
        """Return qty-weighted actual entry/exit prices for all allocations.

        A missing price on any lot makes the corresponding VWAP unknown; mixing
        known and invented values would silently change reflection direction.
        """
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT qty,entry_px,exit_px FROM exploration_allocations "
                "WHERE upstream_decision_id=?",
                (did,),
            ).fetchall()
        entry_total = 0.0
        exit_total = 0.0
        qty_total = 0.0
        entry_complete = bool(rows)
        exit_complete = bool(rows)
        for row in rows:
            qty = abs(float(row["qty"] or 0.0))
            if qty <= 0:
                continue
            qty_total += qty
            if row["entry_px"] is None or float(row["entry_px"]) <= 0:
                entry_complete = False
            else:
                entry_total += qty * float(row["entry_px"])
            if row["exit_px"] is None or float(row["exit_px"]) <= 0:
                exit_complete = False
            else:
                exit_total += qty * float(row["exit_px"])
        if qty_total <= 0:
            return None, None, "price_history_unavailable"
        entry = entry_total / qty_total if entry_complete else None
        exit_price = exit_total / qty_total if exit_complete else None
        status = (
            "complete" if entry is not None and exit_price is not None else "partial_or_missing"
        )
        return entry, exit_price, status

    def attach_learning_snapshot(
        self,
        upstream_decision_id: str,
        snapshot: dict[str, Any],
        *,
        total_decision_qty: float | None = None,
    ) -> bool:
        """Attach the immutable pre-trade context needed by ReflectionEngine."""
        did = self._require_id(upstream_decision_id)
        if not isinstance(snapshot, dict):
            raise TypeError("snapshot must be a dict")
        total = (
            None
            if total_decision_qty is None
            else self._validate_number("total_decision_qty", total_decision_qty)
        )
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT learning_snapshot_json FROM exploration_decisions "
                "WHERE upstream_decision_id=?",
                (did,),
            ).fetchone()
            if row is None:
                raise KeyError(did)
            current = json.loads(row["learning_snapshot_json"] or "{}")
            if not current:
                conn.execute(
                    "UPDATE exploration_decisions SET learning_snapshot_json=?,"
                    "learning_status=CASE WHEN finalized_at IS NOT NULL "
                    "AND learning_status='skipped' "
                    "THEN 'pending' ELSE learning_status END,"
                    "learned_at=CASE WHEN finalized_at IS NOT NULL "
                    "AND learning_status='skipped' "
                    "THEN NULL ELSE learned_at END,"
                    "learning_reason=CASE WHEN finalized_at IS NOT NULL "
                    "AND learning_status='skipped' "
                    "THEN '' ELSE learning_reason END "
                    "WHERE upstream_decision_id=?",
                    (_json(snapshot), did),
                )
            if total is not None:
                conn.execute(
                    "UPDATE exploration_decisions SET total_decision_qty=? "
                    "WHERE upstream_decision_id=? AND total_decision_qty IS NULL",
                    (total, did),
                )
            return not current

    def update_quantity_state(
        self,
        upstream_decision_id: str,
        *,
        total_decision_qty: float | None,
        remaining_decision_qty: float | None,
    ) -> None:
        did = self._require_id(upstream_decision_id)
        total = (
            None
            if total_decision_qty is None
            else self._validate_number("total_decision_qty", total_decision_qty)
        )
        remaining = (
            None
            if remaining_decision_qty is None
            else self._validate_number("remaining_decision_qty", remaining_decision_qty)
        )
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE exploration_decisions SET "
                "total_decision_qty=COALESCE(?,total_decision_qty),"
                "remaining_decision_qty=COALESCE(?,remaining_decision_qty) "
                "WHERE upstream_decision_id=?",
                (total, remaining, did),
            )
            if cursor.rowcount == 0:
                raise KeyError(did)

    def record_execution_notional(self, upstream_decision_id: str, notional: float) -> None:
        did = self._require_id(upstream_decision_id)
        value = self._validate_number("execution_notional", notional)
        if value <= 0:
            raise ValueError("execution_notional must be positive")
        with self._connect() as conn:
            conn.execute(
                "UPDATE exploration_decisions SET execution_notional=? "
                "WHERE upstream_decision_id=?",
                (value, did),
            )

    def finalize_block_reason(self, upstream_decision_id: str) -> str:
        did = self._require_id(upstream_decision_id)
        decision = self.get(did)
        if decision is None:
            return "unknown_upstream_decision_id"
        if decision["finalized_at"] is not None:
            return "already_finalized"
        if decision["total_decision_qty"] is None:
            return "total_qty_unavailable"
        remaining = decision["remaining_decision_qty"]
        if remaining is None:
            return "remaining_qty_unavailable"
        if abs(float(remaining)) > 1e-12:
            return "remaining_qty_open"
        total = float(decision["total_decision_qty"])
        settled = float(decision["settled_qty"])
        tolerance = max(1e-9, abs(total) * 1e-9)
        if total <= 0 or abs(settled - total) > tolerance:
            return "settled_qty_mismatch"
        return ""

    def try_finalize(
        self,
        upstream_decision_id: str,
        *,
        total_decision_qty: float | None = None,
    ) -> dict[str, Any] | None:
        """Atomically finalize once only when all opened quantity is closed."""
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if total_decision_qty is not None:
                total_value = self._validate_number("total_decision_qty", total_decision_qty)
                conn.execute(
                    "UPDATE exploration_decisions SET "
                    "total_decision_qty=COALESCE(total_decision_qty,?) "
                    "WHERE upstream_decision_id=?",
                    (total_value, did),
                )
            row = conn.execute(
                "SELECT * FROM exploration_decisions WHERE upstream_decision_id=?", (did,)
            ).fetchone()
            if row is None:
                raise KeyError(did)
            if row["finalized_at"] is not None:
                return None
            remaining = row["remaining_decision_qty"]
            total = row["total_decision_qty"]
            settled = float(row["settled_qty"])
            if remaining is None or total is None or float(remaining) > 1e-12:
                return None
            total = float(total)
            tolerance = max(1e-9, abs(total) * 1e-9)
            if total <= 0 or abs(settled - total) > tolerance:
                return None
            version = int(row["finalize_version"] or 0) + 1
            finalized_at = _now()
            payload = {
                "upstream_decision_id": did,
                "settlement_version": version,
                "realized_pnl": float(row["realized_pnl"]),
                "fees": float(row["fees"]),
                "settled_qty": settled,
                "total_decision_qty": total,
                "finalized_at": finalized_at,
                "ess_id": row["ess_id"],
                "symbol": row["symbol"],
                "direction": row["direction"],
                "ftc_id": row["ftc_id"],
                "ftc_track": row["ftc_track"],
            }
            conn.execute(
                """
                UPDATE exploration_decisions
                SET finalized_at=?,finalize_version=?
                WHERE upstream_decision_id=? AND finalized_at IS NULL
                """,
                (finalized_at, version, did),
            )
            conn.execute(
                """
                INSERT INTO exploration_finalize_events(
                    upstream_decision_id,settlement_version,realized_pnl,fees,
                    payload_json,created_at
                ) VALUES(?,?,?,?,?,?)
                """,
                (
                    did,
                    version,
                    payload["realized_pnl"],
                    payload["fees"],
                    _json(payload),
                    finalized_at,
                ),
            )
            return payload

    def finalized_pnl(self, upstream_decision_id: str) -> float | None:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT realized_pnl FROM exploration_decisions "
                "WHERE upstream_decision_id=? AND finalized_at IS NOT NULL",
                (did,),
            ).fetchone()
            return float(row["realized_pnl"]) if row else None

    def claim_learning(self, upstream_decision_id: str, *, stale_after_sec: float = 300.0) -> bool:
        """Claim a finalized event; expired crashed claims can be retried."""
        did = self._require_id(upstream_decision_id)
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                """
                UPDATE exploration_decisions SET
                    learning_status='learning',
                    learning_attempts=learning_attempts+1,
                    learning_claimed_at=?,
                    learning_error=''
                WHERE upstream_decision_id=?
                  AND finalized_at IS NOT NULL
                  AND learned_at IS NULL
                  AND (
                      learning_status IN ('pending','failed')
                      OR learning_claimed_at IS NULL
                      OR learning_claimed_at < ?
                  )
                """,
                (now, did, now - float(stale_after_sec)),
            )
            return cursor.rowcount == 1

    def complete_learning(
        self,
        upstream_decision_id: str,
        result: dict[str, Any],
        *,
        counts_as_case: bool,
        reason: str = "",
    ) -> None:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE exploration_decisions SET
                    learning_status='learned',learned_at=?,learning_claimed_at=NULL,
                    learning_error='',learning_reason=?,learning_result_json=?,
                    counts_as_case=?
                WHERE upstream_decision_id=? AND finalized_at IS NOT NULL
                """,
                (
                    _now(),
                    str(reason),
                    _json(result),
                    int(bool(counts_as_case)),
                    did,
                ),
            )
            if cursor.rowcount == 0:
                raise KeyError(did)

    def fail_learning(self, upstream_decision_id: str, error: str) -> None:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE exploration_decisions SET
                    learning_status='failed',learning_claimed_at=NULL,
                    learning_error=?
                WHERE upstream_decision_id=? AND learned_at IS NULL
                """,
                (str(error)[:1000], did),
            )

    def skip_learning(self, upstream_decision_id: str, reason: str) -> None:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE exploration_decisions SET
                    learning_status='skipped',learned_at=?,learning_claimed_at=NULL,
                    learning_reason=?,counts_as_case=0
                WHERE upstream_decision_id=? AND learned_at IS NULL
                """,
                (_now(), str(reason), did),
            )

    def finalize_event(self, upstream_decision_id: str) -> dict[str, Any] | None:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM exploration_finalize_events "
                "WHERE upstream_decision_id=?",
                (did,),
            ).fetchone()
            return json.loads(row["payload_json"]) if row else None

    def open_settlement_candidates(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """Unfinalized decisions with at least one real close allocation."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT d.* FROM exploration_decisions d
                WHERE d.finalized_at IS NULL
                  AND EXISTS (
                      SELECT 1 FROM exploration_allocations a
                      WHERE a.upstream_decision_id=d.upstream_decision_id
                  )
                ORDER BY d.upstream_decision_id LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            return [self._hydrate(conn, row) for row in rows]

    def mark_ftc_epsilon_done(self, upstream_decision_id: str) -> None:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE exploration_decisions SET
                    ftc_epsilon_status='done',ftc_epsilon_updated_at=?,
                    ftc_epsilon_error=''
                WHERE upstream_decision_id=? AND finalized_at IS NOT NULL
                """,
                (_now(), did),
            )

    def fail_ftc_epsilon(self, upstream_decision_id: str, error: str) -> None:
        did = self._require_id(upstream_decision_id)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE exploration_decisions SET
                    ftc_epsilon_status='failed',ftc_epsilon_error=?
                WHERE upstream_decision_id=? AND finalized_at IS NOT NULL
                  AND ftc_epsilon_status != 'done'
                """,
                (str(error)[:1000], did),
            )

    def pending_ftc_epsilon(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM exploration_decisions
                WHERE finalized_at IS NOT NULL
                  AND ftc_epsilon_status IN ('pending','failed')
                ORDER BY finalized_at,upstream_decision_id LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            return [self._hydrate(conn, row) for row in rows]

    def pending_finalizations(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM exploration_decisions
                WHERE finalized_at IS NOT NULL
                  AND learned_at IS NULL
                  AND learning_status != 'skipped'
                ORDER BY finalized_at,upstream_decision_id LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            return [self._hydrate(conn, row) for row in rows]

    @staticmethod
    def _diagnose_decision(decision: dict[str, Any], execution_ids: list[str]) -> dict[str, Any]:
        """Explain where a chain stopped without inferring an unlogged order block."""
        reasons: list[str] = []
        actions: list[str] = []
        ri = decision.get("signal_ri")
        if ri is None:
            snapshot = decision.get("snapshot") or {}
            if isinstance(snapshot, dict):
                ri = snapshot.get("signal_ri")
        try:
            ri_value = float(ri) if ri is not None else None
        except (TypeError, ValueError):
            ri_value = None
        # Exploration admission only adds the 0.50-0.60 probe band.  It never
        # disables the pre-existing >=0.50 main-chain order path.
        order_expected = True if ri_value is not None and ri_value >= 0.50 else None
        if ri_value is not None and ri_value < 0.50:
            order_expected = False
        notional = decision.get("execution_notional")
        if execution_ids:
            order_status = "execution_bound"
        elif notional is not None and float(notional) > 0:
            order_status = "notional_recorded_execution_unbound"
            reasons.append("execution_id_binding_missing")
            actions.append("inspect_entry_execution_binding")
        else:
            order_status = "no_execution_bound"
            if order_expected is True:
                reasons.append("no_order_or_execution_not_bound")
                actions.append("inspect_entry_block_reason_and_execution_binding")
            elif order_expected is False:
                reasons.append("expected_no_live_order")
                actions.append("observe_only_below_admission_threshold")
            else:
                reasons.append("order_expectation_unknown")
                actions.append("inspect_missing_signal_ri_and_entry_decision")

        finalized = decision.get("finalized_at") is not None
        total = decision.get("total_decision_qty")
        remaining = decision.get("remaining_decision_qty")
        settled = float(decision.get("settled_qty") or 0.0)
        if finalized:
            settlement_status = "finalized"
        elif not execution_ids and notional is None:
            settlement_status = "not_started_no_execution"
        elif total is None:
            settlement_status = "total_qty_unavailable"
            reasons.append(settlement_status)
            actions.append("inspect_22_position_lot_truth_and_quantity_lookup")
        elif remaining is None:
            settlement_status = "remaining_qty_unavailable"
            reasons.append(settlement_status)
            actions.append("refresh_remaining_quantity_from_22")
        elif abs(float(remaining)) > 1e-12:
            settlement_status = "remaining_qty_open"
            reasons.append(settlement_status)
        else:
            tolerance = max(1e-9, abs(float(total)) * 1e-9)
            if float(total) <= 0 or abs(settled - float(total)) > tolerance:
                settlement_status = "settled_qty_mismatch"
                reasons.append(settlement_status)
                actions.append("reconcile_allocations_and_lot_quantities")
            else:
                settlement_status = "ready_to_finalize"
                reasons.append("finalize_pending")
                actions.append("run_settlement_recovery")

        learning_status = str(decision.get("learning_status") or "pending")
        learning_reason = str(decision.get("learning_reason") or "")
        if finalized and learning_status in {"pending", "failed", "skipped"}:
            detail = str(decision.get("learning_error") or learning_reason or "")
            reasons.append(f"learning_{learning_status}")
            if detail:
                reasons.append(detail)
            if detail == "missing_learning_snapshot":
                actions.append("attach_learning_snapshot_from_signal_event")
            elif detail == "ess_id_empty_skip_ess":
                actions.append("restore_ess_id_on_new_signal; no_top_ess_backfill")
            else:
                actions.append("inspect_learning_error_and_run_settlement_recovery")
        elif finalized and learning_reason == "ess_id_empty_skip_ess":
            # The closed PnL decision is still a case, but its ESS was not updated.
            reasons.append(learning_reason)
            actions.append("restore_ess_id_on_new_signal; no_top_ess_backfill")
        if finalized and str(decision.get("ftc_epsilon_status") or "") in {
            "pending",
            "failed",
        }:
            reasons.append(f"ftc_epsilon_{decision['ftc_epsilon_status']}")
            actions.append("retry_ftc_epsilon_after_checking_state_store")

        ftc_id = str(decision.get("ftc_id") or "")
        track = str(decision.get("ftc_track") or "")
        sizing_applied = bool(decision.get("track_sizing_applied")) and track in {
            "explore",
            "mixed",
            "exploit",
            "discard",
        }
        if not ftc_id:
            ftc_status = "not_selected"
        elif sizing_applied:
            ftc_status = "sizing_applied"
        else:
            ftc_status = "shadow_only"
            reasons.append("ftc_shadow_not_counted_as_sized_execution")
        if ftc_id:
            actions.append("run_ftc_lifecycle_review_for_actual_transition_decision")
        return {
            "order_expected": order_expected,
            "order_status": order_status,
            "settlement_status": settlement_status,
            "learning_status": learning_status,
            "ftc_transition_status": ftc_status,
            "reason_codes": list(dict.fromkeys(reasons)),
            "next_actions": list(dict.fromkeys(actions)),
        }

    def decision_chain(self, upstream_decision_id: str) -> dict[str, Any]:
        did = self._require_id(upstream_decision_id)
        decision = self.get(did)
        if decision is None:
            raise KeyError(did)
        execution_ids = self.execution_ids(did)
        with self._connect() as conn:
            allocations = [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM exploration_allocations WHERE upstream_decision_id=? "
                    "ORDER BY exit_fill_id,lot_id",
                    (did,),
                ).fetchall()
            ]
            finalize = conn.execute(
                "SELECT * FROM exploration_finalize_events WHERE upstream_decision_id=?",
                (did,),
            ).fetchone()
        return {
            "decision": decision,
            "execution_ids": execution_ids,
            "allocations": allocations,
            "finalize_event": json.loads(finalize["payload_json"]) if finalize else None,
            "diagnosis": self._diagnose_decision(decision, execution_ids),
        }

    def daily_summary(self, day: str = "") -> dict[str, Any]:
        """UTC day summary; PnL counts finalized decisions only."""
        if day:
            start = f"{day}T00:00:00"
            end = f"{day}T23:59:59.999999"
        else:
            start = "0000-01-01"
            end = "9999-12-31"
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM exploration_decisions "
                "WHERE substr(created_at,1,19) BETWEEN ? AND ?",
                (start, end),
            ).fetchall()
            execution_rows = conn.execute(
                "SELECT upstream_decision_id,GROUP_CONCAT(execution_decision_id) AS ids "
                "FROM exploration_execution_ids GROUP BY upstream_decision_id"
            ).fetchall()
            execution_ids = {
                str(row["upstream_decision_id"]): [
                    value for value in str(row["ids"] or "").split(",") if value
                ]
                for row in execution_rows
            }
            attribution_bad = conn.execute(
                "SELECT COUNT(*) AS n FROM unresolved_close_fills "
                "WHERE substr(first_seen_at,1,19) BETWEEN ? AND ?",
                (start, end),
            ).fetchone()["n"]
            unresolved_pending = conn.execute(
                "SELECT COUNT(*) AS n FROM unresolved_close_fills "
                "WHERE status='pending' "
                "AND substr(first_seen_at,1,19) BETWEEN ? AND ?",
                (start, end),
            ).fetchone()["n"]
            open_ids = {
                str(row["upstream_decision_id"])
                for row in conn.execute(
                    "SELECT DISTINCT a.upstream_decision_id "
                    "FROM exploration_allocations a "
                    "JOIN exploration_decisions d "
                    "ON d.upstream_decision_id=a.upstream_decision_id "
                    "WHERE d.finalized_at IS NULL"
                ).fetchall()
            }
            pnl = conn.execute(
                """
                SELECT COALESCE(SUM(json_extract(payload_json,'$.realized_pnl')),0) AS pnl
                FROM exploration_finalize_events
                WHERE substr(created_at,1,19) BETWEEN ? AND ?
                """,
                (start, end),
            ).fetchone()["pnl"]
        result = {
            "day": day or "all",
            "decisions": len(rows),
            "shadow_below_threshold": 0,
            "live_explore": 0,
            "normal": 0,
            "disabled": 0,
            "finalized": 0,
            "learned_cases": 0,
            "realized_pnl": float(pnl or 0.0),
            "admission_explore_decisions": 0,
            "ftc_explore_selections": 0,
            "explore_candidate_empty": 0,
            "attribution_unavailable": 0,
            "unresolved_attribution_pending": 0,
            "settlement_pending": 0,
            "learning_unconfirmed": 0,
            "ftc_epsilon_update_failed": 0,
            "no_execution_bound": 0,
            "execution_id_binding_missing": 0,
            "settlement_blocked": 0,
            "settlement_open": 0,
            "ftc_shadow_not_counted": 0,
            "ftc_transition_review_pending": 0,
            "diagnostic_decisions": [],
        }
        diagnostic_rows: list[dict[str, Any]] = []
        for row in rows:
            mode = str(row["admission_mode"] or "normal")
            if mode in result:
                result[mode] += 1
            if row["finalized_at"]:
                result["finalized"] += 1
            if row["counts_as_case"]:
                result["learned_cases"] += 1
            if mode in {"live_explore", "shadow_below_threshold"}:
                result["admission_explore_decisions"] += 1
            try:
                snapshot = json.loads(row["snapshot_json"] or "{}")
            except (TypeError, ValueError):
                snapshot = {}
            if str(snapshot.get("ftc_selection_mode") or "") in {
                "epsilon_explore_hit",
                "explore",
                "explore_candidate",
            }:
                result["ftc_explore_selections"] += 1
            if snapshot.get("ftc_selection_reason") == "explore_candidate_empty":
                result["explore_candidate_empty"] += 1
            if row["finalized_at"] and row["learning_status"] in {
                "pending",
                "failed",
                "skipped",
            }:
                result["learning_unconfirmed"] += 1
            if row["ftc_epsilon_status"] == "failed":
                result["ftc_epsilon_update_failed"] += 1
            if not row["finalized_at"] and row["upstream_decision_id"] in open_ids:
                result["settlement_pending"] += 1
            decision = dict(row)
            decision["snapshot"] = snapshot
            decision["track_sizing_applied"] = bool(decision.get("track_sizing_applied"))
            diagnosis = self._diagnose_decision(
                decision, execution_ids.get(str(row["upstream_decision_id"]), [])
            )
            if diagnosis["order_status"] == "no_execution_bound" and diagnosis["order_expected"]:
                result["no_execution_bound"] += 1
            if "execution_id_binding_missing" in diagnosis["reason_codes"]:
                result["execution_id_binding_missing"] += 1
            if diagnosis["settlement_status"] == "remaining_qty_open":
                result["settlement_open"] += 1
            if diagnosis["settlement_status"] in {
                "total_qty_unavailable",
                "remaining_qty_unavailable",
                "settled_qty_mismatch",
                "ready_to_finalize",
            }:
                result["settlement_blocked"] += 1
            if diagnosis["ftc_transition_status"] == "shadow_only":
                result["ftc_shadow_not_counted"] += 1
            if decision.get("ftc_id"):
                result["ftc_transition_review_pending"] += 1
            actionable = [
                code
                for code in diagnosis["reason_codes"]
                if code != "ftc_shadow_not_counted_as_sized_execution"
            ]
            if actionable and not (
                diagnosis["order_status"] == "no_execution_bound"
                and diagnosis["order_expected"] is False
                and diagnosis["settlement_status"] == "not_started_no_execution"
            ):
                diagnostic_rows.append(
                    {
                        "upstream_decision_id": decision["upstream_decision_id"],
                        "symbol": decision.get("symbol"),
                        "diagnosis": diagnosis,
                    }
                )
        result["attribution_unavailable"] = int(attribution_bad or 0)
        result["unresolved_attribution_pending"] = int(unresolved_pending or 0)
        result["diagnostic_decisions"] = diagnostic_rows[:100]
        result["diagnostic_decisions_truncated"] = max(0, len(diagnostic_rows) - 100)
        return result

    def learning_events(self, upstream_decision_id: str) -> dict[str, Any]:
        decision = self.get(upstream_decision_id)
        if decision is None:
            raise KeyError(upstream_decision_id)
        with self._connect() as conn:
            allocations = [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM exploration_allocations WHERE upstream_decision_id=? "
                    "ORDER BY exit_fill_id,lot_id",
                    (upstream_decision_id,),
                ).fetchall()
            ]
            finalize = conn.execute(
                "SELECT * FROM exploration_finalize_events WHERE upstream_decision_id=?",
                (upstream_decision_id,),
            ).fetchone()
        return {
            "decision": decision,
            "allocations": allocations,
            "finalize_event": dict(finalize) if finalize else None,
        }
