import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import locks
import sync

SUFFIX = " Use only when named."
LOCKS = {"playbooks": {"plugin": "pstack"}, "descriptionSuffix": SUFFIX}
LOCK_LINE = "disable-model-invocation: true\n"
RULES, _ = sync.load_rules({"substitutions": [{"pattern": "Task", "replacement": "Agent", "rationale": "tool name"}]})


def write_tree(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class SyncCase(unittest.TestCase):
    def run_sync(self, old, new, local):
        scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, files in (("old", old), ("new", new), ("local", local)):
            (scratch / name).mkdir()
            write_tree(scratch / name, files)
        report = sync.Report()
        sync.sync_tree(scratch / "old", scratch / "new", scratch / "local", RULES, ["docs/"], "pstack", report, SUFFIX)
        return report, scratch / "local"


class SyncTree(SyncCase):
    def test_an_untouched_file_takes_upstream_in_translation(self):
        report, local = self.run_sync({"a.md": "Use Task.\n"}, {"a.md": "Use Task now.\n"}, {"a.md": "Use Agent.\n"})
        self.assertEqual((local / "a.md").read_text(), "Use Agent now.\n")
        self.assertEqual(report.updated, ["pstack/a.md"])

    def test_a_local_edit_survives_an_upstream_change_elsewhere(self):
        old = {"a.md": "one\n\ntwo\n\nthree\n"}
        new = {"a.md": "one\n\ntwo\n\nthree, changed\n"}
        report, local = self.run_sync(old, new, {"a.md": "one, ours\n\ntwo\n\nthree\n"})
        self.assertEqual((local / "a.md").read_text(), "one, ours\n\ntwo\n\nthree, changed\n")
        self.assertEqual(report.merged, ["pstack/a.md"])

    def test_both_sides_changing_one_line_is_a_conflict(self):
        report, local = self.run_sync({"a.md": "one\n"}, {"a.md": "one, theirs\n"}, {"a.md": "one, ours\n"})
        self.assertEqual(report.conflicts, ["pstack/a.md"])
        self.assertIn("<<<<<<< ours", (local / "a.md").read_text())

    def test_upstream_adds_and_removes_files(self):
        report, local = self.run_sync({"gone.md": "x\n"}, {"new.md": "Task\n"}, {"gone.md": "x\n"})
        self.assertFalse((local / "gone.md").exists())
        self.assertEqual((local / "new.md").read_text(), "Agent\n")
        self.assertEqual((report.added, report.removed), (["pstack/new.md"], ["pstack/gone.md"]))

    def test_a_locally_edited_file_outlives_its_upstream_deletion(self):
        report, local = self.run_sync({"a.md": "x\n"}, {}, {"a.md": "x, ours\n"})
        self.assertTrue((local / "a.md").exists())
        self.assertEqual(len(report.kept), 1)

    def test_excluded_paths_and_port_only_files_are_left_alone(self):
        report, local = self.run_sync({"docs/a.md": "x\n"}, {"docs/a.md": "y\n"}, {"ours.md": "z\n"})
        self.assertEqual(report.changed(), [])
        self.assertEqual((local / "ours.md").read_text(), "z\n")


def skill(description, body="Body."):
    return f"---\nname: skill\ndescription: {description}\n---\n\n{body}\n"


class SyncTreeWithLocks(SyncCase):
    """plugin/ carries the lock line and the description sentence; upstream never has them."""

    def locked(self, files, startable):
        scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_tree(scratch, files)
        locks.follow(scratch, set(startable), LOCKS)
        return {name: (scratch / name).read_text() for name in files}

    def test_upstream_rewording_a_description_is_no_conflict_and_keeps_each_lock(self):
        old = {"skills/tdd/SKILL.md": skill("Old words."), "skills/bro/SKILL.md": skill("Old words.")}
        new = {"skills/tdd/SKILL.md": skill("New words."), "skills/bro/SKILL.md": skill("New words.")}
        report, local = self.run_sync(old, new, self.locked(old, {"tdd"}))
        self.assertEqual((report.conflicts, report.merged), ([], []))
        self.assertEqual(report.updated, ["pstack/skills/bro/SKILL.md", "pstack/skills/tdd/SKILL.md"])
        self.assertEqual((local / "skills/tdd/SKILL.md").read_text(), skill("New words. Use only when named."))
        self.assertEqual((local / "skills/bro/SKILL.md").read_text(), skill("New words.").replace("---\n\n", LOCK_LINE + "---\n\n"))

    def test_a_local_edit_still_merges_beside_the_lock(self):
        old = {"skills/bro/SKILL.md": skill("Old words.", "one\n\ntwo\n\nthree")}
        new = {"skills/bro/SKILL.md": skill("New words.", "one\n\ntwo\n\nthree, changed")}
        local = {name: text.replace("one\n", "one, ours\n") for name, text in self.locked(old, set()).items()}
        report, local = self.run_sync(old, new, local)
        self.assertEqual((report.conflicts, report.merged), ([], ["pstack/skills/bro/SKILL.md"]))
        expected = skill("New words.", "one, ours\n\ntwo\n\nthree, changed").replace("---\n\n", LOCK_LINE + "---\n\n")
        self.assertEqual((local / "skills/bro/SKILL.md").read_text(), expected)

    def test_upstream_reserving_a_skill_itself_does_not_close_one_the_sets_opened(self):
        old = {"skills/tdd/SKILL.md": skill("Old words.")}
        new = {"skills/tdd/SKILL.md": skill("Old words.").replace("---\n\n", LOCK_LINE + "---\n\n")}
        local = self.locked(old, {"tdd"})
        report, after = self.run_sync(old, new, local)
        self.assertEqual(report.changed(), [])
        self.assertEqual((after / "skills/tdd/SKILL.md").read_text(), local["skills/tdd/SKILL.md"])

    def test_a_skill_that_arrives_is_reserved_unless_an_open_skill_mentions_it(self):
        old = {"skills/tdd/SKILL.md": skill("Test first.")}
        new = {
            "skills/tdd/SKILL.md": skill("Test first.", "Then run the **prove** skill."),
            "skills/prove/SKILL.md": skill("Prove it."),
            "skills/stray/SKILL.md": skill("Wander."),
        }
        report, local = self.run_sync(old, new, self.locked(old, {"tdd"}))
        self.assertEqual(report.conflicts, [])
        settled = locks.settle(local, LOCKS)
        self.assertEqual((settled.opened, settled.closed, settled.problems), (["prove"], ["stray"], []))
        self.assertEqual((local / "skills/prove/SKILL.md").read_text(), skill("Prove it. Use only when named."))
        self.assertIn(LOCK_LINE, (local / "skills/stray/SKILL.md").read_text())

    def test_the_check_passes_on_a_locked_tree_after_a_sync(self):
        old = {"skills/tdd/SKILL.md": skill("Old words."), "skills/bro/SKILL.md": skill("Old words.")}
        new = {"skills/tdd/SKILL.md": skill("New words."), "skills/bro/SKILL.md": skill("New words."), "skills/new/SKILL.md": skill("New.")}
        _, local = self.run_sync(old, new, self.locked(old, {"tdd"}))
        locks.settle(local, LOCKS)
        manifests = (local / "claude.json", local / "codex.json")
        write_tree(local, {path.name: '{"version": "1.0.0"}' for path in manifests})
        with mock.patch.multiple(sync, PLUGIN=local, ROOT=local), mock.patch.object(locks, "MANIFESTS", manifests):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                sync.check()
        self.assertIn("no unresolved conflicts", output.getvalue())


class PointerToAReservedSkill(SyncCase):
    """Upstream sends readers to a section of poteto-mode by the skill's name; this plugin sends them to the file."""

    UPSTREAM = "Pick each subagent's reasoning level for the job, per the Subagents section of the **poteto-mode** skill."

    def setUp(self):
        self.rules, _ = sync.load_rules(sync.read_json(sync.RULES))

    def test_the_rule_turns_the_name_into_a_path_that_is_no_mention(self):
        ours = sync.translate(self.UPSTREAM, self.rules, "skills/swarm/SKILL.md")
        self.assertIn("](../poteto-mode/SKILL.md#subagents)", ours)
        self.assertEqual(locks.mentioned(self.UPSTREAM, {"poteto-mode"}, "pstack:"), {"poteto-mode"})
        self.assertEqual(locks.mentioned(ours, {"poteto-mode"}, "pstack:"), set())

    def test_the_rule_leaves_files_where_that_path_would_not_resolve(self):
        self.assertEqual(sync.translate(self.UPSTREAM, self.rules, "skills/poteto-mode/playbooks/feature.md"), self.UPSTREAM)

    def test_a_sync_keeps_the_path_while_upstream_keeps_writing_the_name(self):
        old = {"skills/swarm/SKILL.md": skill("Fan out.", f"one\n\n{self.UPSTREAM}\n\nthree")}
        new = {"skills/swarm/SKILL.md": skill("Fan out wider.", f"one\n\n{self.UPSTREAM}\n\nthree, changed")}
        ours = sync.translate(self.UPSTREAM, self.rules, "skills/swarm/SKILL.md")
        local = {"skills/swarm/SKILL.md": skill("Fan out. Use only when named.", f"one\n\n{ours}\n\nthree")}
        scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, files in (("old", old), ("new", new), ("local", local)):
            write_tree(scratch / name, files)
        report = sync.Report()
        sync.sync_tree(scratch / "old", scratch / "new", scratch / "local", self.rules, [], "pstack", report, SUFFIX)
        self.assertEqual((report.conflicts, report.merged, report.updated), ([], [], ["pstack/skills/swarm/SKILL.md"]))
        expected = skill("Fan out wider. Use only when named.", f"one\n\n{ours}\n\nthree, changed")
        self.assertEqual((scratch / "local/skills/swarm/SKILL.md").read_text(), expected)


if __name__ == "__main__":
    unittest.main()
