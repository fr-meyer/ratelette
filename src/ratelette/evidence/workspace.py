from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from ratelette.airbnb_reconciliation import AirbnbReconciliationReport, reconcile_airbnb_tips
from ratelette.booking_history import (
    BookingHistoryRecord,
    import_booking_history_csv,
    import_booking_history_json,
    summarize_booking_history,
)
from ratelette.comparison import (
    CurrentPrice,
    PriceComparisonReport,
    compare_prices,
    import_current_prices_csv,
    import_current_prices_json,
)
from ratelette.evidence.airbnb import AirbnbPriceTipEvidence, parse_price_tip_csv, parse_price_tip_json
from ratelette.range_io import import_price_ranges_csv, import_price_ranges_json
from ratelette.range_generation import GeneratedRangeReport, generate_ranges_from_evidence
from ratelette.ranges import PriceRange
from ratelette.strategy import StrategyConfig, StrategyRangeReport, StrategyWarning, apply_strategy_to_ranges


EVIDENCE_WORKSPACE_SCHEMA = "ratelette.evidence_workspace/v1"


class EvidenceWorkspaceError(ValueError):
    pass


@dataclass(frozen=True)
class EvidenceWorkspaceManifest:
    manifest_path: Path
    listing_id: str
    property_id: str | None
    ranges: tuple[Path, ...]
    current_prices: tuple[Path, ...]
    airbnb_tips: tuple[Path, ...]
    booking_history: tuple[Path, ...]

    @property
    def root(self) -> Path:
        return self.manifest_path.parent

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": EVIDENCE_WORKSPACE_SCHEMA,
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "root": str(self.root),
            "files": {
                "ranges": [path.name if path.parent == self.root else str(path) for path in self.ranges],
                "current_prices": [
                    path.name if path.parent == self.root else str(path) for path in self.current_prices
                ],
                "airbnb_tips": [path.name if path.parent == self.root else str(path) for path in self.airbnb_tips],
                "booking_history": [
                    path.name if path.parent == self.root else str(path) for path in self.booking_history
                ],
            },
        }


@dataclass(frozen=True)
class LocalEvidenceBundle:
    manifest: EvidenceWorkspaceManifest
    ranges: list[PriceRange]
    current_prices: list[CurrentPrice]
    airbnb_tips: list[AirbnbPriceTipEvidence]
    booking_history: list[BookingHistoryRecord]

    def summary(self) -> dict[str, Any]:
        return {
            "schema_version": "ratelette.evidence_bundle_summary/v1",
            "listing_id": self.manifest.listing_id,
            "property_id": self.manifest.property_id,
            "writes_enabled": False,
            "counts": {
                "ranges": len(self.ranges),
                "current_prices": len(self.current_prices),
                "airbnb_tips": len(self.airbnb_tips),
                "booking_history": len(self.booking_history),
            },
            "manifest": self.manifest.as_dict(),
        }

    def compare_prices(
        self,
        *,
        reference_date: Any | None = None,
        max_evidence_age_days: int | None = None,
    ) -> PriceComparisonReport:
        return compare_prices(
            self.current_prices,
            self.ranges,
            reference_date=reference_date,
            max_evidence_age_days=max_evidence_age_days,
        )

    def reconcile_airbnb_tips(self) -> AirbnbReconciliationReport:
        return reconcile_airbnb_tips(
            self.airbnb_tips,
            self.ranges,
            listing_id=self.manifest.listing_id,
        )

    def summarize_booking_history(self) -> dict[str, Any]:
        payload = summarize_booking_history(self.booking_history)
        payload["listing_id"] = self.manifest.listing_id
        payload["property_id"] = self.manifest.property_id
        return payload

    def generate_price_ranges(
        self,
        *,
        floor_ratio: Any = "0.85",
        ceiling_ratio: Any = "1.20",
        default_currency: str = "EUR",
    ) -> GeneratedRangeReport:
        return generate_ranges_from_evidence(
            listing_id=self.manifest.listing_id,
            current_prices=self.current_prices,
            airbnb_tips=self.airbnb_tips,
            booking_history=self.booking_history,
            floor_ratio=floor_ratio,
            ceiling_ratio=ceiling_ratio,
            default_currency=default_currency,
        )

    def generate_strategy_ranges(
        self,
        config: StrategyConfig,
        *,
        floor_ratio: Any = "0.85",
        ceiling_ratio: Any = "1.20",
        default_currency: str = "EUR",
    ) -> StrategyRangeReport:
        generated = self.generate_price_ranges(
            floor_ratio=floor_ratio,
            ceiling_ratio=ceiling_ratio,
            default_currency=default_currency,
        )
        report = apply_strategy_to_ranges(generated.ranges, config)
        return StrategyRangeReport(
            ranges=report.ranges,
            warnings=[
                *[StrategyWarning(warning.stay_date, warning.message) for warning in generated.warnings],
                *report.warnings,
            ],
        )


