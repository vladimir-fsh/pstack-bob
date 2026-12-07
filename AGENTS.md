# pstack-bob

`plugin/` is the source. Edit its files directly.

`scripts/sync.py` merges Cursor's upstream into it. It translates each upstream
file with `substitutions.json` at the old pin and at the new commit, then merges
the difference into the local file, so an edit here survives a sync unless
upstream changed the same lines.

When a sync reports a conflict, the file holds Git's `<<<<<<< ours`,
`=======`, and `>>>>>>> upstream` markers. Keep upstream's new meaning in this
plugin's wording: Claude Code and Codex tool names, family model names, and
external seats. `scripts/sync.py --check` fails while a marker remains.

When a sync reports Cursor wording, add a rule to `substitutions.json` if the
phrase will recur, or rewrite the sentence in `plugin/` if it will not. A rule
that matches nothing upstream is stale: delete it.

`scripts/locks.py` decides which skills an agent may start, from the flows-bob
sets that `locks.json` points to. A skill a set names, and every skill an open
one mentions, ends its description with the sentence in `locks.json`. Every
other skill carries `disable-model-invocation: true`. Set neither by hand: run
the script, or `python3 scripts/flows.py build` in flows-bob, which runs it as
this source's `port`. To let an agent start a skill, name it in a set.

A mention is a skill's name written as `pstack:<name>`, `**<name>**`,
`` `<name>` `` or `/<name>`. It counts in a skill's `SKILL.md`, in the skill's
other Markdown files outside `references/`, and in a subagent under `agents/`
that such a text names. A path such as `../poteto-mode/SKILL.md` is no mention,
because an agent reads a file and the lock does not stop reading. A name in
plain prose is no mention either. So when an open skill needs the text of a
reserved one, point at the file by path and say to read it. Upstream points at
the Subagents section of poteto-mode by the skill's name; a rule in
`substitutions.json` turns that into the path, so the wording survives a sync.

A sync keeps both out of the merge, so a lock is never a conflict, and it
reserves a skill that arrives unless an open skill mentions it. The tests fail
when a skill is neither open nor reserved, or when an open skill mentions a
reserved one. That happens after a conflict resolved by hand, or after an edit
that adds a mention. Run the script again to repair it.

Raise the version in both `plugin/.claude-plugin/plugin.json` and
`plugin/.codex-plugin/plugin.json` for a change of ours. A sync raises it, and
so does a run of `scripts/locks.py` that changes a skill.
