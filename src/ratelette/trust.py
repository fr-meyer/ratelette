from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from ratelette.evidence.airbnb import AirbnbPriceTipEvidence
from ratelette.evidence.workspace import LocalEvidenceBundle
from ratelette.ranges import parse_date, parse_datetime, parse_reference_date


EVIDENCE_TRUST_SCHEMA = "ratelette.evidence_trust/v1"

STATUS_REVIEWABLE = "reviewable"
STATUS_NOT_REVIEWABLE = "not-reviewable"

ISSUE_NO_RANGES = "no-ranges"
ISSUE_NO_CURRENT_PRICES = "no-current-prices"
ISSUE_LISTING_MISMATCH = "listing-mismatch"
ISSUE_CURRENCY_MISMATCH = "currency-mismatch"
ISSUE_STALE_RANGES = "stale-ranges"
ISSUE_STALE_CURRENT_PRICES = "stale-current-prices"
ISSUE_STALE_AIRBNB_TIPS = "stale-airbnb-tips"
ISSUE_MISSING_AIRBNB_CAPTURED_AT = "missing-airbnb-captured-at"


@dataclass(frozen=True)
class EvidenceTrustReport:
    listing_id: str
    property_id: str | None
    reference_date: date
    max_evidence_age_days: int | None
    reviewable: bool
    issues: list[str]
    counts: dict[str, int]
    currencies: list[str]
    date_window: dict[str, str | None]
    observed_at: dict[str, dict[str, str | None]]
    stale_counts: dict[str, int]
    source_counts: dict[str, dict[str, int]]

    @property
    def status(self) -> str:
        return STATUS_REVIEWABLE if self.reviewable else STATUS_NOT_REVIEWABLE

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": EVIDENCE_TRUST_SCHEMA,
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "reference_date": self.reference_date.isoformat(),
            "max_evidence_age_days": self.max_evidence_age_days,
            "status": self.status,
            "reviewable": self.reviewable,
            "issues": self.issues,
            "counts": self.counts,
            "currencies": self.currencies,
            "date_window": self.date_window,
            "observed_at": self.observed_at,
            "stale_counts": self.stale_counts,
            "source_counts": self.source_counts,
        }


def build_evidence_trust_report(
    bundle: LocalEvidenceBundle,
    *,
    reference_date: date | datetime | str | None = None,
    max_evidence_age_days: int | None = None,
) -> EvidenceTrustReport:
    if max_evidence_age_days is not None and max_evidence_age_days < 0:
        raise ValueError("max_evidence_age_days must be non-negative")

    ref_date = parse_reference_date(reference_date)
    stale_threshold = ref_date - timedelta(days=max_evidence_age_days) if max_evidence_age_days is not None else None
    issues: list[str] = []

    listing_id = bundle.manifest.listing_id
    counts = {
        "ranges": len(bundle.ranges),
        "current_prices": len(bundle.current_prices),
        "airbnb_tips": len(bundle.airbnb_tips),
    }
    if not bundle.ranges:
        issues.append(ISSUE_NO_RANGES)
    if not bundle.current_prices:
        issues.append(ISSUE_NO_CURRENT_PRICES)

    range_listing_mismatches = sum(1 for item in bundle.ranges if item.listing_id != listing_id)
    current_listing_mismatches = sum(1 for item in bundle.current_prices if item.listing_id != listing_id)
    if range_listing_mismatches or current_listing_mismatches:
        issues.append(ISSUE_LISTING_MISMATCH)

    currencies = sorted(
        {
            *(item.currency for item in bundle.ranges if item.currency),
            *(item.currency for item in bundle.current_prices if item.currency),
            *(item.currency for item in bundle.airbnb_tips if item.currency),
        }
    )
    if len(currencies) > 1:
        issues.append(ISSUE_CURRENCY_MISMATCH)

    stale_counts = {
        "ranges": stale_count(
            [item.evidence_observed_at.date() for item in bundle.ranges],
            threshold=stale_threshold,
        ),
        "current_prices": stale_count(
            [item.observed_at.date() for item in bundle.current_prices],
            threshold=stale_threshold,
        ),
        "airbnb_tips": stale_count(
            [airbnb_captured_date(item) for item in bundle.airbnb_tips],
            threshold=stale_threshold,
        ),
        "missing_airbnb_captured_at": sum(1 for item in bundle.airbnb_tips if not item.captured_at),
    }
    if stale_counts["ranges"]:
        issues.append(ISSUE_STALE_RANGES)
    if stale_counts["current_prices"]:
        issues.append(ISSUE_STALE_CURRENT_PRICES)
    if stale_counts["airbnb_tips"]:
        issues.append(ISSUE_STALE_AIRBNB_TIPS)
    if stale_counts["missing_airbnb_captured_at"]:
        issues.append(ISSUE_MISSING_AIRBNB_CAPTURED_AT)

    return EvidenceTrustReport(
        listing_id=listing_id,
        property_id=bundle.manifest.property_id,
        reference_date=ref_date,
        max_evidence_age_days=max_evidence_age_days,
        reviewable=not issues,
        issues=sorted(set(issues)),
        counts=counts,
        currencies=currencies,
        date_window=date_window(bundle),
        observed_at=observed_at_summary(bundle),
        stale_counts=stale_counts,
        source_counts=source_counts(bundle),
    )