def load_evidence_workspace_manifest(path: str | Path) -> EvidenceWorkspaceManifest:
    manifest_path = Path(path).expanduser().resolve()
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise EvidenceWorkspaceError(f"evidence manifest not found: {manifest_path}") from exc
    except json.JSONDecodeError as exc:
        raise EvidenceWorkspaceError(f"invalid evidence manifest JSON: {exc.msg}") from exc

    if not isinstance(payload, dict):
        raise EvidenceWorkspaceError("evidence manifest must be a JSON object")
    schema_version = payload.get("schema_version")
    if schema_version != EVIDENCE_WORKSPACE_SCHEMA:
        raise EvidenceWorkspaceError(
            f"unsupported evidence manifest schema_version: {schema_version!r}"
        )
    listing_id = require_text(payload.get("listing_id"), "listing_id")
    property_id = optional_text(payload.get("property_id"))
    files = payload.get("files")
    if not isinstance(files, dict):
        raise EvidenceWorkspaceError("evidence manifest requires a files object")

    return EvidenceWorkspaceManifest(
        manifest_path=manifest_path,
        listing_id=listing_id,
        property_id=property_id,
        ranges=resolve_file_list(files.get("ranges"), root=manifest_path.parent, name="files.ranges"),
        current_prices=resolve_file_list(
            files.get("current_prices"),
            root=manifest_path.parent,
            name="files.current_prices",
        ),
        airbnb_tips=resolve_file_list(
            files.get("airbnb_tips"),
            root=manifest_path.parent,
            name="files.airbnb_tips",
        ),
        booking_history=resolve_file_list(
            files.get("booking_history"),
            root=manifest_path.parent,
            name="files.booking_history",
        ),
    )


def load_local_evidence_bundle(
    manifest_path: str | Path,
    *,
    reference_date: Any | None = None,
    max_evidence_age_days: int | None = None,
) -> LocalEvidenceBundle:
    manifest = load_evidence_workspace_manifest(manifest_path)
    ranges = load_price_ranges(manifest.ranges)
    current_prices = load_current_prices(manifest.current_prices)
    airbnb_tips = load_airbnb_tips(manifest.airbnb_tips, listing_id=manifest.listing_id)
    booking_history = load_booking_history(manifest.booking_history)
    return LocalEvidenceBundle(
        manifest=manifest,
        ranges=ranges,
        current_prices=current_prices,
        airbnb_tips=airbnb_tips,
        booking_history=booking_history,
    )


def load_price_ranges(
    paths: Iterable[Path],
    *,
    reference_date: Any | None = None,
    max_evidence_age_days: int | None = None,
) -> list[PriceRange]:
    ranges: list[PriceRange] = []
    errors: list[str] = []
    for path in paths:
        text = read_text_file(path)
        result = (
            import_price_ranges_json(
                text,
                reference_date=reference_date,
                max_evidence_age_days=max_evidence_age_days,
            )
            if path.suffix.lower() == ".json"
            else import_price_ranges_csv(
                text,
                reference_date=reference_date,
                max_evidence_age_days=max_evidence_age_days,
            )
        )
        ranges.extend(result.ranges)
        errors.extend(format_import_errors(path, result.errors))
    if errors:
        raise EvidenceWorkspaceError("range import failed: " + "; ".join(errors))
    return ranges


def load_current_prices(paths: Iterable[Path]) -> list[CurrentPrice]:
    prices: list[CurrentPrice] = []
    errors: list[str] = []
    for path in paths:
        text = read_text_file(path)
        result = import_current_prices_json(text) if path.suffix.lower() == ".json" else import_current_prices_csv(text)
        prices.extend(result.current_prices)
        errors.extend(format_import_errors(path, result.errors))
    if errors:
        raise EvidenceWorkspaceError("current price import failed: " + "; ".join(errors))
    return prices


def load_airbnb_tips(paths: Iterable[Path], *, listing_id: str | None = None) -> list[AirbnbPriceTipEvidence]:
    tips: list[AirbnbPriceTipEvidence] = []
    for path in paths:
        text = read_text_file(path)
        try:
            parse = parse_price_tip_json if path.suffix.lower() == ".json" else parse_price_tip_csv
            loaded = parse(text, listing_id=listing_id)
        except ValueError as exc:
            raise EvidenceWorkspaceError(f"{path}: {exc}") from exc
        tips.extend(loaded)
    return tips


def load_booking_history(paths: Iterable[Path]) -> list[BookingHistoryRecord]:
    records: list[BookingHistoryRecord] = []
    errors: list[str] = []
    for path in paths:
        text = read_text_file(path)
        result = (
            import_booking_history_json(text)
            if path.suffix.lower() == ".json"
            else import_booking_history_csv(text)
        )
        records.extend(result.booking_history)
        errors.extend(format_import_errors(path, result.errors))
    if errors:
        raise EvidenceWorkspaceError("booking history import failed: " + "; ".join(errors))
    return records


def resolve_file_list(value: Any, *, root: Path, name: str) -> tuple[Path, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise EvidenceWorkspaceError(f"{name} must be a list")
    paths = []
    for index, item in enumerate(value, start=1):
        if isinstance(item, str):
            raw_path = item
        elif isinstance(item, dict):
            raw_path = item.get("path")
        else:
            raise EvidenceWorkspaceError(f"{name}[{index}] must be a path string or object")
        text = require_text(raw_path, f"{name}[{index}].path")
        path = Path(text).expanduser()
        if not path.is_absolute():
            path = root / path
        resolved = path.resolve()
        if not resolved.exists():
            raise EvidenceWorkspaceError(f"{name}[{index}] not found: {resolved}")
        if not resolved.is_file():
            raise EvidenceWorkspaceError(f"{name}[{index}] is not a file: {resolved}")
        paths.append(resolved)
    return tuple(paths)


def read_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EvidenceWorkspaceError(f"{path}: expected UTF-8 text") from exc


def format_import_errors(path: Path, errors: Iterable[Any]) -> list[str]:
    details = []
    for error in errors:
        line = getattr(error, "line", None)
        message = getattr(error, "message", str(error))
        details.append(f"{path}: line {line}: {message}" if line else f"{path}: {message}")
    return details


def require_text(value: Any, name: str) -> str:
    text = optional_text(value)
    if text is None:
        raise EvidenceWorkspaceError(f"{name} is required")
    return text


def optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
