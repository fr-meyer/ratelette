"""Read a hash-pinned private pilot evidence bundle without authority to send."""
from __future__ import annotations

import copy
import csv
import hashlib
import os
import re
from dataclasses import dataclass
from decimal import InvalidOperation
from pathlib import Path
from typing import Any

from ratelette.approval_ledger import plan_hash
from ratelette.booking_history import import_booking_history_csv, import_booking_history_json
from ratelette.comparison import import_current_prices_csv, import_current_prices_json
from ratelette.evidence.airbnb import parse_price_tip_csv, parse_price_tip_json
from ratelette.evidence.workspace import (
    EVIDENCE_WORKSPACE_SCHEMA, EvidenceWorkspaceManifest, LocalEvidenceBundle,
)
from ratelette.pilot_package import PilotPackageError, _loads, _private_file, _private_root
from ratelette.range_io import import_price_ranges_csv, import_price_ranges_json

_HASH = re.compile(r"[0-9a-f]{64}", re.ASCII)
_CATEGORIES = ("ranges", "current_prices", "airbnb_tips", "booking_history")
_MAX_FILES = 16


class PilotEvidenceReadError(ValueError):
    """Safe category only; never include private paths or file contents."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PrivatePilotEvidenceBundle:
    _bundle: LocalEvidenceBundle
    manifest_hash: str
    file_hashes: tuple[tuple[str, str], ...]
    writes_enabled: bool = False
    provider_writes_enabled: bool = False

    def bundle(self) -> LocalEvidenceBundle:
        """Return a separate parsed copy with no provider or approval authority."""
        return copy.deepcopy(self._bundle)


def _parse_one(category: str, name: str, raw: bytes) -> list[Any]:
    text = raw.decode("utf-8-sig")
    is_json = name.endswith(".json")
    if is_json:
        _loads(raw)
    if category == "ranges":
        result = (import_price_ranges_json if is_json else import_price_ranges_csv)(text)
        if result.errors:
            raise ValueError()
        return result.ranges
    if category == "current_prices":
        result = (import_current_prices_json if is_json else import_current_prices_csv)(text)
        if result.errors:
            raise ValueError()
        return result.current_prices
    if category == "airbnb_tips":
        return (parse_price_tip_json if is_json else parse_price_tip_csv)(text)
    result = (import_booking_history_json if is_json else import_booking_history_csv)(text)
    if result.errors:
        raise ValueError()
    return result.booking_history


def load_private_pilot_evidence_bundle(
    *, root: str | Path, manifest_file: str,
    expected_manifest_hash: str,
    expected_file_hashes: dict[str, str],
    expected_listing_id: str, expected_property_id: str,
) -> PrivatePilotEvidenceBundle:
    """Pin every file to separately trusted hashes before parsing a private bundle.

    Expected hashes and scope must come from a separate trusted channel. A
    manifest or its own files cannot authenticate themselves. This reader
    neither proves provider origin nor grants live write or retry authority.
    """
    if (
        type(expected_manifest_hash) is not str
        or not _HASH.fullmatch(expected_manifest_hash)
        or type(expected_file_hashes) is not dict
        or any(type(k) is not str or type(v) is not str or not _HASH.fullmatch(v)
               for k, v in expected_file_hashes.items())
        or type(expected_listing_id) is not str or not expected_listing_id.strip()
        or type(expected_property_id) is not str or not expected_property_id.strip()
    ):
        raise PilotEvidenceReadError("evidence-reference-invalid")
    try:
        root_fd = _private_root(root)
        try:
            manifest_raw = _private_file(root_fd, manifest_file)
            manifest = _loads(manifest_raw)
            if (
                type(manifest) is not dict
                or set(manifest) != {"schema_version", "listing_id", "property_id", "files"}
                or manifest["schema_version"] != EVIDENCE_WORKSPACE_SCHEMA
                or manifest["listing_id"] != expected_listing_id
                or manifest["property_id"] != expected_property_id
                or plan_hash(manifest) != expected_manifest_hash
                or type(manifest["files"]) is not dict
                or set(manifest["files"]) != set(_CATEGORIES)
            ):
                raise PilotEvidenceReadError("evidence-manifest-invalid")
            names: list[str] = []
            for category in _CATEGORIES:
                values = manifest["files"][category]
                if type(values) is not list or len(values) > _MAX_FILES:
                    raise PilotEvidenceReadError("evidence-manifest-invalid")
                if category in ("ranges", "current_prices") and not values:
                    raise PilotEvidenceReadError("evidence-manifest-invalid")
                for name in values:
                    if (type(name) is not str or name == manifest_file
                        or not name.endswith((".csv", ".json")) or name in names):
                        raise PilotEvidenceReadError("evidence-manifest-invalid")
                    names.append(name)
            if len(names) > _MAX_FILES or set(names) != set(expected_file_hashes):
                raise PilotEvidenceReadError("evidence-reference-invalid")
            content = {}
            for name in names:
                raw = _private_file(root_fd, name)
                if hashlib.sha256(raw).hexdigest() != expected_file_hashes[name]:
                    raise PilotEvidenceReadError("evidence-hash-mismatch")
                content[name] = raw
        finally:
            os.close(root_fd)
    except PilotEvidenceReadError:
        raise
    except (PilotPackageError, OSError, TypeError):
        raise PilotEvidenceReadError("evidence-file-unsafe") from None
    except (ValueError, UnicodeError, OverflowError, RecursionError):
        raise PilotEvidenceReadError("evidence-manifest-invalid") from None

    try:
        parsed = {
            category: [
                item for name in manifest["files"][category]
                for item in _parse_one(category, name, content[name])
            ]
            for category in _CATEGORIES
        }
        if not parsed["ranges"] or not parsed["current_prices"]:
            raise ValueError()
        root_path = Path(root)
        manifest_model = EvidenceWorkspaceManifest(
            manifest_path=root_path / manifest_file,
            listing_id=expected_listing_id,
            property_id=expected_property_id,
            ranges=tuple(root_path / name for name in manifest["files"]["ranges"]),
            current_prices=tuple(root_path / name for name in manifest["files"]["current_prices"]),
            airbnb_tips=tuple(root_path / name for name in manifest["files"]["airbnb_tips"]),
            booking_history=tuple(root_path / name for name in manifest["files"]["booking_history"]),
        )
        bundle = LocalEvidenceBundle(manifest_model, **parsed)
        return PrivatePilotEvidenceBundle(
            bundle, expected_manifest_hash, tuple(sorted(expected_file_hashes.items())),
        )
    except (ValueError, TypeError, KeyError, IndexError, AttributeError,
            UnicodeError, OverflowError, RecursionError, InvalidOperation, csv.Error):
        raise PilotEvidenceReadError("evidence-content-invalid") from None
