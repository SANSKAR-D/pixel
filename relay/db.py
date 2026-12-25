"""SQLite (Postgres-ready schema) persistence for Pixel Relay (P6-01..P6-06)."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal

DeviceRole = Literal["phone", "host"]
JobStatus = Literal["queued", "delivered", "running", "done", "failed", "expired"]

VALID_JOB_TRANSITIONS: dict[str, set[str]] = {
    "queued": {"delivered", "running", "done", "failed", "expired"},
    "delivered": {"running", "done", "failed", "expired"},
    "running": {"done", "failed", "expired"},
    "done": set(),
    "failed": set(),
    "expired": set(),
}

_SQLITE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pairing_codes (
    code TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    expires_at REAL NOT NULL,
    used INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    device_name TEXT NOT NULL,
    role TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    last_seen REAL
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    audio_ref TEXT,
    photo_ref TEXT,
    status TEXT NOT NULL,
    result TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs (status, created_at);

CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    target_role TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS blobs (
    blob_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    path TEXT NOT NULL,
    acked INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
"""


_POSTGRES_SCHEMA_SQL = _SQLITE_SCHEMA_SQL.replace(
    "event_id INTEGER PRIMARY KEY AUTOINCREMENT",
    "event_id BIGSERIAL PRIMARY KEY",
)


def _is_postgres_url(db_url: str) -> bool:
    return db_url.startswith(("postgres://", "postgresql://"))


def _sqlite_path_from_url(db_url: str) -> str:
    if db_url == "sqlite:///:memory:":
        return ":memory:"
    if db_url.startswith("sqlite:///"):
        raw = db_url[len("sqlite:///") :]
        path = Path(raw)
        path.parent.mkdir(parents=True, exist_ok=True)
        return str(path)
    raise ValueError(f"Unsupported RELAY_DB_URL: {db_url!r}")


