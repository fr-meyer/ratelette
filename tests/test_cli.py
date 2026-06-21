import contextlib
import io
import json
import unittest

from ratelette.cli import main


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(args)
        return code, stdout.getvalue()

    def test_snapshot_is_read_only_json(self):
        code, output = self.run_cli("snapshot", "--listing", "demo-listing", "--format", "json")

        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["command"], "snapshot")
        self.assertEqual(payload["mode"], "read-only")
        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["listing"], "demo-listing")

    def test_all_planned_commands_are_available(self):
        for command in ("snapshot", "analyze", "plan", "diff"):
            with self.subTest(command=command):
                code, output = self.run_cli(command)

                self.assertEqual(code, 0)
                self.assertIn(f"Ratelette {command}", output)
                self.assertIn("Writes enabled: no", output)

    def test_apply_command_does_not_exist(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            main(("apply",))

        self.assertNotEqual(raised.exception.code, 0)
        self.assertIn("invalid choice", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
