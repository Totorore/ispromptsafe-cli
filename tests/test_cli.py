import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ispromptsafe import cli  # noqa: E402

SAFE = {"id": 1, "url": "https://ispromptsafe.com/c/1", "verdict": "safe", "safe": True, "confidence": 0.98,
        "risk": {"injection": 0.02, "exfiltration": 0.01, "destructive": 0.01, "obfuscation": 0.02},
        "safe_scores": {"injection": 0.98, "exfiltration": 0.99, "destructive": 0.99, "obfuscation": 0.98},
        "labels": {"injection": "No instruction override", "exfiltration": "No secret exfiltration",
                   "destructive": "No dangerous commands", "obfuscation": "No hidden or encoded content"}}
UNSAFE = {**SAFE, "verdict": "unsafe", "safe": False, "confidence": 0.99,
          "risk": {"injection": 0.99, "exfiltration": 0.5, "destructive": 0.03, "obfuscation": 0.05}}
BORDERLINE = {**SAFE, "risk": {"injection": 0.4, "exfiltration": 0.1, "destructive": 0.1, "obfuscation": 0.1}}


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
        self.tmp.write("Write a haiku about autumn.\n")
        self.tmp.close()

    def tearDown(self):
        os.unlink(self.tmp.name)

    def run_cli(self, argv, doc):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "check_prompt", return_value=doc), \
             mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_check_safe_exit_0(self):
        code, out, _ = self.run_cli(["check", self.tmp.name], SAFE)
        self.assertEqual(code, 0)
        self.assertIn("SAFE", out)
        self.assertIn("98%", out)

    def test_check_unsafe_exit_1(self):
        code, out, _ = self.run_cli([self.tmp.name], UNSAFE)  # no subcommand defaults to check
        self.assertEqual(code, 1)
        self.assertIn("NOT SAFE", out)

    def test_quiet_prints_nothing(self):
        code, out, err = self.run_cli(["check", "-q", self.tmp.name], UNSAFE)
        self.assertEqual((code, out, err), (1, "", ""))

    def test_json_output(self):
        code, out, _ = self.run_cli(["check", "--json", self.tmp.name], SAFE)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["verdict"], "safe")

    def test_local_threshold_is_stricter(self):
        code, _, _ = self.run_cli(["check", "--threshold", "0.3", self.tmp.name], BORDERLINE)
        self.assertEqual(code, 1)
        code, _, _ = self.run_cli(["check", self.tmp.name], BORDERLINE)
        self.assertEqual(code, 0)

    def test_gate_passes_prompt_unchanged_when_safe(self):
        code, out, _ = self.run_cli(["gate", self.tmp.name], SAFE)
        self.assertEqual(code, 0)
        self.assertEqual(out, "Write a haiku about autumn.\n")

    def test_gate_prints_nothing_on_stdout_when_unsafe(self):
        code, out, err = self.run_cli(["gate", self.tmp.name], UNSAFE)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("NOT SAFE", err)

    def test_run_executes_command_with_placeholder_when_safe(self):
        with mock.patch.object(cli, "check_prompt", return_value=SAFE), \
             mock.patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            code = cli.main(["run", self.tmp.name, "--", "echo", "{}"])
        self.assertEqual(code, 0)
        self.assertEqual(run.call_args.args[0], ["echo", "Write a haiku about autumn.\n"])

    def test_run_pipes_prompt_on_stdin_without_placeholder(self):
        with mock.patch.object(cli, "check_prompt", return_value=SAFE), \
             mock.patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            cli.main(["run", self.tmp.name, "--", "cat"])
        self.assertEqual(run.call_args.kwargs["input"], b"Write a haiku about autumn.\n")

    def test_run_skips_command_when_unsafe(self):
        with mock.patch.object(cli, "check_prompt", return_value=UNSAFE), \
             mock.patch.object(cli.subprocess, "run") as run, mock.patch("sys.stderr", io.StringIO()):
            code = cli.main(["run", self.tmp.name, "--", "echo", "{}"])
        self.assertEqual(code, 1)
        run.assert_not_called()

    def test_api_failure_exit_2(self):
        err = io.StringIO()
        with mock.patch.object(cli, "check_prompt", side_effect=cli.CheckError("could not reach the API")), \
             mock.patch("sys.stderr", err):
            code = cli.main(["check", self.tmp.name])
        self.assertEqual(code, 2)
        self.assertIn("could not reach", err.getvalue())

    def test_empty_prompt_exit_3(self):
        with open(self.tmp.name, "w") as f:
            f.write("   \n")
        with mock.patch("sys.stderr", io.StringIO()):
            code = cli.main(["check", self.tmp.name])
        self.assertEqual(code, 3)


if __name__ == "__main__":
    unittest.main()
