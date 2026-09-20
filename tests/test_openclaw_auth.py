import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from ratelette.openclaw_auth import resolve_auth_profile_credential


class OpenClawAuthTests(unittest.TestCase):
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
                                "pricelabs:le-reubell": {
                                    "type": "api_key",
                                    "provider": "pricelabs",
                                    "keyRef": {
                                        "id": "/auth/profiles/pricelabs/le-reubell/api_key",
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
                                "le-reubell": {
                                    "api_key": "super-secret",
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
                                    "le-reubell": {
                                        "api_key": "super-secret",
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
                            "pricelabs:le-reubell": {
                                "type": "api_key",
                                "provider": "pricelabs",
                                "keyRef": {
                                    "id": "/auth/profiles/pricelabs/le-reubell/api_key",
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
                auth_profile="pricelabs:le-reubell",
                auth_profiles_path=profiles_path,
                openclaw_config_path=config_path,
            )

        self.assertEqual(credential.value, "super-secret")
        self.assertEqual(credential.source, "auth-profile:pricelabs:le-reubell")

    def test_resolves_secretref_backed_auth_profile_from_sqlite_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self.write_secret_files(root)
            store_path = root / "openclaw-agent.sqlite"
            self.write_auth_store(store_path)

            credential = resolve_auth_profile_credential(
                auth_profile="pricelabs:le-reubell",
                auth_profiles_path=store_path,
                openclaw_config_path=config_path,
            )

        self.assertEqual(credential.value, "super-secret")
        self.assertEqual(credential.source, "auth-profile:pricelabs:le-reubell")

    def test_missing_legacy_json_path_uses_canonical_sqlite_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self.write_secret_files(root)
            self.write_auth_store(root / "openclaw-agent.sqlite")

            credential = resolve_auth_profile_credential(
                auth_profile="pricelabs:le-reubell",
                auth_profiles_path=root / "auth-profiles.json",
                openclaw_config_path=config_path,
            )

        self.assertEqual(credential.value, "super-secret")
        self.assertEqual(credential.source, "auth-profile:pricelabs:le-reubell")

    def test_existing_legacy_json_path_wins_over_sqlite_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self.write_secret_files(root)
            profiles_path = root / "auth-profiles.json"
            profiles_path.write_text(
                json.dumps(
                    {
                        "profiles": {
                            "pricelabs:le-reubell": {
                                "type": "api_key",
                                "provider": "pricelabs",
                                "key": "legacy-secret",
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            self.write_auth_store(root / "openclaw-agent.sqlite")

            credential = resolve_auth_profile_credential(
                auth_profile="pricelabs:le-reubell",
                auth_profiles_path=profiles_path,
                openclaw_config_path=config_path,
            )

        self.assertEqual(credential.value, "legacy-secret")
        self.assertEqual(credential.source, "auth-profile:pricelabs:le-reubell")


if __name__ == "__main__":
    unittest.main()
