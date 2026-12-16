import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

RUNNER = Path(__file__).resolve().parents[1] / "plugin/scripts/gemini_review.py"
INIT = '{"type":"system","subtype":"init","model":"Gemini 4 Neon 300K High"}'
RESULT = '{"type":"result","subtype":"success","result":"reviewed"}'


class GeminiReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.result = self.root / "result"
        (self.root / "brief").write_text("Review the change")

    def run_cursor(self, script):
        agent = self.root / "agent"
        agent.write_text('#!/bin/sh\nset -eu\nprintf "%s\\n" "$@" > arguments\n' + script)
        agent.chmod(0o755)
        return subprocess.run(
            [sys.executable, RUNNER, "--workspace", self.root, "--brief", self.root / "brief",
             "--result", self.result, "--idle-seconds", "1"],
            env={**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}"},
            capture_output=True, text=True, timeout=8,
        )

    def test_partial_events_extend_review_beyond_idle_limit(self):
        run = self.run_cursor(f"""echo '{INIT}'
sleep 0.6
echo '{{"type":"thinking"}}'
sleep 0.6
echo '{{"type":"tool_call"}}'
sleep 0.6
echo '{RESULT}'
""")
        self.assertEqual(run.returncode, 0, run.stderr)
        args = (self.root / "arguments").read_text().splitlines()
        self.assertEqual(args[args.index("--output-format") + 1], "stream-json")
        self.assertIn("--stream-partial-output", args)
        self.assertEqual(run.stdout.splitlines(), [INIT, '{"type":"thinking"}', '{"type":"tool_call"}', RESULT])
        self.assertEqual(self.result.read_text(), "reviewed")

    def test_stalled_partial_line_times_out_and_keeps_progress(self):
        run = self.run_cursor(f"""echo '{INIT}'
printf '{{"type":'
sleep 20
""")
        self.assertEqual(run.returncode, 124, run.stderr)
        self.assertIn("idle", run.stderr)
        self.assertIn(INIT, run.stdout)
        self.assertFalse(self.result.exists())

    def test_failed_reviews_never_publish_a_result(self):
        for script in [f"echo '{INIT}'", f"echo '{INIT}'\necho '{RESULT}'\nexit 2",
                       f"echo '{INIT.replace('High', 'Low')}'\necho '{RESULT}'",
                       f"""echo '{INIT}'
echo '{{"type":"error"}}'
echo '{RESULT}'"""]:
            with self.subTest(script=script):
                run = self.run_cursor(script)
                self.assertNotEqual(run.returncode, 0)
                self.assertFalse(self.result.exists())
