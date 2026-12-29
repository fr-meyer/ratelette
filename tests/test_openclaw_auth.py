import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from ratelette.openclaw_auth import (
    DEFAULT_PRICELABS_AUTH_PROFILE,
    OpenClawAuthError,
    resolve_auth_profile_credential,
)


class OpenClawAuthTests(unittest.TestCase):
    def test_missing_default_profile_cannot_select_another_profile(self):
        self.assertEqual(DEFAULT_PRICELABS_AUTH_PROFILE, "pricelabs:default")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store_path = root / "openclaw-agent.sqlite"
            self.write_auth_store(store_path)
            with self.assertRaisesRegex(OpenClawAuthError, "auth profile not found"):
                resolve_auth_profile_credential(
                    auth_profile=DEFAULT_PRICELABS_AUTH_PROFILE,
                    auth_profiles_path=store_path,
                    openclaw_config_path=root / "openclaw.json",
                )

    def write_auth_store(self, path: Path) -> None:
        connection = sqlite3.connect(path)
        try:
            connection.execute(
                "CREATE TABLE auth_profile_store ("
                "store_key TEXT PRIMARY KEY, store_json TEXT NOT NULL, updated_at INTEGER NOT NULL)"
            )
            connection.execute(
                "INSERT INTO auth_profile_store (store_key, store_json, updated_at) VALUES (?, ?, ?)",
                (
                    "primary",
                    json.dumps(
                        {
                            "version": 1,
                            "profiles": {
                                "pricelabs:example": {
                                    "type": "api_key",
                                    "provider": "pricelabs",
                                    "keyRef": {
                                        "id": "/auth/profiles/pricelabs/example/api_key",
                                        "provider": "local_file",
                                        "source": "file",
                                    },
                                }
                            },
                        }
                    ),
                    1,
                ),
            )
            connection.commit()
        finally:
            connection.close()

    def write_secret_files(self, root: Path) -> Path:
        secrets_path = root / "openclaw-secrets.json"
        config_path = root / "openclaw.json"
        secrets_path.write_text(
            json.dumps(
                {
                    "auth": {
                        "profiles": {
                            "pricelabs": {
                                "example": {
                                    "api_key": "synthetic-key",
                                }
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        config_path.write_text(
            json.dumps(
                {
                    "secrets": {
                        "providers": {
                            "local_file": {
                                "source": "file",
                                "mode": "json",
                                "path": str(secrets_path),
                                "maxBytes": 10000,
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        return config_path

    def test_resolves_secretref_backed_auth_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secrets_path = root / "openclaw-secrets.json"
            config_path = root / "openclaw.json"
            profiles_path = root / "auth-profiles.json"
            secrets_path.write_text(
                json.dumps(
                    {
                        "auth": {
                            "profiles": {
                                "pricelabs": {
                                    "example": {
                                        "api_key": "synthetic-key",
                                    }
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            config_path.write_text(
                json.dumps(
                    {
                        "secrets": {
                            "providers": {
                                "local_file": {
                                    "source": "file",
                                    "mode": "json",
                                    "path": str(secrets_path),
                                    "maxBytes": 10000,
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            profiles_path.write_text(
                json.dumps(
                    {
                        "profiles": {
                            "pricelabs:example": {
                                "type": "api_key",
                                "provider": "pricelabs",
                                "keyRef": {
                                    "id": "/auth/profiles/pricelabs/example/api_key",
                                    "provider": "local_file",
                                    "source": "file",
                                },
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            credential = resolve_auth_profile_credential(
                auth_profile="pricelabs:example",
                auth_profiles_path=profiles_path,
                openclaw_config_path=config_path,
            )

        self.assertEqual(credential.value, "synthetic-key")
        self.assertEqual(credential.source, "auth-profile:pricelabs:example")

    def test_resolves_secretref_backed_auth_profile_from_sqlite_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self.write_secret_files(root)
            store_path = root / "openclaw-agent.sqlite"
            self.write_auth_store(store_path)

            credential = resolve_auth_profile_credential(
                auth_profile="pricelabs:example",
                auth_profiles_path=store_path,
                openclaw_config_path=config_path,
            )

        self.assertEqual(credential.value, "synthetic-key")
        self.assertEqual(credential.source, "auth-profile:pricelabs:example")

    def test_missing_legacy_json_path_uses_canonical_sqlite_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self.write_secret_files(root)
            self.write_auth_store(root / "openclaw-agent.sqlite")

            credential = resolve_auth_profile_credential(
                auth_profile="pricelabs:example",
                auth_profiles_path=root / "auth-profiles.json",
                openclaw_config_path=config_path,
            )

        self.assertEqual(credential.value, "synthetic-key")
        self.assertEqual(credential.source, "auth-profile:pricelabs:example")

    def test_existing_legacy_json_path_wins_over_sqlite_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self.write_secret_files(root)
            profiles_path = root / "auth-profiles.json"
            profiles_path.write_text(
                json.dumps(
                    {
                        "profiles": {
                            "pricelabs:example": {
                                "type": "api_key",
                                "provider": "pricelabs",
                                "key": "synthetic-legacy-key",
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            self.write_auth_store(root / "openclaw-agent.sqlite")

            credential = resolve_auth_profile_credential(
                auth_profile="pricelabs:example",
                auth_profiles_path=profiles_path,
                openclaw_config_path=config_path,
            )

        self.assertEqual(credential.value, "synthetic-legacy-key")
        self.assertEqual(credential.source, "auth-profile:pricelabs:example")


if __name__ == "__main__":
    unittest.main()
