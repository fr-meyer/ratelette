from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from ratelette.ranges import parse_datetime


APPROVAL_LEDGER_SCHEMA = "ratelette.approval_ledger/v1"
APPROVAL_DECISIONS = frozenset({"approved", "rejected", "needs-changes"})


@dataclass(frozen=True)
class ApprovalLedgerEntry:
    plan_id: str
    plan_hash: str
    approver: str
    decision: str
    decided_at: datetime
    evidence_refs: list[str]
    note: str | None = None

    def __post_init__(self) -> None:
        if not self.plan_id.strip():
            raise ValueError("plan_id is required")
        if not self.plan_hash.strip():
            raise ValueError("plan_hash is required")
        if not self.approver.strip():
            raise ValueError("approver is required")
        if self.decision not in APPROVAL_DECISIONS:
            raise ValueError("decision must be approved, rejected, or needs-changes")
        object.__setattr__(self, "decided_at", parse_datetime(self.decided_at, "decided_at"))
        object.__setattr__(
            self,
            "evidence_refs",
            [str(ref).strip() for ref in self.evidence_refs if str(ref).strip()],
        )

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["schema_version"] = APPROVAL_LEDGER_SCHEMA
        data["decided_at"] = self.decided_at.isoformat()
        data["writes_enabled"] = False
        return data


def load_plan_payload(path: str | Path) -> dict[str, Any]:
    plan_path = Path(path).expanduser().resolve()
    try:
        payload = json.loads(plan_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"plan file not found: {plan_path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid plan JSON: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError("plan JSON must be an object")
    return payload


def plan_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def approval_entry_from_plan(
    payload: dict[str, Any],
    *,
    approver: str,
    decision: str,
    decided_at: str | datetime | None = None,
    evidence_refs: Iterable[str] = (),
    note: str | None = None,
) -> ApprovalLedgerEntry:
    plan_id = str(payload.get("id") or "").strip()
    if not plan_id:
        raise ValueError("plan id is required")
    return ApprovalLedgerEntry(
        plan_id=plan_id,
        plan_hash=plan_hash(payload),
        approver=approver,
        decision=decision,
        decided_at=decided_at or datetime.now(timezone.utc),
        evidence_refs=list(evidence_refs),
        note=note,
    )


def approval_entry_from_plan_file(
    path: str | Path,
    *,
    approver: str,
    decision: str,
    decided_at: str | datetime | None = None,
    evidence_refs: Iterable[str] = (),
    note: str | None = None,
) -> ApprovalLedgerEntry:
    return approval_entry_from_plan(
        load_plan_payload(path),
        approver=approver,
        decision=decision,
        decided_at=decided_at,
        evidence_refs=evidence_refs,
        note=note,
    )


def append_approval_entry(path: str | Path, entry: ApprovalLedgerEntry) -> None:
    ledger_path = Path(path).expanduser().resolve()
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry.as_dict(), sort_keys=True) + "\n")


def load_approval_entries(path: str | Path) -> list[ApprovalLedgerEntry]:
    ledger_path = Path(path).expanduser().resolve()
    if not ledger_path.exists():
        return []
    entries: list[ApprovalLedgerEntry] = []
    for line_number, line in enumerate(ledger_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{ledger_path}: line {line_number}: invalid JSON: {exc.msg}") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"{ledger_path}: line {line_number}: approval entry must be an object")
        entries.append(approval_entry_from_mapping(payload))
    return entries


def approval_entry_from_mapping(payload: dict[str, Any]) -> ApprovalLedgerEntry:
    return ApprovalLedgerEntry(
        plan_id=str(payload.get("plan_id") or ""),
        plan_hash=str(payload.get("plan_hash") or ""),
        approver=str(payload.get("approver") or ""),
        decision=str(payload.get("decision") or ""),
        decided_at=payload.get("decided_at") or "",
        evidence_refs=list(payload.get("evidence_refs") or []),
        note=payload.get("note"),
    )


def approval_ledger_payload(entries: Iterable[ApprovalLedgerEntry]) -> dict[str, Any]:
    normalized = list(entries)
    counts: dict[str, int] = {}
    for entry in normalized:
        counts[entry.decision] = counts.get(entry.decision, 0) + 1
    return {
        "schema_version": APPROVAL_LEDGER_SCHEMA,
        "writes_enabled": False,
        "summary": {
            "records": len(normalized),
            "counts": counts,
        },
        "records": [entry.as_dict() for entry in normalized],
    }


def render_approval_ledger_json(entries: Iterable[ApprovalLedgerEntry]) -> str:
    return json.dumps(approval_ledger_payload(entries), indent=2, sort_keys=True) + "\n"


def render_approval_ledger_text(entries: Iterable[ApprovalLedgerEntry]) -> str:
    payload = approval_ledger_payload(entries)
    lines = [
        "Ratelette approval ledger",
        "Mode: audit-only",
        "Writes enabled: no",
        f"Records: {payload['summary']['records']}",
    ]
    for entry in payload["records"]:
        lines.append(
            f"{entry['decided_at']} {entry['plan_id']} {entry['decision']} "
            f"by {entry['approver']} hash={entry['plan_hash']}"
        )
    return "\n".join(lines) + "\n"
