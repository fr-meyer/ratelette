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
                root = Path(directory)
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


if __name__ == "__main__":
    unittest.main()
