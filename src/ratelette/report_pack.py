from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ratelette.evidence.workspace import EvidenceWorkspaceError, load_local_evidence_bundle
from ratelette.plans import PlanRefusal, build_plan_envelope, render_plan_json, render_plan_text
from ratelette.recommendations import (
    build_price_recommendations,
    recommendations_to_proposed_targets,
)
from ratelette.review_reports import (
    build_plan_review_report,
    render_plan_review_json,
    render_plan_review_text,
)
from ratelette.trust import (
    build_evidence_trust_report,
    render_evidence_trust_json,
    render_evidence_trust_text,
)
from ratelette.comparison import render_price_comparison_json, render_price_comparison_text


REPORT_PACK_SCHEMA = "ratelette.current_state_report_pack/v1"

STATUS_COMPLETE = "complete"
STATUS_NOT_REVIEWABLE = "not-reviewable"
STATUS_FAILED = "failed"


@dataclass(frozen=True)
class ReportPackOutput:
    name: str
    kind: str
    format: str
    path: Path

    def as_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "kind": self.kind,
            "format": self.format,
            "path": str(self.path),
        }


@dataclass(frozen=True)
class ReportPackManifest:
    generated_at: datetime
    status: str
    evidence_manifest: Path
    output_dir: Path
    listing_id: str | None
    property_id: str | None
    reference_date: str | None
    max_evidence_age_days: int | None
    outputs: list[ReportPackOutput]
    issues: list[str]
    errors: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": REPORT_PACK_SCHEMA,
            "generated_at": self.generated_at.isoformat(),
            "mode": "read-only",
            "writes_enabled": False,
            "status": self.status,
            "evidence_manifest": str(self.evidence_manifest),
            "output_dir": str(self.output_dir),
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "reference_date": self.reference_date,
            "max_evidence_age_days": self.max_evidence_age_days,
            "outputs": [output.as_dict() for output in self.outputs],
            "issues": self.issues,
            "errors": self.errors,
        }


def build_current_state_report_pack(
    evidence_manifest: str | Path,
    output_dir: str | Path,
    *,
    reference_date: str | None = None,
    max_evidence_age_days: int | None = None,
    large_delta_percent: str = "0.20",
    top_limit: int = 20,
    bucket_limit: int = 10,
    generated_at: datetime | None = None,
) -> ReportPackManifest:
    generated = generated_at or datetime.now(timezone.utc)
    evidence_path = Path(evidence_manifest).expanduser().resolve()
    output_root = Path(output_dir).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    outputs: list[ReportPackOutput] = []

    try:
        bundle = load_local_evidence_bundle(evidence_path)
    except EvidenceWorkspaceError as exc:
        return write_manifest(
            generated_at=generated,
            status=STATUS_FAILED,
            evidence_manifest=evidence_path,
            output_dir=output_root,
            listing_id=None,
            property_id=None,
            reference_date=reference_date,
            max_evidence_age_days=max_evidence_age_days,
            outputs=outputs,
            issues=[],
            errors=[str(exc)],
        )

    try:
        trust = build_evidence_trust_report(
            bundle,
            reference_date=reference_date,
            max_evidence_age_days=max_evidence_age_days,
        )
        outputs.append(
            write_report(
                output_root,
                name="trust-json",
                kind="trust",
                format="json",
                content=render_evidence_trust_json(trust),
            )
        )
        outputs.append(
            write_report(
                output_root,
                name="trust-text",
                kind="trust",
                format="text",
                content=render_evidence_trust_text(trust),
            )
        )

        comparison = bundle.compare_prices(
            reference_date=reference_date,
            max_evidence_age_days=max_evidence_age_days,
        )
        outputs.append(
            write_report(
                output_root,
                name="price-comparison-json",
                kind="price-comparison",
                format="json",
                content=render_price_comparison_json(comparison),
            )
        )
        outputs.append(
            write_report(
                output_root,
                name="price-comparison-text",
                kind="price-comparison",
                format="text",
                content=render_price_comparison_text(comparison),
            )
        )

        if not trust.reviewable:
            return write_manifest(
                generated_at=generated,
                status=STATUS_NOT_REVIEWABLE,
                evidence_manifest=evidence_path,
                output_dir=output_root,
                listing_id=bundle.manifest.listing_id,
                property_id=bundle.manifest.property_id,
                reference_date=trust.reference_date.isoformat(),
                max_evidence_age_days=max_evidence_age_days,
                outputs=outputs,
                issues=trust.issues,
                errors=[],
            )

        airbnb = bundle.reconcile_airbnb_tips()
        recommendations = build_price_recommendations(comparison, airbnb)
        plan = build_plan_envelope(
            comparison,
            recommendations_to_proposed_targets(recommendations),
            trusted_current_state=True,
            large_delta_percent=large_delta_percent,
        )
        outputs.append(
            write_report(
                output_root,
                name="plan-json",
                kind="plan",
                format="json",
                content=render_plan_json(plan),
            )
        )
        outputs.append(
            write_report(
                output_root,
                name="plan-text",
                kind="plan",
                format="text",
                content=render_plan_text(plan),
            )
        )

        review = build_plan_review_report(
            plan,
            reference_date=reference_date,
            top_limit=top_limit,
            bucket_limit=bucket_limit,
        )
        outputs.append(
            write_report(
                output_root,
                name="review-json",
                kind="review",
                format="json",
                content=render_plan_review_json(review),
            )
        )
        outputs.append(
            write_report(
                output_root,
                name="review-text",
                kind="review",
                format="text",
                content=render_plan_review_text(review),
            )
        )
        return write_manifest(
            generated_at=generated,
            status=STATUS_COMPLETE,
            evidence_manifest=evidence_path,
            output_dir=output_root,
            listing_id=bundle.manifest.listing_id,
            property_id=bundle.manifest.property_id,
            reference_date=review.reference_date.isoformat(),
            max_evidence_age_days=max_evidence_age_days,
            outputs=outputs,
            issues=[],
            errors=[],
        )
    except (EvidenceWorkspaceError, PlanRefusal, ValueError) as exc:
        return write_manifest(
            generated_at=generated,
            status=STATUS_FAILED,
            evidence_manifest=evidence_path,
            output_dir=output_root,
            listing_id=bundle.manifest.listing_id,
            property_id=bundle.manifest.property_id,
            reference_date=reference_date,
            max_evidence_age_days=max_evidence_age_days,
            outputs=outputs,
            issues=[],
            errors=[str(exc)],
        )


