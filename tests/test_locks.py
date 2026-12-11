import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import locks

SUFFIX = " Use only when named."
CONFIG = {"playbooks": {"plugin": "pstack", "sets": "sets"}, "descriptionSuffix": SUFFIX}
LOCK_LINE = "disable-model-invocation: true\n"


def skill(name, body="Body.", description="Does a thing."):
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n"


def write_tree(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def strict_set(*skills):
    return json.dumps({"name": "strict", "stages": [{"routes": [{"steps": [{"id": name, "skill": name} for name in skills]}]}]})


class Fixture(unittest.TestCase):
    def plugin(self, files):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_tree(root, files)
        return root

    def follow(self, files, roots):
        root = self.plugin({f"skills/{name}/SKILL.md" if "/" not in name else name: text for name, text in files.items()})
        return root, locks.follow(root, set(roots), CONFIG)

    def frontmatter(self, root, name):
        return (root / f"skills/{name}/SKILL.md").read_text().split("---\n")[1]


class Follow(Fixture):
    def test_a_named_skill_is_open_and_says_when_to_use_it(self):
        root, outcome = self.follow({"tdd": skill("tdd")}, {"tdd"})
        self.assertEqual(self.frontmatter(root, "tdd"), "name: tdd\ndescription: Does a thing. Use only when named.\n")
        self.assertEqual((outcome.opened, outcome.closed, outcome.problems), (["tdd"], [], []))

    def test_a_skill_reached_only_through_a_mention_is_open(self):
        files = {"arena": skill("arena", "Run the **swarm** skill."), "swarm": skill("swarm", "Then `/judge` it."), "judge": skill("judge")}
        root, outcome = self.follow(files, {"arena"})
        self.assertEqual(outcome.startable, {"arena", "swarm", "judge"})
        self.assertNotIn(LOCK_LINE, self.frontmatter(root, "judge"))
        self.assertTrue(self.frontmatter(root, "judge").endswith("Use only when named.\n"))

    def test_an_unnamed_unmentioned_skill_is_reserved_for_the_user(self):
        root, outcome = self.follow({"tdd": skill("tdd"), "bro": skill("bro")}, {"tdd"})
        self.assertEqual(self.frontmatter(root, "bro"), "name: bro\ndescription: Does a thing.\n" + LOCK_LINE)
        self.assertEqual((outcome.reserved, outcome.closed), ({"bro"}, ["bro"]))

    def test_a_second_run_changes_nothing(self):
        files = {"tdd": skill("tdd", "Use `bro`."), "bro": skill("bro"), "why": skill("why")}
        root, _ = self.follow(files, {"tdd"})
        before = {path: path.read_bytes() for path in root.rglob("SKILL.md")}
        outcome = locks.follow(root, {"tdd"}, CONFIG)
        self.assertEqual(outcome.changed(), [])
        self.assertEqual(before, {path: path.read_bytes() for path in root.rglob("SKILL.md")})
        self.assertEqual(self.frontmatter(root, "tdd").count("Use only when named."), 1)

    def test_a_skill_the_sets_drop_is_reserved_again_and_loses_the_sentence(self):
        root, _ = self.follow({"tdd": skill("tdd"), "bro": skill("bro")}, {"tdd", "bro"})
        outcome = locks.follow(root, {"tdd"}, CONFIG)
        self.assertEqual(self.frontmatter(root, "bro"), "name: bro\ndescription: Does a thing.\n" + LOCK_LINE)
        self.assertEqual(outcome.closed, ["bro"])

    def test_a_skill_upstream_reserved_opens_when_a_set_names_it(self):
        reserved = skill("tdd").replace("---\n\n", LOCK_LINE + "---\n\n")
        root, _ = self.follow({"tdd": reserved + LOCK_LINE}, {"tdd"})
        self.assertNotIn(LOCK_LINE, self.frontmatter(root, "tdd"))
        self.assertTrue((root / "skills/tdd/SKILL.md").read_text().endswith("Body.\n" + LOCK_LINE))

    def test_the_sentence_fits_every_way_a_description_is_written(self):
        for written, expected in (
            ('"Write it."', '"Write it. Use only when named."'),
            ("'Write it.'", "'Write it. Use only when named.'"),
            ("Write it", "Write it. Use only when named."),
            ('"Use for /tdd"', '"Use for /tdd. Use only when named."'),
        ):
            root, _ = self.follow({"tdd": skill("tdd", description=written)}, {"tdd"})
            self.assertIn(f"description: {expected}\n", self.frontmatter(root, "tdd"))

    def test_a_description_that_spans_lines_needs_a_person(self):
        root, outcome = self.follow({"tdd": skill("tdd", description=">\n  Write\n  it."), "bro": skill("bro", description=">\n  Say\n  it.")}, {"tdd"})
        self.assertEqual(outcome.problems, ["tdd has no one-line description"])
        self.assertIn(LOCK_LINE, self.frontmatter(root, "bro"))

    def test_a_set_naming_a_skill_the_plugin_lacks_needs_a_person(self):
        _, outcome = self.follow({"tdd": skill("tdd")}, {"tdd", "gone"})
        self.assertEqual(outcome.problems, ["a playbook names gone, which this plugin does not ship"])

    def test_a_path_into_a_reserved_skill_leaves_it_reserved(self):
        files = {"arena": skill("arena", "Pick the level per the file [`../mode/SKILL.md`](../mode/SKILL.md#subagents)."), "mode": skill("mode")}
        _, outcome = self.follow(files, {"arena"})
        self.assertEqual((outcome.startable, outcome.reserved), ({"arena"}, {"mode"}))

    def test_a_subagent_passes_on_what_it_mentions(self):
        files = {
            "no-comments": skill("no-comments", 'Spawn `Agent` with `subagent_type: "pstack:sicko"`.'),
            "agents/sicko.md": "Run `/why` on the symbol.\n",
            "why": skill("why"),
            "how": skill("how"),
        }
        _, outcome = self.follow(files, {"no-comments"})
        self.assertEqual((outcome.startable, outcome.reserved), ({"no-comments", "why"}, {"how"}))

    def test_a_playbook_file_counts_and_a_reference_table_does_not(self):
        files = {
            "mode": skill("mode"),
            "skills/mode/playbooks/feature.md": "2. `architect` for the shape.\n",
            "skills/mode/references/codex-tools.md": "| `recall` | Pass the transcript. |\n",
            "architect": skill("architect"),
            "recall": skill("recall"),
        }
        _, outcome = self.follow(files, {"mode"})
        self.assertEqual((outcome.startable, outcome.reserved), ({"mode", "architect"}, {"recall"}))

    def test_reserved_skills_no_one_can_start_and_hooks_that_name_them_are_reported(self):
        hidden = skill("principle-x").replace("---\n\n", "user-invocable: false\n---\n\n")
        files = {"tdd": skill("tdd"), "principle-x": hidden, "hooks/start.md": "Invoke the `pstack:principle-x` skill, or `pstack:tdd`.\n"}
        _, outcome = self.follow(files, {"tdd"})
        self.assertEqual(len(outcome.notes), 2)
        self.assertIn("nobody can start them", outcome.notes[0])
        self.assertEqual(outcome.notes[1], "hooks/start.md names reserved skills: principle-x")


class Mentioned(unittest.TestCase):
    NAMES = {"arena", "how", "why", "tdd", "poteto-mode", "thermo-nuclear-review", "principle-fix-root-causes", "principle-prove-it-works"}

    def mentioned(self, text):
        return locks.mentioned(text, self.NAMES, "pstack:")

    def test_the_forms_that_send_an_agent_to_a_skill(self):
        for text, expected in (
            ("enter `pstack:tdd`, `pstack:how`.", {"tdd", "how"}),
            ("run the **arena** skill instead", {"arena"}),
            ("Companion to `how` and `why`.", {"how", "why"}),
            ("run `/why` on it, or /how.", {"why", "how"}),
            ("Use for /arena, 'arena this'", {"arena"}),
            ("the pstack [`/tdd`](../tdd/SKILL.md) skill", {"tdd"}),
            ("Each leaf is the **principle-<title>** skill.", {"principle-fix-root-causes", "principle-prove-it-works"}),
            ("per the **prove-it-works** principle skill.", {"principle-prove-it-works"}),
        ):
            self.assertEqual(self.mentioned(text), expected, text)

    def test_what_is_only_a_word_a_path_or_a_role(self):
        for text in (
            "say what was rejected and why, and how to check",
            "load the poteto-mode skill and follow it",
            "per the Subagents section of the file [`../poteto-mode/SKILL.md`](../poteto-mode/SKILL.md#subagents)",
            "run the [how](../how/SKILL.md) on it",
            "read the [platform mapping](../poteto-mode/references/codex-tools.md)",
            "a file whose path ends in `skills/poteto-mode/SKILL.md`",
            "from the `arena runners` line",
            "the **Arena** playbook, not `arena-judge`",
            "write `pstack:<skill>` or `<name>`",
            "see playbooks/tdd.md and src/how/index.ts",
            "the **prove-it-works** principles, or a principle-wise **Arena**",
        ):
            self.assertEqual(self.mentioned(text), set(), text)


class Carry(unittest.TestCase):
    def test_an_upstream_file_takes_the_local_lock_state(self):
        upstream = skill("tdd", description="Reworded.")
        opened, _ = locks.in_lock_state(skill("tdd"), True, SUFFIX)
        reserved, _ = locks.in_lock_state(skill("tdd"), False, SUFFIX)
        self.assertEqual(locks.carry(opened, upstream, SUFFIX), skill("tdd", description="Reworded. Use only when named."))
        self.assertEqual(locks.carry(reserved, upstream, SUFFIX), upstream.replace("---\n\n", LOCK_LINE + "---\n\n"))

    def test_a_file_this_script_never_touched_leaves_upstream_as_it_is(self):
        upstream = skill("tdd", description="Reworded.")
        self.assertEqual(locks.carry(skill("tdd"), upstream, SUFFIX), upstream)


class Settle(Fixture):
    def test_a_skill_that_arrived_since_is_reserved_unless_an_open_skill_mentions_it(self):
        root, _ = self.follow({"tdd": skill("tdd"), "bro": skill("bro")}, {"tdd"})
        write_tree(root, {
            "skills/tdd/SKILL.md": (root / "skills/tdd/SKILL.md").read_text() + "Then run the **prove** skill.\n",
            "skills/prove/SKILL.md": skill("prove"),
            "skills/stray/SKILL.md": skill("stray"),
        })
        outcome = locks.settle(root, CONFIG)
        self.assertEqual((outcome.opened, outcome.closed), (["prove"], ["stray"]))
        self.assertEqual(outcome.startable, {"tdd", "prove"})


class Main(Fixture):
    def run_main(self, files, sets):
        root = self.plugin(files | {f"sets/{name}.json": text for name, text in sets.items()})
        manifests = (root / "claude.json", root / "codex.json")
        for path in manifests:
            path.write_text('{"version": "1.2.3"}')
        (root / "locks.json").write_text(json.dumps(CONFIG))
        output = io.StringIO()
        patched = mock.patch.multiple(locks, PLUGIN=root, CONFIG=root / "locks.json", MANIFESTS=manifests)
        with patched, contextlib.redirect_stdout(output):
            try:
                locks.main(["--sets", str(root / "sets")])
                code = 0
            except SystemExit as stop:
                code = stop.code
        return code, output.getvalue(), json.loads(manifests[0].read_text())["version"]

    def test_a_run_that_changes_skills_raises_the_version_and_the_next_does_not(self):
        files = {"skills/tdd/SKILL.md": skill("tdd"), "skills/bro/SKILL.md": skill("bro")}
        sets = {"strict": strict_set("pstack:tdd", "matt:bro")}
        code, output, version = self.run_main(files, sets)
        self.assertEqual((code, version), (0, "1.2.4"))
        self.assertIn("Sets strict: 1 skills open, 1 reserved for the user, plugin version 1.2.4", output)

    def test_a_problem_exits_2_with_the_reason_on_stdout(self):
        code, output, _ = self.run_main({"skills/tdd/SKILL.md": skill("tdd")}, {"strict": strict_set("pstack:gone")})
        self.assertEqual(code, 2)
        self.assertIn("a playbook names gone, which this plugin does not ship", output)

    def test_a_folder_without_sets_is_a_failure_that_reserves_nothing(self):
        root = self.plugin({"skills/tdd/SKILL.md": skill("tdd")})
        with self.assertRaises(locks.LocksError):
            locks.read_sets(root / "sets", "pstack:")


class RealPlugin(unittest.TestCase):
    """The committed plugin/ keeps the two promises a sync or a hand edit could break."""

    def setUp(self):
        self.config = locks.load_config()
        self.skills, self.said = locks.read_plugin(locks.PLUGIN)
        self.states = {name: locks.lock_state(locks.read_text(path), self.config["descriptionSuffix"]) for name, path in self.skills.items()}

    def test_every_skill_is_either_open_with_the_sentence_or_reserved(self):
        self.assertEqual([name for name, state in self.states.items() if state is None], [])

    def test_no_open_skill_mentions_a_reserved_one(self):
        prefix = self.config["playbooks"]["plugin"] + ":"
        startable = {name for name, state in self.states.items() if state}
        stranded = {
            name: sorted(reached)
            for name in sorted(startable)
            if (reached := locks.reachable({name}, self.said, prefix) & self.skills.keys() - startable)
        }
        self.assertEqual(stranded, {})


if __name__ == "__main__":
    unittest.main()
