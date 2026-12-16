"""SQLite persistence for FTC definitions, evidence and exploration factor.

The store owns only FTC-domain tables.  Every epsilon event is processed in a
``BEGIN IMMEDIATE`` transaction and recorded under a caller-supplied event key;
concurrent entry/exit processes therefore serialize read-modify-write cycles
and retries cannot apply the same settlement twice.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from .ftc_schema import FTC

SCHEMA_VERSION = 1
DEFAULT_EPSILON_STATE = {
    "epsilon": 0.3,
    "trade_stagnation_count": 0,
    "ess_stagnation_count": 0,
    "prev_max_ess": 0.0,
}


class FTCStateUnavailable(RuntimeError):
    """Raised when FTC state cannot be safely read or written."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


class FTCStateStore:
    """Small, injectable SQLite repository shared by FTC processes."""

    def __init__(self, path: str | Path, *, busy_timeout_ms: int = 10_000):
        self.path = Path(path)
        self.busy_timeout_ms = int(busy_timeout_ms)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._initialize()
        except (OSError, sqlite3.Error) as exc:
            raise FTCStateUnavailable(
                f"FTC state unavailable at {self.path}: {type(exc).__name__}: {exc}"
            ) from exc

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(
                self.path,
                timeout=self.busy_timeout_ms / 1000.0,
                isolation_level=None,
            )
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn
        finally:
            if conn is not None:
                conn.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            with self._connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    yield conn
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        except sqlite3.Error as exc:
            raise FTCStateUnavailable(
                f"FTC state transaction failed: {type(exc).__name__}: {exc}"
            ) from exc

    def _initialize(self) -> None:
        with self._connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS ftc_meta (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ftc_candidates (
                    ftc_id TEXT PRIMARY KEY,
                    definition_json TEXT NOT NULL,
                    track TEXT NOT NULL,
                    source TEXT NOT NULL,
                    ess REAL,
                    n_backtest INTEGER NOT NULL DEFAULT 0,
                    n_live_direction INTEGER NOT NULL DEFAULT 0,
                    n_live_execution INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ftc_epsilon_state (
                    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                    epsilon REAL NOT NULL,
                    trade_stagnation_count INTEGER NOT NULL DEFAULT 0,
                    ess_stagnation_count INTEGER NOT NULL DEFAULT 0,
                    prev_max_ess REAL NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ftc_epsilon_events (
                    event_key TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ftc_track_transitions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ftc_id TEXT NOT NULL,
                    from_track TEXT NOT NULL,
                    to_track TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    ess_before REAL,
                    ess_after REAL,
                    n_backtest INTEGER NOT NULL DEFAULT 0,
                    n_live_direction INTEGER NOT NULL DEFAULT 0,
                    n_live_execution INTEGER NOT NULL DEFAULT 0,
                    rule_version TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ftc_lifecycle_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ftc_id TEXT NOT NULL,
                    from_track TEXT NOT NULL,
                    to_track TEXT,
                    reason TEXT NOT NULL,
                    rule_version TEXT NOT NULL,
                    ess_before REAL,
                    n_backtest INTEGER NOT NULL DEFAULT 0,
                    n_live_direction INTEGER NOT NULL DEFAULT 0,
                    n_live_execution INTEGER NOT NULL DEFAULT 0,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_ftc_lifecycle_decisions
                    ON ftc_lifecycle_decisions(ftc_id,id);

                CREATE TABLE IF NOT EXISTS ftc_online_events (
                    event_key TEXT PRIMARY KEY,
                    ftc_id TEXT NOT NULL,
                    evidence_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_ftc_online_events_ftc
                    ON ftc_online_events(ftc_id,evidence_type);

                CREATE TABLE IF NOT EXISTS ftc_legacy_unmapped (
                    ftc_id TEXT PRIMARY KEY,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_ftc_transition_id
                    ON ftc_track_transitions(id);

                CREATE INDEX IF NOT EXISTS idx_ftc_track
                    ON ftc_candidates(track);
                """)
            conn.execute(
                """
                INSERT OR IGNORE INTO ftc_epsilon_state(
                    singleton_id,epsilon,trade_stagnation_count,
                    ess_stagnation_count,prev_max_ess,updated_at
                ) VALUES(1,?,0,0,?,?)
                """,
                (
                    DEFAULT_EPSILON_STATE["epsilon"],
                    DEFAULT_EPSILON_STATE["prev_max_ess"],
                    _now(),
                ),
            )
            conn.execute(
                "INSERT OR IGNORE INTO ftc_meta(key,value_json,updated_at) "
                "VALUES('schema_version',?,?)",
                (_json(SCHEMA_VERSION), _now()),
            )

    # ─── FTC candidate repository ────────────────────────────────────────

    def save_ftc(self, ftc: Any) -> None:
        data = ftc.to_dict()
        now = _now()
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO ftc_candidates(
                    ftc_id,definition_json,track,source,ess,n_backtest,
                    n_live_direction,n_live_execution,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(ftc_id) DO UPDATE SET
                    definition_json=excluded.definition_json,
                    track=excluded.track,
                    source=excluded.source,
                    ess=excluded.ess,
                    n_backtest=excluded.n_backtest,
                    n_live_direction=excluded.n_live_direction,
                    n_live_execution=excluded.n_live_execution,
                    updated_at=excluded.updated_at
                """,
                (
                    ftc.ftc_id,
                    _json(data),
                    str(ftc.track),
                    str(ftc.source),
                    ftc.ess,
                    int(ftc.n_backtest or 0),
                    int(ftc.n_live_direction or 0),
                    int(ftc.n_live_execution or 0),
                    now,
                ),
            )

    def patch_ftc_backtest(self, ftc_id: str, values: dict[str, Any]) -> dict[str, Any]:
        """Merge synthetic-backtest fields into the latest committed snapshot.

        JSON merge is intentionally field-scoped so a long-running backtest
        cannot erase online direction/execution results committed elsewhere.
        """
        allowed = {
            "ess",
            "n_samples",
            "n_backtest",
            "backtest_ess",
            "backtest_h",
            "backtest_s",
            "backtest_updated_at",
            "evidence_source",
            "state_updated_at",
        }
        patch = {key: value for key, value in values.items() if key in allowed}
        if not patch:
            return {}
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT definition_json FROM ftc_candidates WHERE ftc_id=?",
                (str(ftc_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown FTC: {ftc_id}")
            definition = json.loads(row["definition_json"])
            has_online = (
                int(definition.get("n_live_direction") or 0)
                + int(definition.get("n_live_execution") or 0)
                > 0
            )
            if has_online:
                patch.pop("ess", None)
            definition.update(patch)
            conn.execute(
                """
                UPDATE ftc_candidates SET
                    definition_json=?,ess=?,n_backtest=?,updated_at=?
                WHERE ftc_id=?
                """,
                (
                    _json(definition),
                    definition.get("ess"),
                    int(definition.get("n_backtest") or 0),
                    _now(),
                    str(ftc_id),
                ),
            )
            return dict(definition)

    def patch_ftc_fields(self, ftc_id: str, values: dict[str, Any]) -> None:
        """Merge selected fields into the latest committed FTC definition."""
        allowed = {item.name for item in fields(FTC)}
        patch = {key: value for key, value in values.items() if key in allowed}
        if not patch:
            return
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT definition_json FROM ftc_candidates WHERE ftc_id=?",
                (str(ftc_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown FTC: {ftc_id}")
            definition = json.loads(row["definition_json"])
            definition.update(patch)
            conn.execute(
                """
                UPDATE ftc_candidates SET
                    definition_json=?,track=?,source=?,ess=?,n_backtest=?,
                    n_live_direction=?,n_live_execution=?,updated_at=?
                WHERE ftc_id=?
                """,
                (
                    _json(definition),
                    str(definition.get("track") or "explore"),
                    str(definition.get("source") or ""),
                    definition.get("ess"),
                    int(definition.get("n_backtest") or 0),
                    int(definition.get("n_live_direction") or 0),
                    int(definition.get("n_live_execution") or 0),
                    _now(),
                    str(ftc_id),
                ),
            )

    def apply_online_evidence(
        self,
        ftc_id: str,
        *,
        event_key: str,
        evidence_type: str,
        correct: bool | None = None,
        return_pct: float | None = None,
        realized_pnl: float | None = None,
        fees: float | None = None,
    ) -> bool:
        """Apply one idempotent online evidence event atomically.

        ``direction_h`` is an auditable hit rate only.  ``direction_s/ess`` and
        execution H/S/ESS remain untouched until a separate scoring rule is
        approved; synthetic backtest ESS is never reused for online evidence.
        """
        key = str(event_key or "").strip()
        candidate_id = str(ftc_id or "").strip()
        if not key or not candidate_id:
            raise ValueError("ftc_id and event_key are required")
        if evidence_type not in {"direction", "execution"}:
            raise ValueError(f"unsupported evidence_type: {evidence_type}")
        payload = {
            "correct": correct,
            "return_pct": return_pct,
            "realized_pnl": realized_pnl,
            "fees": fees,
        }
        with self._transaction() as conn:
            existing = conn.execute(
                "SELECT 1 FROM ftc_online_events WHERE event_key=?", (key,)
            ).fetchone()
            if existing is not None:
                return False
            row = conn.execute(
                "SELECT definition_json FROM ftc_candidates WHERE ftc_id=?",
                (candidate_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown FTC: {candidate_id}")
            definition = json.loads(row["definition_json"])
            now = _now()
            if evidence_type == "direction":
                n = int(definition.get("n_live_direction") or 0) + 1
                hits = int(definition.get("direction_hits") or 0) + int(bool(correct))
                definition["n_live_direction"] = n
                definition["direction_hits"] = hits
                definition["direction_h"] = hits / n
                definition["direction_updated_at"] = now
            else:
                definition["n_live_execution"] = int(definition.get("n_live_execution") or 0) + 1
                definition["live_execution_pnl"] = float(
                    definition.get("live_execution_pnl") or 0.0
                ) + float(realized_pnl or 0.0)
                definition["live_execution_fees"] = float(
                    definition.get("live_execution_fees") or 0.0
                ) + float(fees or 0.0)
                definition["execution_updated_at"] = now
            online_n = int(definition.get("n_live_direction") or 0) + int(
                definition.get("n_live_execution") or 0
            )
            definition["evidence_status"] = "ready" if online_n else "insufficient"
            definition["observation_eligible"] = bool(
                definition.get("source") in {"ripple", "reflection", "mutation", "exploration"}
                and online_n == 0
            )
            definition["state_updated_at"] = now
            conn.execute(
                """
                UPDATE ftc_candidates SET definition_json=?,ess=?,
                    n_backtest=?,n_live_direction=?,n_live_execution=?,updated_at=?
                WHERE ftc_id=?
                """,
                (
                    _json(definition),
                    definition.get("ess"),
                    int(definition.get("n_backtest") or 0),
                    int(definition.get("n_live_direction") or 0),
                    int(definition.get("n_live_execution") or 0),
                    now,
                    candidate_id,
                ),
            )
            conn.execute(
                "INSERT INTO ftc_online_events(event_key,ftc_id,evidence_type,"
                "payload_json,created_at) VALUES(?,?,?,?,?)",
                (key, candidate_id, evidence_type, _json(payload), now),
            )
        return True

    def load_ftc_record(self, ftc_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT definition_json FROM ftc_candidates WHERE ftc_id=?",
                (str(ftc_id),),
            ).fetchone()
            return json.loads(row["definition_json"]) if row is not None else None

    def load_ftc_records(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT definition_json FROM ftc_candidates ORDER BY ftc_id"
            ).fetchall()
        return [json.loads(row["definition_json"]) for row in rows]

    def list_ftc_ids(self) -> list[str]:
        with self._connection() as conn:
            rows = conn.execute("SELECT ftc_id FROM ftc_candidates ORDER BY ftc_id").fetchall()
        return [str(row["ftc_id"]) for row in rows]

    # ─── simple atomic meta values (gmax etc.) ───────────────────────────

    def get_meta(self, key: str, default: Any = None) -> Any:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT value_json FROM ftc_meta WHERE key=?", (str(key),)
            ).fetchone()
        return json.loads(row["value_json"]) if row else default

    def set_meta(self, key: str, value: Any) -> None:
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO ftc_meta(key,value_json,updated_at) VALUES(?,?,?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json=excluded.value_json,
                    updated_at=excluded.updated_at
                """,
                (str(key), _json(value), _now()),
            )

    # ─── epsilon state and idempotent events ─────────────────────────────

    def initialize_epsilon(self, value: float) -> bool:
        """Set the initial epsilon once; later restarts always reload it."""
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT value_json FROM ftc_meta WHERE key='epsilon_initialized'"
            ).fetchone()
            if row is not None and json.loads(row["value_json"]):
                return False
            conn.execute(
                "UPDATE ftc_epsilon_state SET epsilon=?,updated_at=? WHERE singleton_id=1",
                (float(value), _now()),
            )
            conn.execute(
                "INSERT OR REPLACE INTO ftc_meta(key,value_json,updated_at) "
                "VALUES('epsilon_initialized','true',?)",
                (_now(),),
            )
            return True

    def load_epsilon_state(self) -> dict[str, Any]:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT epsilon,trade_stagnation_count,ess_stagnation_count,"
                "prev_max_ess FROM ftc_epsilon_state WHERE singleton_id=1"
            ).fetchone()
        if row is None:
            return dict(DEFAULT_EPSILON_STATE)
        return {
            "epsilon": float(row["epsilon"]),
            "trade_stagnation_count": int(row["trade_stagnation_count"]),
            "ess_stagnation_count": int(row["ess_stagnation_count"]),
            "prev_max_ess": float(row["prev_max_ess"]),
        }

    def apply_epsilon_event(
        self,
        *,
        event_key: Optional[str],
        event_type: str,
        payload: dict[str, Any],
        mutate: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, Any], bool]:
        """Apply ``mutate`` once per event key under a write lock.

        Returns ``(state, result, duplicate)``.  ``mutate`` must be a pure
        function of the supplied latest state and must clamp epsilon itself.
        """
        key = str(event_key).strip() if event_key is not None else ""
        if event_key is not None and not key:
            raise ValueError("event_key must be non-empty when supplied")

        with self._transaction() as conn:
            if key:
                existing = conn.execute(
                    "SELECT result_json FROM ftc_epsilon_events WHERE event_key=?",
                    (key,),
                ).fetchone()
                if existing is not None:
                    state = self._load_epsilon_in_tx(conn)
                    result = json.loads(existing["result_json"])
                    return state, result, True

            conn.execute(
                """
                INSERT OR IGNORE INTO ftc_epsilon_state(
                    singleton_id,epsilon,trade_stagnation_count,
                    ess_stagnation_count,prev_max_ess,updated_at
                ) VALUES(1,?,?,?,?,?)
                """,
                (
                    DEFAULT_EPSILON_STATE["epsilon"],
                    DEFAULT_EPSILON_STATE["trade_stagnation_count"],
                    DEFAULT_EPSILON_STATE["ess_stagnation_count"],
                    DEFAULT_EPSILON_STATE["prev_max_ess"],
                    _now(),
                ),
            )
            state = self._load_epsilon_in_tx(conn)
            result = mutate(state)
            conn.execute(
                """
                UPDATE ftc_epsilon_state SET
                    epsilon=?,trade_stagnation_count=?,ess_stagnation_count=?,
                    prev_max_ess=?,updated_at=?
                WHERE singleton_id=1
                """,
                (
                    float(state["epsilon"]),
                    int(state["trade_stagnation_count"]),
                    int(state["ess_stagnation_count"]),
                    float(state["prev_max_ess"]),
                    _now(),
                ),
            )
            if key:
                conn.execute(
                    """
                    INSERT INTO ftc_epsilon_events(
                        event_key,event_type,payload_json,result_json,created_at
                    ) VALUES(?,?,?,?,?)
                    """,
                    (key, event_type, _json(payload), _json(result), _now()),
                )
            return state, result, False

    @staticmethod
    def _load_epsilon_in_tx(conn: sqlite3.Connection) -> dict[str, Any]:
        row = conn.execute(
            "SELECT epsilon,trade_stagnation_count,ess_stagnation_count,"
            "prev_max_ess FROM ftc_epsilon_state WHERE singleton_id=1"
        ).fetchone()
        if row is None:
            return dict(DEFAULT_EPSILON_STATE)
        return {
            "epsilon": float(row["epsilon"]),
            "trade_stagnation_count": int(row["trade_stagnation_count"]),
            "ess_stagnation_count": int(row["ess_stagnation_count"]),
            "prev_max_ess": float(row["prev_max_ess"]),
        }

    # ─── track transition audit ─────────────────────────────────────────

    def record_track_transition(
        self,
        ftc: Any,
        *,
        from_track: str,
        to_track: str,
        reason: str,
        ess_before: Optional[float],
        rule_version: str = "ftc-promote-legacy-v1",
    ) -> dict[str, Any]:
        """Atomically merge a track change and audit the latest evidence counts."""
        now = _now()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT definition_json FROM ftc_candidates WHERE ftc_id=?",
                (ftc.ftc_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown FTC: {ftc.ftc_id}")
            definition = json.loads(row["definition_json"])
            # Lifecycle ESS means online execution ESS.  Never substitute the
            # synthetic backtest ESS stored in ``ess``.
            latest_ess_before = definition.get("execution_ess")
            if latest_ess_before is None:
                latest_ess_before = ess_before
            definition.update(
                {
                    "track": str(to_track),
                    "track_reason": str(reason),
                    "rule_version": rule_version,
                    "state_updated_at": now,
                }
            )
            conn.execute(
                """
                UPDATE ftc_candidates SET
                    definition_json=?,track=?,ess=?,n_backtest=?,
                    n_live_direction=?,n_live_execution=?,updated_at=?
                WHERE ftc_id=?
                """,
                (
                    _json(definition),
                    str(to_track),
                    definition.get("ess"),
                    int(definition.get("n_backtest") or 0),
                    int(definition.get("n_live_direction") or 0),
                    int(definition.get("n_live_execution") or 0),
                    now,
                    ftc.ftc_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO ftc_track_transitions(
                    ftc_id,from_track,to_track,reason,ess_before,ess_after,
                    n_backtest,n_live_direction,n_live_execution,
                    rule_version,created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    ftc.ftc_id,
                    str(from_track),
                    str(to_track),
                    str(reason),
                    latest_ess_before,
                    definition.get("ess"),
                    int(definition.get("n_backtest") or 0),
                    int(definition.get("n_live_direction") or 0),
                    int(definition.get("n_live_execution") or 0),
                    rule_version,
                    now,
                ),
            )
            conn.execute(
                "UPDATE ftc_track_transitions SET ess_after=? WHERE id=last_insert_rowid()",
                (latest_ess_before,),
            )
            return dict(definition)

    def record_lifecycle_decision(
        self,
        ftc: Any,
        *,
        reason: str,
        rule_version: str,
        to_track: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        definition = ftc.to_dict() if hasattr(ftc, "to_dict") else dict(ftc)
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO ftc_lifecycle_decisions(
                    ftc_id,from_track,to_track,reason,rule_version,ess_before,
                    n_backtest,n_live_direction,n_live_execution,
                    details_json,created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    str(definition.get("ftc_id")),
                    str(definition.get("track") or ""),
                    str(to_track) if to_track else None,
                    str(reason),
                    str(rule_version),
                    definition.get("execution_ess"),
                    int(definition.get("n_backtest") or 0),
                    int(definition.get("n_live_direction") or 0),
                    int(definition.get("n_live_execution") or 0),
                    _json(details or {}),
                    _now(),
                ),
            )

    def list_lifecycle_decisions(
        self, ftc_id: Optional[str] = None, *, limit: int = 500
    ) -> list[dict[str, Any]]:
        with self._connection() as conn:
            if ftc_id is None:
                rows = conn.execute(
                    "SELECT * FROM ftc_lifecycle_decisions ORDER BY id DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM ftc_lifecycle_decisions WHERE ftc_id=? "
                    "ORDER BY id DESC LIMIT ?",
                    (str(ftc_id), max(1, int(limit))),
                ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["details"] = json.loads(item.pop("details_json") or "{}")
            result.append(item)
        return list(reversed(result))

    def list_track_transitions(self, ftc_id: Optional[str] = None) -> list[dict[str, Any]]:
        with self._connection() as conn:
            if ftc_id is None:
                rows = conn.execute("SELECT * FROM ftc_track_transitions ORDER BY id").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM ftc_track_transitions WHERE ftc_id=? ORDER BY id",
                    (str(ftc_id),),
                ).fetchall()
        return [dict(row) for row in rows]

    # ─── unmappable legacy random ids ────────────────────────────────────

    def mark_legacy_unmapped(self, ftc_id: str, *, reason: str) -> None:
        value = str(ftc_id or "").strip()
        if not value:
            raise ValueError("ftc_id is required")
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO ftc_legacy_unmapped(ftc_id,reason,created_at)
                VALUES(?,?,?)
                ON CONFLICT(ftc_id) DO NOTHING
                """,
                (value, str(reason), _now()),
            )

    def list_legacy_unmapped(self) -> list[dict[str, str]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT ftc_id,reason FROM ftc_legacy_unmapped ORDER BY ftc_id"
            ).fetchall()
        return [{"ftc_id": str(row["ftc_id"]), "reason": str(row["reason"])} for row in rows]
