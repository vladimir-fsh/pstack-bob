#!/usr/bin/env python3
"""Let the playbook sets decide which skills of plugin/ an agent may start.

A skill that a set names as pstack:<skill> stays open, and so does every skill
an open one mentions, however long the chain. Its description gains a sentence
saying when to use it. Every other skill carries disable-model-invocation, so
only the user can start it.

The chain has to be complete because of what the flag does in Claude Code. A
reserved skill is left out of the list the agent sees and the Skill tool
refuses it, with an order not to do its work some other way. An agent sent to a
reserved skill by an open one therefore stops and asks the user.

A mention is a skill's name written as pstack:<name>, **<name>**, `<name>` or
/<name>, and a principle's as **<title>** principle, the way pstack sends an
agent to principle-<title>. A name with a placeholder, such as **principle-<title>**, mentions
every skill it fits. Two things are no mention. A path, such as
[`../poteto-mode/SKILL.md`](../poteto-mode/SKILL.md#subagents), is a file to
read, and reading is never refused: an open skill reaches a reserved skill's
text that way without opening it. A name in plain prose is a word, as how, why
and correct are.

The text that counts is a skill's SKILL.md and its other Markdown files outside
references/, which hold tables for other runtimes and lines for the user to
type. A subagent under agents/ passes on what it mentions to whichever skill
names it. The hooks are not callers: the sets decide, and the report says when a
hook names a reserved skill.

Codex ignores the flag. It hides a skill whose agents/openai.yaml sets
policy.allow_implicit_invocation to false, a file this script does not write.
"""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "locks.json"
PLUGIN = ROOT / "plugin"
MANIFESTS = (PLUGIN / ".claude-plugin/plugin.json", PLUGIN / ".codex-plugin/plugin.json")
FRONTMATTER = re.compile(r"\A---\r?\n(.*?\r?\n)---\r?\n", re.DOTALL)
LOCK = re.compile(r"^disable-model-invocation:[ \t]*true[ \t]*\r?\n", re.MULTILINE)
HIDDEN_FROM_USER = re.compile(r"^user-invocable:[ \t]*false[ \t]*$", re.MULTILINE)
DESCRIPTION = re.compile(r"^description:[ \t]*(\S.*?)[ \t]*$", re.MULTILINE)
# A suffix made of these characters needs no escaping in any YAML scalar style.
PLAIN_SUFFIX = re.compile(r"[A-Za-z0-9 ,.()-]*")
LOCK_LINE = "disable-model-invocation: true\n"
SENTENCE_END = (".", "!", "?")
NAME = r"[a-z0-9<][a-z0-9<>-]*"
MENTION_FORMS = (
    r"\*\*({name})\*\*",
    r"`/?({name})`",
    r"(?<![\w./<-])/({name})(?![\w/-]|\.\w)",
)
# "the **prove-it-works** principle skill" sends an agent to principle-prove-it-works.
PRINCIPLE_FORM = r"\*\*({name})\*\* principle\b"
PRINCIPLE_PREFIX = "principle-"
PLACEHOLDER = re.compile(r"<[a-z-]+>")
REFERENCE_FOLDER = "references"


class LocksError(Exception):
    pass


@dataclass
class Outcome:
    startable: set[str] = field(default_factory=set)
    reserved: set[str] = field(default_factory=set)
    opened: list[str] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def changed(self):
        return self.opened + self.closed


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_text(path):
    return path.read_bytes().decode("utf-8")


def load_config():
    config = read_json(CONFIG)
    if not PLAIN_SUFFIX.fullmatch(config["descriptionSuffix"]):
        raise LocksError("descriptionSuffix may hold only letters, digits, spaces and , . ( ) -")
    return config


def described(header, startable, suffix):
    """Return the frontmatter whose description ends with the sentence, or lacks it; None when it is not one line."""
    description = DESCRIPTION.search(header)
    if not description:
        return None
    value = description.group(1)
    following = header[description.end():].lstrip("\r\n")
    quote = value[0] if value[0] in "\"'" else ""
    if quote and (len(value) < 2 or not value.endswith(quote)):
        return None
    if not quote and (value[0] in "|>" or following[:1] in (" ", "\t")):
        return None
    words = (value[1:-1] if quote else value).removesuffix(suffix)
    if startable:
        words += ("" if words.endswith(SENTENCE_END) else ".") + suffix
    return header[:description.start(1)] + quote + words + quote + header[description.end(1):]


