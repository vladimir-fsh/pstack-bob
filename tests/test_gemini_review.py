import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

RUNNER = Path(__file__).resolve().parents[1] / "plugin/scripts/gemini_review.py"
INIT = '{"type":"system","subtype":"init","model":"gemini-4-neon"}'
RESULT = '{"type":"result","subtype":"success","result":"reviewed"}'


class GeminiReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.result = self.root / "result"
        (self.root / "brief").write_text("Review the change")

    def run_grok(self, script, *options):
        grok = self.root / "grok"
        grok.write_text('#!/bin/sh\nset -eu\nprintf "%s\\n" "$@" > arguments\n' + script)
        grok.chmod(0o755)
        return subprocess.run(
            [sys.executable, RUNNER, "--workspace", self.root, "--brief", self.root / "brief",
             "--result", self.result, "--idle-seconds", "1", *options],
            env={**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}"},
            capture_output=True, text=True, timeout=8,
        )

    def test_partial_events_extend_review_beyond_idle_limit(self):
        run = self.run_grok(f"""echo '{INIT}'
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
        self.assertIn("--include-partial-messages", args)
        self.assertEqual(args[args.index("--model") + 1], "gemini-4-neon")
        self.assertEqual(args[args.index("--reasoning-effort") + 1], "high")
        self.assertEqual(args[args.index("--prompt-file") + 1], str((self.root / "brief").resolve()))
        self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep")
        self.assertEqual(args[args.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(run.stdout.splitlines(), [INIT, '{"type":"thinking"}', '{"type":"tool_call"}', RESULT])
        self.assertEqual(self.result.read_text(), "reviewed")

    def test_worktree_requires_sandbox_and_auto_review(self):
        run = self.run_grok(f"echo '{INIT}'\necho '{RESULT}'", "--worktree")
        self.assertEqual(run.returncode, 0, run.stderr)
        args = (self.root / "arguments").read_text().splitlines()
        self.assertEqual(args[args.index("--sandbox") + 1], "enabled")
        self.assertEqual(args[args.index("--permission-mode") + 1], "auto")

    def test_stalled_partial_line_times_out_and_keeps_progress(self):
        run = self.run_grok(f"""echo '{INIT}'
printf '{{"type":'
sleep 20
""")
        self.assertEqual(run.returncode, 124, run.stderr)
        self.assertIn("idle", run.stderr)
        self.assertIn(INIT, run.stdout)
        self.assertFalse(self.result.exists())

    def test_failed_reviews_never_publish_a_result(self):
        for script in [f"echo '{INIT}'", f"echo '{INIT}'\necho '{RESULT}'\nexit 2",
                       f"echo '{INIT.replace('neon', 'carbon')}'\necho '{RESULT}'",
                       f"""echo '{INIT}'
echo '{{"type":"error"}}'
echo '{RESULT}'"""]:
            with self.subTest(script=script):
                run = self.run_grok(script)
                self.assertNotEqual(run.returncode, 0)
                self.assertFalse(self.result.exists())
