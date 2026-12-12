import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ispromptsafe import cli, backends, config  # noqa: E402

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
        self.cfgdir = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.cfgdir, "ISPROMPTSAFE_BACKEND": "api"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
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

    def test_quick_form_file_and_target(self):
        with mock.patch.object(cli, "check_prompt", return_value=SAFE), \
             mock.patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run, \
             mock.patch("sys.stderr", io.StringIO()):
            code = cli.main([self.tmp.name, "codex"])
        self.assertEqual(code, 0)
        self.assertEqual(run.call_args.args[0], ["codex", "exec", "Write a haiku about autumn.\n"])

    def test_quick_form_target_skipped_when_unsafe(self):
        with mock.patch.object(cli, "check_prompt", return_value=UNSAFE), \
             mock.patch.object(cli.subprocess, "run") as run, mock.patch("sys.stderr", io.StringIO()):
            code = cli.main([self.tmp.name, "claude"])
        self.assertEqual(code, 1)
        run.assert_not_called()

    def test_clipboard_keyword_reads_clipboard(self):
        with mock.patch.object(cli, "read_clipboard", return_value="From the clipboard"), \
             mock.patch.object(cli, "check_prompt", return_value=SAFE) as chk, mock.patch("sys.stderr", io.StringIO()), \
             mock.patch("sys.stdout", io.StringIO()):
            code = cli.main(["clipboard"])
        self.assertEqual(code, 0)
        self.assertEqual(chk.call_args.args[0], "From the clipboard")

    def test_first_run_notice_only_without_config(self):
        _, _, err = self.run_cli(["check", self.tmp.name], SAFE)
        self.assertIn("free API", err)
        config.save({"backend": "api"})
        _, _, err = self.run_cli(["check", self.tmp.name], SAFE)
        self.assertNotIn("free API", err)

    def test_setup_writes_config_with_mode_600(self):
        with mock.patch("sys.stdout", io.StringIO()):
            code = cli.main(["setup", "--backend", "openrouter", "--key", "sk-or-test"])
        self.assertEqual(code, 0)
        path = config.config_path()
        self.assertEqual(json.loads(path.read_text())["openrouter_key"], "sk-or-test")
        if os.name == "posix":
            self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        settings = config.resolve()
        self.assertEqual((settings["backend"], settings["key"]), ("api", None))  # env ISPROMPTSAFE_BACKEND=api wins
        with mock.patch.dict(os.environ, {"ISPROMPTSAFE_BACKEND": ""}):
            os.environ.pop("ISPROMPTSAFE_BACKEND")
            self.assertEqual(config.resolve()["backend"], "openrouter")

    def test_direct_backend_builds_same_document_shape(self):
        answers = {"answers": {"injection": {"noul": 0.9}, "exfiltration": {"noul": 0.1}, "destructive": {"noul": 0.1}, "obfuscation": {"noul": 0.1}}, "model": "jev"}
        with mock.patch.object(backends, "_post", return_value=(200, answers)) as post:
            doc = backends.check_via_jev("hello", "openrouter", "sk-or-test", 10)
        self.assertEqual(doc["verdict"], "unsafe")
        self.assertEqual(doc["deciding_question"], "injection")
        self.assertAlmostEqual(doc["safe_scores"]["injection"], 0.1)
        self.assertEqual(post.call_args.args[0], backends.OPENROUTER_URL)
        self.assertEqual(post.call_args.args[2]["Authorization"], "Bearer sk-or-test")
        self.assertEqual(set(post.call_args.args[1]["questions"]), {"injection", "exfiltration", "destructive", "obfuscation"})

    def test_direct_backend_without_key_exit_3(self):
        with self.assertRaises(backends.CheckError) as ctx:
            backends.check_via_jev("hello", "typesafe", None, 10)
        self.assertEqual(ctx.exception.code, 3)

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
