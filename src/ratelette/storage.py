from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from ratelette.comparison import CurrentPrice
from ratelette.ranges import parse_date, parse_datetime, parse_money


SCHEMA_VERSION = 2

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
    CREATE TABLE IF NOT EXISTS current_price_history (
      id TEXT PRIMARY KEY,
      listing_id TEXT NOT NULL,
      stay_date TEXT NOT NULL,
      currency TEXT NOT NULL,
      price_cents INTEGER NOT NULL,
      source TEXT NOT NULL,
      evidence_ref TEXT,
      observed_at TEXT NOT NULL,
      plan_id TEXT,
      created_at TEXT NOT NULL,
      metadata_json TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_current_price_history_lookup
      ON current_price_history(listing_id, stay_date, observed_at)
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


@dataclass(frozen=True)
class PriceHistoryRecord:
    id: str
    listing_id: str
    stay_date: Any
    currency: str
    price: Decimal
    source: str
    observed_at: Any
    plan_id: str | None = None
    evidence_ref: str | None = None
    created_at: Any | None = None
    metadata: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "listing_id", self.listing_id.strip())
        if not self.listing_id:
            raise ValueError("listing_id is required")
        object.__setattr__(self, "stay_date", parse_date(self.stay_date, "stay_date"))
        object.__setattr__(self, "currency", str(self.currency).strip().upper())
        if not self.currency:
            raise ValueError("currency is required")
        object.__setattr__(self, "price", parse_money(self.price, "price"))
        object.__setattr__(self, "source", self.source.strip())
        if not self.source:
            raise ValueError("source is required")
        object.__setattr__(self, "observed_at", parse_datetime(self.observed_at, "observed_at"))
        created_at = self.created_at or utc_now_iso()
        object.__setattr__(self, "created_at", parse_datetime(created_at, "created_at"))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "listing_id": self.listing_id,
            "stay_date": self.stay_date.isoformat(),
            "currency": self.currency,
            "price": str(self.price),
            "source": self.source,
            "evidence_ref": self.evidence_ref,
            "observed_at": self.observed_at.isoformat(),
            "plan_id": self.plan_id,
            "created_at": self.created_at.isoformat(),
            "metadata": self.metadata,
        }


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


def make_price_history_record(
    *,
    listing_id: str,
    stay_date: Any,
    currency: str,
    price: Any,
    source: str,
    observed_at: Any,
    plan_id: str | None = None,
    evidence_ref: str | None = None,
    metadata: dict[str, Any] | None = None,
    created_at: Any | None = None,
    history_id: str | None = None,
) -> PriceHistoryRecord:
    return PriceHistoryRecord(
        id=history_id or str(uuid4()),
        listing_id=listing_id,
        stay_date=stay_date,
        currency=currency,
        price=parse_money(price, "price"),
        source=source,
        observed_at=observed_at,
        plan_id=plan_id,
        evidence_ref=evidence_ref,
        created_at=created_at,
        metadata=metadata,
    )


def price_history_from_current_price(
    current: CurrentPrice,
    *,
    plan_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    created_at: Any | None = None,
    history_id: str | None = None,
) -> PriceHistoryRecord:
    return make_price_history_record(
        listing_id=current.listing_id,
        stay_date=current.stay_date,
        currency=current.currency,
        price=current.price,
        source=current.source,
        evidence_ref=current.evidence_ref,
        observed_at=current.observed_at,
        plan_id=plan_id,
        metadata=metadata,
        created_at=created_at,
        history_id=history_id,
    )


def price_history_from_mapping(payload: dict[str, Any]) -> PriceHistoryRecord:
    return make_price_history_record(
        history_id=str(payload.get("id") or uuid4()),
        listing_id=str(payload.get("listing_id") or ""),
        stay_date=payload.get("stay_date") or payload.get("date") or "",
        currency=str(payload.get("currency") or ""),
        price=payload.get("price"),
        source=str(payload.get("source") or ""),
        observed_at=payload.get("observed_at") or "",
        plan_id=optional_text(payload.get("plan_id")),
        evidence_ref=optional_text(payload.get("evidence_ref")),
        created_at=payload.get("created_at"),
        metadata=payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {},
    )