class RelayStore:
    """Thread-safe SQLite / Postgres store for pairing, devices, jobs, events, and blobs."""

    def __init__(self, db_url: str, blob_dir: str, *, pg_module: Any = None) -> None:
        self.db_url = db_url
        self.blob_dir = Path(blob_dir)
        self.blob_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._is_postgres = _is_postgres_url(db_url)

        if self._is_postgres:
            if pg_module is None:
                try:
                    import psycopg
                    from psycopg.rows import dict_row
                except ImportError as exc:
                    raise RuntimeError(
                        "psycopg is required for Postgres RELAY_DB_URL. "
                        "Install psycopg[binary]>=3.2.0."
                    ) from exc
                self._conn = psycopg.connect(db_url, row_factory=dict_row, autocommit=False)
            else:
                self._conn = pg_module.connect(db_url)
            with self._lock:
                for stmt in _POSTGRES_SCHEMA_SQL.split(";"):
                    s = stmt.strip()
                    if s:
                        self._conn.execute(s)
                self._conn.commit()
        else:
            self._conn = sqlite3.connect(_sqlite_path_from_url(db_url), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            with self._lock:
                self._conn.executescript(_SQLITE_SCHEMA_SQL)
                self._conn.commit()

    def _exec(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        query = sql.replace("?", "%s") if self._is_postgres else sql
        return self._conn.execute(query, params)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- Pairing & Devices (P6-02) -------------------------------------------------

    def create_pairing_code(
        self,
        *,
        code: str,
        role: DeviceRole,
        ttl_seconds: int,
    ) -> dict[str, Any]:
        now = time.time()
        expires_at = now + max(1, ttl_seconds)
        with self._lock:
            self._exec(
                "INSERT INTO pairing_codes (code, role, expires_at, used) VALUES (?, ?, ?, 0)",
                (code, role, expires_at),
            )
            self._conn.commit()
        return {"code": code, "role": role, "expires_at": expires_at}

    def confirm_pairing(
        self,
        *,
        code: str,
        device_name: str,
        key_hash: str,
        device_id: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        dev_id = device_id or f"dev-{uuid.uuid4().hex[:12]}"
        with self._lock:
            row = self._exec(
                "SELECT code, role, expires_at, used FROM pairing_codes WHERE code = ?",
                (code.strip().upper(),),
            ).fetchone()
            if row is None:
                raise ValueError("Invalid pairing code")
            if int(row["used"]) != 0:
                raise ValueError("Pairing code already used")
            if float(row["expires_at"]) < now:
                raise ValueError("Pairing code expired")

            self._exec(
                "UPDATE pairing_codes SET used = 1 WHERE code = ?",
                (row["code"],),
            )
            self._exec(
                """
                INSERT INTO devices (device_id, device_name, role, key_hash, revoked, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (dev_id, device_name, row["role"], key_hash, now),
            )
            self._conn.commit()
        return {
            "device_id": dev_id,
            "device_name": device_name,
            "role": str(row["role"]),
            "created_at": now,
        }

    def register_device_direct(
        self,
        *,
        device_id: str,
        device_name: str,
        role: DeviceRole,
        key_hash: str,
    ) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._exec(
                """
                INSERT INTO devices
                    (device_id, device_name, role, key_hash, revoked, created_at, last_seen)
                VALUES (?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT (device_id) DO UPDATE SET
                    device_name = excluded.device_name,
                    role = excluded.role,
                    key_hash = excluded.key_hash,
                    revoked = 0,
                    created_at = excluded.created_at,
                    last_seen = excluded.last_seen
                """,
                (device_id, device_name, role, key_hash, now, None),
            )
            self._conn.commit()
        return {"device_id": device_id, "device_name": device_name, "role": role}

    def get_device(self, device_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._exec(
                "SELECT * FROM devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def revoke_device(self, device_id: str) -> bool:
        with self._lock:
            cur = self._exec(
                "UPDATE devices SET revoked = 1 WHERE device_id = ?",
                (device_id,),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def touch_device(self, device_id: str, *, now: float | None = None) -> None:
        ts = time.time() if now is None else now
        with self._lock:
            self._exec(
                "UPDATE devices SET last_seen = ? WHERE device_id = ?",
                (ts, device_id),
            )
            self._conn.commit()

    def get_latest_host_last_seen(self) -> float | None:
        with self._lock:
            row = self._exec(
                "SELECT MAX(last_seen) AS last_seen "
                "FROM devices WHERE role = 'host' AND revoked = 0"
            ).fetchone()
        if row is None or row["last_seen"] is None:
            return None
        return float(row["last_seen"])

    # -- Jobs & State Machine (P6-03) ----------------------------------------------

    def create_job(
        self,
        *,
        device_id: str,
        text: str = "",
        audio_ref: str | None = None,
        photo_ref: str | None = None,
        job_id: str | None = None,
        ttl_seconds: int = 86400,
    ) -> tuple[dict[str, Any], bool]:
        """Insert a queued job idempotently; returns `(job_dict, created_new)`."""
        jid = job_id or f"job-{uuid.uuid4().hex}"
        now = time.time()
        expires_at = now + max(1, ttl_seconds)
        with self._lock:
            existing = self._exec(
                "SELECT * FROM jobs WHERE job_id = ?",
                (jid,),
            ).fetchone()
            if existing is not None:
                return dict(existing), False

            self._exec(
                """
                INSERT INTO jobs (
                    job_id, device_id, text, audio_ref, photo_ref,
                    status, result, error, created_at, updated_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, 'queued', NULL, NULL, ?, ?, ?)
                """,
                (jid, device_id, text, audio_ref, photo_ref, now, now, expires_at),
            )
            self._conn.commit()
            row = self._exec("SELECT * FROM jobs WHERE job_id = ?", (jid,)).fetchone()
        assert row is not None
        return dict(row), True

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._exec("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row is not None else None

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            cur = self._exec("DELETE FROM jobs WHERE job_id = ?", (job_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def clear_jobs(self, statuses: tuple[str, ...] = ("queued", "delivered", "running")) -> int:
        if not statuses:
            return 0
        placeholders = ", ".join("?" for _ in statuses)
        with self._lock:
            cur = self._exec(
                f"DELETE FROM jobs WHERE status IN ({placeholders})",
                tuple(statuses),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def list_jobs(self, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            if status is not None:
                rows = self._exec(
                    "SELECT * FROM jobs WHERE status = ? ORDER BY created_at ASC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = self._exec(
                    "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def transition_job(
        self,
        job_id: str,
        new_status: JobStatus,
        *,
        result: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            row = self._exec("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(f"Job not found: {job_id}")
            cur_status = str(row["status"])
            if cur_status == new_status:
                return dict(row)
            if new_status not in VALID_JOB_TRANSITIONS.get(cur_status, set()):
                raise ValueError(f"Invalid job transition: {cur_status} -> {new_status}")

            self._exec(
                """
                UPDATE jobs
                SET status = ?,
                    result = COALESCE(?, result),
                    error = COALESCE(?, error),
                    updated_at = ?
                WHERE job_id = ?
                """,
                (new_status, result, error, now, job_id),
            )
            self._conn.commit()
            updated = self._exec(
                "SELECT * FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        assert updated is not None
        return dict(updated)

    # -- Event Log (P6-05) ---------------------------------------------------------

    def append_event(
        self,
        *,
        target_role: DeviceRole | Literal["all"],
        event_type: str,
        payload: dict[str, Any],
        job_id: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        payload_json = json.dumps(payload)
        with self._lock:
            row = self._exec(
                """
                INSERT INTO events (job_id, target_role, event_type, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                RETURNING event_id
                """,
                (job_id, target_role, event_type, payload_json, now),
            ).fetchone()
            self._conn.commit()
            event_id = int(row["event_id"]) if row is not None else 0
        return {
            "event_id": event_id,
            "job_id": job_id,
            "target_role": target_role,
            "event_type": event_type,
            "payload": payload,
            "created_at": now,
        }

    def list_events(
        self,
        *,
        since_id: int = 0,
        target_role: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if target_role is not None:
                rows = self._exec(
                    """
                    SELECT * FROM events
                    WHERE event_id > ? AND (target_role = ? OR target_role = 'all')
                    ORDER BY event_id ASC
                    LIMIT ?
                    """,
                    (since_id, target_role, limit),
                ).fetchall()
            else:
                rows = self._exec(
                    "SELECT * FROM events WHERE event_id > ? ORDER BY event_id ASC LIMIT ?",
                    (since_id, limit),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "event_id": int(r["event_id"]),
                    "job_id": r["job_id"],
                    "target_role": r["target_role"],
                    "event_type": r["event_type"],
                    "payload": json.loads(r["payload_json"]),
                    "created_at": float(r["created_at"]),
                }
            )
        return out

    # -- Blobs & TTL Sweeper (P6-03, P6-06) ----------------------------------------

    def save_blob(
        self,
        *,
        device_id: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        ttl_seconds: int = 3600,
    ) -> dict[str, Any]:
        blob_id = f"blob-{secrets.token_hex(12)}"
        dest = self.blob_dir / blob_id
        dest.write_bytes(data)
        now = time.time()
        expires_at = now + max(1, ttl_seconds)
        with self._lock:
            self._exec(
                """
                INSERT INTO blobs (
                    blob_id, device_id, content_type, size_bytes,
                    path, acked, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (blob_id, device_id, content_type, len(data), str(dest), now, expires_at),
            )
            self._conn.commit()
        return {
            "blob_id": blob_id,
            "content_type": content_type,
            "size_bytes": len(data),
            "expires_at": expires_at,
        }

    def get_blob(self, blob_id: str) -> tuple[dict[str, Any], bytes] | None:
        now = time.time()
        with self._lock:
            row = self._exec(
                "SELECT * FROM blobs WHERE blob_id = ? AND acked = 0",
                (blob_id,),
            ).fetchone()
        if row is None or float(row["expires_at"]) < now:
            return None
        p = Path(str(row["path"]))
        if not p.exists():
            return None
        return dict(row), p.read_bytes()

    def ack_blob(self, blob_id: str) -> bool:
        with self._lock:
            row = self._exec(
                "SELECT path FROM blobs WHERE blob_id = ?",
                (blob_id,),
            ).fetchone()
            if row is None:
                return False
            Path(str(row["path"])).unlink(missing_ok=True)
            self._exec("DELETE FROM blobs WHERE blob_id = ?", (blob_id,))
            self._conn.commit()
            return True

    def sweep_expired(self, *, now: float | None = None) -> dict[str, int]:
        """Expire stale jobs and delete expired/acked blobs."""
        ts = time.time() if now is None else now
        expired_jobs = 0
        deleted_blobs = 0
        with self._lock:
            stale_jobs = self._exec(
                """
                SELECT job_id FROM jobs
                WHERE status IN ('queued', 'delivered', 'running') AND expires_at < ?
                """,
                (ts,),
            ).fetchall()
            for r in stale_jobs:
                jid = str(r["job_id"])
                self._exec(
                    "UPDATE jobs SET status = 'expired', updated_at = ? WHERE job_id = ?",
                    (ts, jid),
                )
                expired_jobs += 1

            stale_blobs = self._exec(
                "SELECT blob_id, path FROM blobs WHERE acked = 1 OR expires_at < ?",
                (ts,),
            ).fetchall()
            for b in stale_blobs:
                Path(str(b["path"])).unlink(missing_ok=True)
                self._exec("DELETE FROM blobs WHERE blob_id = ?", (b["blob_id"],))
                deleted_blobs += 1

            self._exec("DELETE FROM pairing_codes WHERE expires_at < ?", (ts,))
            self._conn.commit()

        for r in stale_jobs:
            jid = str(r["job_id"])
            self.append_event(
                target_role="phone",
                event_type="job_expired",
                payload={"job_id": jid, "status": "expired"},
                job_id=jid,
            )

        return {"expired_jobs": expired_jobs, "deleted_blobs": deleted_blobs}
