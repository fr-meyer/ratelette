import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCANNER = ROOT / "scripts/check-nowistay-rest-boundary.py"


class NowistayRestBoundaryTests(unittest.TestCase):
    def test_javascript_module_suffixes_are_scanned(self):
        forbidden = "nowistay__get_calendar_" + "ari"
        for suffix in (".js", ".mjs", ".cjs"):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as directory:
                # A checkout below a directory named "private" must still be scanned.
                root = Path(directory) / "private" / "checkout"
                root.mkdir(parents=True)
                scripts = root / "scripts"
                source = root / "src"
                scripts.mkdir()
                source.mkdir()
                shutil.copy2(SCANNER, scripts / SCANNER.name)
                (source / ("legacy-bridge" + suffix)).write_text(
                    "export const transport = " + repr(forbidden) + ";\n",
                    encoding="utf-8",
                )
                result = subprocess.run(
                    [sys.executable, str(scripts / SCANNER.name)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("forbidden legacy transport fragment", result.stderr)

    def test_deprecated_cli_alias_is_allowed_only_on_compatibility_surfaces(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scripts = root / "scripts"
            source = root / "src" / "ratelette"
            tests = root / "tests"
            scripts.mkdir()
            source.mkdir(parents=True)
            tests.mkdir()
            shutil.copy2(SCANNER, scripts / SCANNER.name)
            (source / "cli.py").write_text(
                'OPTION = "--nowistay-export"\n',
                encoding="utf-8",
            )
            (tests / "test_cli.py").write_text(
                'LEGACY_OPTION = "--nowistay-export"\n',
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(scripts / SCANNER.name)],
                capture_output=True,
                text=True,
                timeout=10,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Nowistay active surfaces are REST-only", result.stdout)

    def test_deprecated_cli_alias_remains_forbidden_off_compatibility_surfaces(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scripts = root / "scripts"
            docs = root / "docs"
            scripts.mkdir()
            docs.mkdir()
            shutil.copy2(SCANNER, scripts / SCANNER.name)
            (docs / "legacy.md").write_text(
                "Use --nowistay-export here.\n",
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(scripts / SCANNER.name)],
                capture_output=True,
                text=True,
                timeout=10,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("forbidden legacy transport fragment", result.stderr)


if __name__ == "__main__":
    unittest.main()
