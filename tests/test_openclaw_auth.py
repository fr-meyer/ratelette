import json
import tempfile
import unittest
from pathlib import Path

from ratelette.openclaw_auth import resolve_auth_profile_credential


class OpenClawAuthTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