def append_price_history(connection: sqlite3.Connection, record: PriceHistoryRecord) -> None:
    with connection:
        connection.execute(
            """
            INSERT INTO current_price_history (
              id, listing_id, stay_date, currency, price_cents, source, evidence_ref,
              observed_at, plan_id, created_at, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.id,
                record.listing_id,
                record.stay_date.isoformat(),
                record.currency,
                money_to_cents(record.price),
                record.source,
                record.evidence_ref,
                record.observed_at.isoformat(),
                record.plan_id,
                record.created_at.isoformat(),
                json.dumps(record.metadata, sort_keys=True),
            ),
        )


def append_current_prices(
    connection: sqlite3.Connection,
    current_prices: list[CurrentPrice],
    *,
    plan_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> list[PriceHistoryRecord]:
    records = [
        price_history_from_current_price(current, plan_id=plan_id, metadata=metadata)
        for current in current_prices
    ]
    for record in records:
        append_price_history(connection, record)
    return records


def list_price_history(
    connection: sqlite3.Connection,
    *,
    listing_id: str | None = None,
    stay_date: Any | None = None,
) -> list[PriceHistoryRecord]:
    clauses: list[str] = []
    parameters: list[Any] = []
    if listing_id is not None:
        clauses.append("listing_id = ?")
        parameters.append(listing_id)
    if stay_date is not None:
        clauses.append("stay_date = ?")
        parameters.append(parse_date(stay_date, "stay_date").isoformat())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = connection.execute(
        f"""
        SELECT id, listing_id, stay_date, currency, price_cents, source, evidence_ref,
               observed_at, plan_id, created_at, metadata_json
        FROM current_price_history
        {where}
        ORDER BY observed_at, created_at, id
        """,
        parameters,
    ).fetchall()
    return [_price_history_from_row(row) for row in rows]


def latest_price_history(
    connection: sqlite3.Connection,
    *,
    listing_id: str,
    stay_date: Any,
    observed_before: Any | None = None,
) -> PriceHistoryRecord | None:
    target_date = parse_date(stay_date, "stay_date").isoformat()
    clauses = ["listing_id = ?", "stay_date = ?"]
    parameters: list[Any] = [listing_id, target_date]
    if observed_before is not None:
        clauses.append("observed_at < ?")
        parameters.append(parse_datetime(observed_before, "observed_before").isoformat())
    row = connection.execute(
        f"""
        SELECT id, listing_id, stay_date, currency, price_cents, source, evidence_ref,
               observed_at, plan_id, created_at, metadata_json
        FROM current_price_history
        WHERE {' AND '.join(clauses)}
        ORDER BY observed_at DESC, created_at DESC, id DESC
        LIMIT 1
        """,
        parameters,
    ).fetchone()
    return _price_history_from_row(row) if row else None


def append_price_history_jsonl(path: str | Path, record: PriceHistoryRecord) -> Path:
    output_path = Path(path).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record.as_dict(), sort_keys=True) + "\n")
    return output_path


def load_price_history_jsonl(path: str | Path) -> list[PriceHistoryRecord]:
    source_path = Path(path).expanduser().resolve()
    records: list[PriceHistoryRecord] = []
    for line_number, line in enumerate(source_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{source_path}: line {line_number}: invalid JSON: {exc.msg}") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"{source_path}: line {line_number}: record must be an object")
        records.append(price_history_from_mapping(payload))
    return records


def latest_price_history_from_records(
    records: list[PriceHistoryRecord],
    *,
    listing_id: str,
    stay_date: Any,
    observed_before: Any | None = None,
) -> PriceHistoryRecord | None:
    target_date = parse_date(stay_date, "stay_date")
    cutoff = parse_datetime(observed_before, "observed_before") if observed_before is not None else None
    candidates = [
        record
        for record in records
        if record.listing_id == listing_id
        and record.stay_date == target_date
        and (cutoff is None or record.observed_at < cutoff)
    ]
    if not candidates:
        return None
    return sorted(candidates, key=lambda item: (item.observed_at, item.created_at, item.id))[-1]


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


def _price_history_from_row(row: sqlite3.Row) -> PriceHistoryRecord:
    return PriceHistoryRecord(
        id=row["id"],
        listing_id=row["listing_id"],
        stay_date=row["stay_date"],
        currency=row["currency"],
        price=cents_to_money(row["price_cents"]),
        source=row["source"],
        evidence_ref=row["evidence_ref"],
        observed_at=row["observed_at"],
        plan_id=row["plan_id"],
        created_at=row["created_at"],
        metadata=json.loads(row["metadata_json"]),
    )


def money_to_cents(value: Decimal) -> int:
    return int((parse_money(value, "price") * Decimal("100")).to_integral_exact())


def cents_to_money(value: int) -> Decimal:
    return (Decimal(value) / Decimal("100")).quantize(Decimal("0.01"))


def optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
