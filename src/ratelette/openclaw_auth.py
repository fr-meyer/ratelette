from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DEFAULT_OPENCLAW_CONFIG_PATH = "~/.openclaw/openclaw.json"
DEFAULT_OPENCLAW_AUTH_PROFILES_PATH = "~/.openclaw/agents/main/agent/openclaw-agent.sqlite"
DEFAULT_PRICELABS_AUTH_PROFILE = "pricelabs:le-reubell"
OPENCLAW_HOME_ALIASES = (
    Path("/home/node/.openclaw"),
    Path("/home/frmeyer/.openclaw"),
)


class OpenClawAuthError(RuntimeError):
    pass


@dataclass(frozen=True)
class ResolvedCredential:
    value: str
    source: str


def env_value(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value


def localize_openclaw_path(path: str | Path) -> Path:
    expanded = Path(path).expanduser()
    text = str(expanded)
    for alias in OPENCLAW_HOME_ALIASES:
        alias_text = str(alias)
        if text == alias_text:
            candidate = Path.home() / ".openclaw"
            if candidate.exists():
                return candidate
        if text.startswith(alias_text + os.sep):
            candidate = Path.home() / ".openclaw" / text[len(alias_text) + 1 :]
            if candidate.exists() or candidate.parent.exists():
                return candidate
    return expanded


def load_json_file(path: Path, *, max_bytes: int | None = None) -> Any:
    if max_bytes is not None and path.stat().st_size > max_bytes:
        raise OpenClawAuthError(f"JSON file exceeds configured maxBytes: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise OpenClawAuthError(f"could not read JSON file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise OpenClawAuthError(f"invalid JSON file: {path}") from exc


def sqlite_auth_store_candidate(path: Path) -> Path | None:
    if path.suffix == ".sqlite":
        return path
    if path.name == "auth-profiles.json" and not path.exists():
        candidate = path.with_name("openclaw-agent.sqlite")
        if candidate.exists():
            return candidate
    return None


def load_sqlite_auth_profile_store(path: Path) -> Any:
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise OpenClawAuthError(f"could not read SQLite auth profile store: {path}") from exc
    try:
        row = connection.execute(
            "SELECT store_json FROM auth_profile_store WHERE store_key = ? LIMIT 1",
            ("primary",),
        ).fetchone()
    except sqlite3.Error as exc:
        raise OpenClawAuthError(f"invalid SQLite auth profile store: {path}") from exc
    finally:
        connection.close()
    if row is None or not isinstance(row[0], str):
        raise OpenClawAuthError(f"SQLite auth profile store has no primary row: {path}")
    try:
        return json.loads(row[0])
    except json.JSONDecodeError as exc:
        raise OpenClawAuthError(f"invalid JSON in SQLite auth profile store: {path}") from exc


def load_auth_profile_store(path: str | Path) -> Any:
    localized_path = localize_openclaw_path(path)
    sqlite_path = sqlite_auth_store_candidate(localized_path)
    if sqlite_path is not None:
        return load_sqlite_auth_profile_store(sqlite_path)
    return load_json_file(localized_path)


def resolve_json_pointer(data: Any, pointer: str) -> Any:
    if not pointer.startswith("/"):
        raise OpenClawAuthError("SecretRef id must be a JSON pointer")
    value = data
    for raw_part in pointer.split("/")[1:]:
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict):
            if part not in value:
                raise OpenClawAuthError("SecretRef id path was not found")
            value = value[part]
        elif isinstance(value, list):
            try:
                value = value[int(part)]
            except (ValueError, IndexError) as exc:
                raise OpenClawAuthError("SecretRef id list index was not found") from exc
        else:
            raise OpenClawAuthError("SecretRef id traversed a non-container value")
    return value


def resolve_file_json_provider_path(
    config: dict[str, Any],
    provider_id: str,
    source: str,
) -> tuple[Path, int | None]:
    provider = ((config.get("secrets") or {}).get("providers") or {}).get(provider_id)
    if not isinstance(provider, dict):
        raise OpenClawAuthError("referenced secret provider is not configured")
    if provider.get("source") != source:
        raise OpenClawAuthError("referenced secret provider source does not match")
    if source != "file" or provider.get("mode") != "json":
        raise OpenClawAuthError("only file/json SecretRef providers are supported")
    path_value = provider.get("path")
    if not isinstance(path_value, str) or not path_value:
        raise OpenClawAuthError("file/json SecretRef provider is missing path")
    max_bytes = provider.get("maxBytes")
    if max_bytes is not None and not isinstance(max_bytes, int):
        raise OpenClawAuthError("file/json SecretRef provider maxBytes must be an integer")
    return localize_openclaw_path(path_value), max_bytes


def resolve_secret_ref_string(
    secret_ref: dict[str, Any],
    *,
    openclaw_config_path: str | Path = DEFAULT_OPENCLAW_CONFIG_PATH,
) -> str:
    provider_id = secret_ref.get("provider")
    source = secret_ref.get("source")
    secret_id = secret_ref.get("id")
    if not (isinstance(provider_id, str) and isinstance(source, str) and isinstance(secret_id, str)):
        raise OpenClawAuthError("SecretRef must include provider, source, and id")

    config = load_json_file(localize_openclaw_path(openclaw_config_path))
    if not isinstance(config, dict):
        raise OpenClawAuthError("OpenClaw config must be a JSON object")
    secrets_path, max_bytes = resolve_file_json_provider_path(config, provider_id, source)
    secrets = load_json_file(secrets_path, max_bytes=max_bytes)
    value = resolve_json_pointer(secrets, secret_id)
    if not isinstance(value, str) or not value:
        raise OpenClawAuthError("SecretRef did not resolve to a non-empty string")
    return value


def resolve_auth_profile_credential(
    *,
    auth_profile: str,
    auth_profiles_path: str | Path = DEFAULT_OPENCLAW_AUTH_PROFILES_PATH,
    openclaw_config_path: str | Path = DEFAULT_OPENCLAW_CONFIG_PATH,
    expected_provider: str = "pricelabs",
) -> ResolvedCredential:
    profile_name = auth_profile.strip()
    if not profile_name:
        raise OpenClawAuthError("auth profile name is required")

    data = load_auth_profile_store(auth_profiles_path)
    if not isinstance(data, dict):
        raise OpenClawAuthError("auth profiles file must be a JSON object")
    profiles = data.get("profiles") if isinstance(data.get("profiles"), dict) else data
    profile = profiles.get(profile_name) if isinstance(profiles, dict) else None
    if not isinstance(profile, dict):
        raise OpenClawAuthError(f"auth profile not found: {profile_name}")
    if profile.get("provider") != expected_provider:
        raise OpenClawAuthError(f"auth profile {profile_name!r} is not a {expected_provider} profile")

    direct_key = profile.get("key")
    if isinstance(direct_key, str) and direct_key:
        return ResolvedCredential(value=direct_key, source=f"auth-profile:{profile_name}")
    for ref_key in ("keyRef", "apiKeyRef"):
        ref = profile.get(ref_key)
        if isinstance(ref, dict):
            return ResolvedCredential(
                value=resolve_secret_ref_string(ref, openclaw_config_path=openclaw_config_path),
                source=f"auth-profile:{profile_name}",
            )
    raise OpenClawAuthError(f"auth profile {profile_name!r} has no keyRef/apiKeyRef")