def in_lock_state(text, startable, suffix):
    """Return the skill text an agent may start, or the one only the user can; or the reason it cannot be made."""
    frontmatter = FRONTMATTER.match(text)
    if not frontmatter:
        return None, "has no frontmatter"
    header = described(frontmatter.group(1), startable, suffix)
    if startable:
        if header is None:
            return None, "has no one-line description"
        header = LOCK.sub("", header)
    else:
        header = header or frontmatter.group(1)
        if not LOCK.search(header):
            header += LOCK_LINE
    return text[:frontmatter.start(1)] + header + text[frontmatter.end(1):], None


def lock_state(text, suffix):
    """Say whether this script left the skill startable (True) or reserved (False); None when it did neither."""
    frontmatter = FRONTMATTER.match(text)
    if not frontmatter:
        return None
    if LOCK.search(frontmatter.group(1)):
        return False
    return True if described(frontmatter.group(1), True, suffix) == frontmatter.group(1) else None


def carry(local, upstream, suffix):
    """Give an upstream skill file the lock state the local one has, so the state stays out of a merge."""
    state = lock_state(local, suffix)
    if state is None:
        return upstream
    return in_lock_state(upstream, state, suffix)[0] or upstream


def instructions(folder):
    """Return what a skill tells an agent to do: its Markdown outside the lookup tables."""
    return "\n".join(
        read_text(path) for path in sorted(folder.rglob("*.md"))
        if REFERENCE_FOLDER not in path.relative_to(folder).parts[:-1]
    )


def read_plugin(plugin):
    """Return each skill's SKILL.md path, and what every skill and subagent says, by name."""
    skills = {path.parent.name: path for path in sorted(plugin.glob("skills/*/SKILL.md"))}
    said = {name: instructions(path.parent) for name, path in skills.items()}
    for path in sorted(plugin.glob("agents/*.md")):
        said[path.stem] = said.get(path.stem, "") + "\n" + read_text(path)
    return skills, said


def mentioned(text, names, prefix):
    """Return the names this text mentions in one of the forms an agent takes for a skill to run."""
    found = set()
    forms = [(re.escape(prefix) + "({name})", ""), *((form, "") for form in MENTION_FORMS), (PRINCIPLE_FORM, PRINCIPLE_PREFIX)]
    for form, name_prefix in forms:
        for written in (name_prefix + match for match in re.findall(form.format(name=NAME), text)):
            if written in names:
                found.add(written)
            elif PLACEHOLDER.search(written) and PLACEHOLDER.sub("", written).strip("-"):
                fits = re.compile("[a-z0-9-]+".join(map(re.escape, PLACEHOLDER.split(written))))
                found.update(name for name in names if fits.fullmatch(name))
    return found


def reachable(roots, said, prefix):
    """Return the roots and everything they mention, through any number of skills and subagents."""
    reached, queue = set(), sorted(roots)
    while queue:
        name = queue.pop()
        if name in reached:
            continue
        reached.add(name)
        queue += sorted(mentioned(said[name], said.keys(), prefix) - {name})
    return reached