def render_evidence_trust_json(report: EvidenceTrustReport) -> str:
    return json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n"


def render_evidence_trust_text(report: EvidenceTrustReport) -> str:
    lines = [
        "Ratelette evidence trust report",
        f"Status: {report.status}",
        f"Listing: {report.listing_id}",
        f"Reference date: {report.reference_date.isoformat()}",
        f"Max evidence age days: {report.max_evidence_age_days if report.max_evidence_age_days is not None else 'not set'}",
        f"Ranges: {report.counts['ranges']}",
        f"Current prices: {report.counts['current_prices']}",
        f"Airbnb tips: {report.counts['airbnb_tips']}",
        f"Currencies: {', '.join(report.currencies) if report.currencies else 'none'}",
        f"Date window: {report.date_window['start']} -> {report.date_window['end']}",
        "Issues:",
    ]
    lines.extend(f"- {issue}" for issue in report.issues) if report.issues else lines.append("- none")
    lines.append("Stale counts:")
    for key in sorted(report.stale_counts):
        lines.append(f"- {key}: {report.stale_counts[key]}")
    return "\n".join(lines) + "\n"


def date_window(bundle: LocalEvidenceBundle) -> dict[str, str | None]:
    dates = [
        *(item.stay_date for item in bundle.ranges),
        *(item.stay_date for item in bundle.current_prices),
        *(parse_date(item.date, "date") for item in bundle.airbnb_tips),
    ]
    if not dates:
        return {"start": None, "end": None}
    return {"start": min(dates).isoformat(), "end": max(dates).isoformat()}


def observed_at_summary(bundle: LocalEvidenceBundle) -> dict[str, dict[str, str | None]]:
    return {
        "ranges": datetime_window([item.evidence_observed_at for item in bundle.ranges]),
        "current_prices": datetime_window([item.observed_at for item in bundle.current_prices]),
        "airbnb_tips": datetime_window([airbnb_captured_datetime(item) for item in bundle.airbnb_tips]),
    }


def source_counts(bundle: LocalEvidenceBundle) -> dict[str, dict[str, int]]:
    return {
        "ranges": count_values(item.source for item in bundle.ranges),
        "current_prices": count_values(item.source for item in bundle.current_prices),
        "airbnb_tips": count_values((item.screenshot_ref or "airbnb-tip") for item in bundle.airbnb_tips),
    }


def stale_count(values: list[date | None], *, threshold: date | None) -> int:
    if threshold is None:
        return 0
    return sum(1 for value in values if value is not None and value < threshold)


def airbnb_captured_date(item: AirbnbPriceTipEvidence) -> date | None:
    captured = airbnb_captured_datetime(item)
    return captured.date() if captured else None


def airbnb_captured_datetime(item: AirbnbPriceTipEvidence) -> datetime | None:
    if not item.captured_at:
        return None
    return parse_datetime(item.captured_at, "captured_at")


def datetime_window(values: list[datetime | None]) -> dict[str, str | None]:
    normalized = [value for value in values if value is not None]
    if not normalized:
        return {"first": None, "last": None}
    return {"first": min(normalized).isoformat(), "last": max(normalized).isoformat()}


def count_values(values: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        key = str(value).strip() or "unknown"
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))
