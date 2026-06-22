from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


SCHEMA_VERSION = 1

SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS schema_meta (
      key TEXT PRIMARY KEY,
      value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS snapshots (
      id TEXT PRIMARY KEY,
      created_at TEXT NOT NULL,
      source TEXT NOT NULL,
      property_id TEXT,
      listing_id TEXT,
      currency TEXT,
      payload_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS date_price_history (
      id TEXT PRIMARY KEY,
      snapshot_id TEXT NOT NULL REFERENCES snapshots(id),
      stay_date TEXT NOT NULL,
      source TEXT NOT NULL,
      currency TEXT,
      recommended_price_cents INTEGER,
      final_price_cents INTEGER,
      local_min_cents INTEGER,
      target_cents INTEGER,
      local_max_cents INTEGER,
      confidence REAL,
      reason TEXT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_date_price_history_stay_date
      ON date_price_history(stay_date)
    """,
    """
    CREATE TABLE IF NOT EXISTS plans (
      id TEXT PRIMARY KEY,
      created_at TEXT NOT NULL,
      status TEXT NOT NULL,
      plan_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_events (
      id TEXT PRIMARY KEY,
      created_at TEXT NOT NULL,
      event_type TEXT NOT NULL,
      subject_id TEXT,
      event_json TEXT NOT NULL
    )
    """,
)


@dataclass(frozen=True)
class SnapshotRecord:
    id: str
    created_at: str
    source: str
    property_id: str | None
    listing_id: str | None
    currency: str | None
    payload: dict[str, Any]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def initialize(connection: sqlite3.Connection) -> None:
    with connection:
        for statement in SCHEMA_STATEMENTS:
            connection.execute(statement)
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, ?)",
            ("schema_version", str(SCHEMA_VERSION)),
        )


def make_snapshot(
    *,
    source: str,
    payload: dict[str, Any],
    property_id: str | None = None,
    listing_id: str | None = None,
    currency: str | None = None,
    created_at: str | None = None,
    snapshot_id: str | None = None,
) -> SnapshotRecord:
    if not source:
        raise ValueError("source is required")
    return SnapshotRecord(
        id=snapshot_id or str(uuid4()),
        created_at=created_at or utc_now_iso(),
        source=source,
        property_id=property_id,
        listing_id=listing_id,
        currency=currency,
        payload=payload,
    )


def insert_snapshot(connection: sqlite3.Connection, snapshot: SnapshotRecord) -> None:
    with connection:
        connection.execute(
            """
            INSERT INTO snapshots (
              id, created_at, source, property_id, listing_id, currency, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot.id,
                snapshot.created_at,
                snapshot.source,
                snapshot.property_id,
                snapshot.listing_id,
                snapshot.currency,
                json.dumps(snapshot.payload, sort_keys=True),
            ),
        )


def list_snapshots(connection: sqlite3.Connection) -> list[SnapshotRecord]:
    rows = connection.execute(
        """
        SELECT id, created_at, source, property_id, listing_id, currency, payload_json
        FROM snapshots
        ORDER BY created_at, id
        """
    ).fetchall()
    return [_snapshot_from_row(row) for row in rows]


def snapshot_to_envelope(snapshot: SnapshotRecord) -> dict[str, Any]:
    envelope = asdict(snapshot)
    envelope["schema_version"] = SCHEMA_VERSION
    return envelope


def _snapshot_from_row(row: sqlite3.Row) -> SnapshotRecord:
    return SnapshotRecord(
        id=row["id"],
        created_at=row["created_at"],
        source=row["source"],
        property_id=row["property_id"],
        listing_id=row["listing_id"],
        currency=row["currency"],
        payload=json.loads(row["payload_json"]),
    )