def write_report(
    output_dir: Path,
    *,
    name: str,
    kind: str,
    format: str,
    content: str,
) -> ReportPackOutput:
    suffix = "json" if format == "json" else "txt"
    path = output_dir / f"{kind}.{suffix}"
    path.write_text(content, encoding="utf-8")
    return ReportPackOutput(name=name, kind=kind, format=format, path=path)


def write_manifest(
    *,
    generated_at: datetime,
    status: str,
    evidence_manifest: Path,
    output_dir: Path,
    listing_id: str | None,
    property_id: str | None,
    reference_date: str | None,
    max_evidence_age_days: int | None,
    outputs: list[ReportPackOutput],
    issues: list[str],
    errors: list[str],
) -> ReportPackManifest:
    manifest_path = output_dir / "manifest.json"
    manifest_output = ReportPackOutput(
        name="manifest-json",
        kind="manifest",
        format="json",
        path=manifest_path,
    )
    manifest = ReportPackManifest(
        generated_at=generated_at,
        status=status,
        evidence_manifest=evidence_manifest,
        output_dir=output_dir,
        listing_id=listing_id,
        property_id=property_id,
        reference_date=reference_date,
        max_evidence_age_days=max_evidence_age_days,
        outputs=[*outputs, manifest_output],
        issues=issues,
        errors=errors,
    )
    manifest_path.write_text(render_report_pack_json(manifest), encoding="utf-8")
    return manifest


def render_report_pack_json(manifest: ReportPackManifest) -> str:
    return json.dumps(manifest.as_dict(), indent=2, sort_keys=True) + "\n"


def render_report_pack_text(manifest: ReportPackManifest) -> str:
    lines = [
        "Ratelette current-state report pack",
        f"Status: {manifest.status}",
        "Mode: read-only",
        "Writes enabled: no",
    ]
    if manifest.listing_id:
        lines.append(f"Listing: {manifest.listing_id}")
    if manifest.property_id:
        lines.append(f"Property: {manifest.property_id}")
    lines.extend(
        [
            f"Evidence manifest: {manifest.evidence_manifest}",
            f"Output directory: {manifest.output_dir}",
            f"Outputs: {len(manifest.outputs)}",
            "Issues:",
        ]
    )
    lines.extend(f"- {issue}" for issue in manifest.issues) if manifest.issues else lines.append("- none")
    lines.append("Errors:")
    lines.extend(f"- {error}" for error in manifest.errors) if manifest.errors else lines.append("- none")
    return "\n".join(lines) + "\n"