def follow(plugin, roots, config):
    """Open the roots and what they reach, reserve every other skill, and return what that changed."""
    suffix, prefix = config["descriptionSuffix"], config["playbooks"]["plugin"] + ":"
    skills, said = read_plugin(plugin)
    outcome = Outcome()
    outcome.problems += [f"a playbook names {name}, which this plugin does not ship" for name in sorted(roots - skills.keys())]
    outcome.startable = reachable(roots & skills.keys(), said, prefix) & skills.keys()
    outcome.reserved = skills.keys() - outcome.startable
    for name, path in skills.items():
        text = read_text(path)
        changed, problem = in_lock_state(text, name in outcome.startable, suffix)
        if problem:
            outcome.problems.append(f"{name} {problem}")
        elif changed != text:
            path.write_bytes(changed.encode("utf-8"))
            (outcome.opened if name in outcome.startable else outcome.closed).append(name)
    unreachable = sorted(name for name in outcome.reserved if HIDDEN_FROM_USER.search(read_text(skills[name])))
    if unreachable:
        outcome.notes.append(
            f"{len(unreachable)} reserved skills also say user-invocable: false, so nobody can start them; "
            "an agent can still read their files: " + ", ".join(unreachable)
        )
    for path in sorted(plugin.glob("hooks/*.md")):
        named = sorted(mentioned(read_text(path), skills.keys(), prefix) & outcome.reserved)
        if named:
            outcome.notes.append(f"hooks/{path.name} names reserved skills: " + ", ".join(named))
    return outcome


def settle(plugin, config):
    """Keep the open skills open, open what they now mention, and reserve what arrived since, without reading the sets."""
    skills, _ = read_plugin(plugin)
    roots = {name for name, path in skills.items() if lock_state(read_text(path), config["descriptionSuffix"])}
    return follow(plugin, roots, config)


def skills_named(value, prefix):
    """Collect every "skill" a set names for this plugin, wherever it sits in the set."""
    if isinstance(value, dict):
        own = value.get("skill")
        found = {own.removeprefix(prefix)} if isinstance(own, str) and own.startswith(prefix) else set()
        return found.union(*(skills_named(item, prefix) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(skills_named(item, prefix) for item in value))
    return set()


@contextmanager
def sets_directory(link, override=None):
    """Yield the folder of sets: the one asked for, else the sibling checkout's, else a fresh clone's."""
    local = ROOT / link["local"] / link["sets"] if link.get("local") else None
    if override:
        yield override
    elif local and local.is_dir():
        yield local
    else:
        with tempfile.TemporaryDirectory() as scratch:
            subprocess.run(["git", "clone", "--quiet", "--depth=1", link["repository"], scratch], check=True, capture_output=True)
            yield Path(scratch) / link["sets"]


def read_sets(directory, prefix):
    """Return the names of the sets in a folder and this plugin's skills that they name."""
    files = sorted(directory.glob("*.json")) if directory.is_dir() else []
    if not files:
        raise LocksError(f"{directory} holds no sets, and without sets every skill would be reserved")
    return [path.stem for path in files], skills_named([read_json(path) for path in files], prefix)


def manifest_version():
    versions = {read_json(path)["version"] for path in MANIFESTS}
    if len(versions) != 1:
        raise LocksError(f"manifest versions differ: {sorted(versions)}")
    return versions.pop()


def bump_version():
    major, minor, patch = map(int, manifest_version().split("."))
    version = f"{major}.{minor}.{patch + 1}"
    for path in MANIFESTS:
        manifest = read_json(path)
        manifest["version"] = version
        write_json(path, manifest)
    return version


def render(outcome, sets, version):
    sections = [
        ("Needs a person", outcome.problems),
        ("Opened for playbooks", outcome.opened),
        ("Reserved for the user", outcome.closed),
        ("Worth knowing", outcome.notes),
    ]
    lines = [
        f"Sets {', '.join(sets)}: {len(outcome.startable)} skills open, "
        f"{len(outcome.reserved)} reserved for the user, plugin version {version}",
        "",
    ]
    for title, items in sections:
        if items:
            lines += [f"{title} ({len(items)}):", *(f"- {item}" for item in items), ""]
    return "\n".join(lines)


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sets", type=Path, help="read the sets from this folder for this run, instead of the one locks.json names")
    args = parser.parse_args(arguments)

    config = load_config()
    with sets_directory(config["playbooks"], args.sets) as directory:
        sets, roots = read_sets(directory, config["playbooks"]["plugin"] + ":")
    outcome = follow(PLUGIN, roots, config)
    version = bump_version() if outcome.changed() else manifest_version()
    print(render(outcome, sets, version))
    if outcome.problems:
        sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except (LocksError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", b"")
        sys.exit(f"locks failed: {error}" + (f"\n{detail.decode()}" if detail else ""))
