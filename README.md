# pstack-bob

[pstack](https://github.com/cursor/plugins/tree/main/pstack) for Claude Code and
Codex, with independent reviewers. Claude Code runs GPT through Codex CLI, and
Codex runs Claude through Claude Code CLI. Both hosts run Gemini 4 Neon High
through Grok Build CLI for Interrogate.

`plugin/` started as [michael-denyer/pstack-claude](https://github.com/michael-denyer/pstack-claude)
at commit `b1b9f18`, which had already translated pstack for both hosts. From
there this repository merges Cursor's upstream itself.

## What it adds

An **external seat** is a panel entry written `codex:<model>`,
`claude:<model>`, or `grok:gemini-4-neon @high`. It runs as a background CLI process in place of a native
subagent, read-only or inside its own worktree.

| Role | Default from Claude Code |
| --- | --- |
| `arena runners` | `opus`, `fable`, `codex:sol`, `codex:astra` |
| `arena cross-judge pool` | `codex:astra`, `codex:sol`, `fable`, `opus` |
| `interrogate reviewers` | `opus`, `fable`, `codex:sol`, `codex:astra`, `grok:gemini-4-neon @high` |
| `thermos reviewers` | `opus` |

From Codex the same defaults run Astra and Sol natively and add `claude:opus`
and `claude:fable`. A seat whose CLI is missing or logged out is dropped and
named in the output. Its work never reruns on a host model under its name.
`setup-pstack` changes any of this.

The rules live in
[external seats](plugin/skills/poteto-mode/references/external-seats.md).

## Install

Claude Code:

```bash
claude plugin marketplace add vladimir-fsh/pstack-bob
claude plugin install pstack@pstack-bob --scope user
```

Codex:

```bash
codex plugin marketplace add vladimir-fsh/pstack-bob
codex plugin add pstack@pstack-bob
```

Enable one pstack build per host, since they share skill names. In Codex, trust
the plugin's hook through `/hooks`. Start a new session, then run
`setup-pstack`.

Sign in with `codex login` for GPT in Claude Code and `claude auth login` for
Claude in Codex. For Neon, run `grok login` and check that `grok models` lists
`gemini-4-neon`. If you already have a model sheet, append
`grok:gemini-4-neon @high` to its `interrogate reviewers` line to opt in.

Gemini reviews use Python 3 on macOS or Linux. Grok streams partial events
while it works. The [runner](plugin/scripts/gemini_review.py) stops after five
minutes without activity. An active review can run longer. See the
[Grok Build CLI options](plugin/skills/poteto-mode/references/external-seats.md#grok-build-cli-seat).

## How it stays current

| Path | Purpose |
| --- | --- |
| `plugin/` | The plugin both hosts install. This is the source; edit it directly |
| `upstream.json` | The `cursor/plugins` commit last merged, and the upstream paths left out |
| `substitutions.json` | Rewrites from Cursor's wording to this plugin's, plus Cursor terms to flag |
| `scripts/sync.py` | Merges a newer upstream commit into `plugin/` |
| `locks.json` | Where the flows-bob sets live, and the sentence an open skill's description ends with |
| `scripts/locks.py` | Opens the skills the sets need and reserves the rest for the user |

A sync translates each upstream file at the old pin and at the new commit, then
merges the difference into the local file with a three-way merge. An edit made
here survives unless upstream changed the same lines. Then the file is written
with Git's conflict markers and listed in the report. The locks below stay out
of the merge: each upstream version of a skill takes the local lock state
first. A skill that arrives is reserved for the user unless an open skill
mentions it.

A daily workflow runs the sync against upstream's `main` and opens a pull
request with the report. It opens a draft when something needs a person: a
conflict, a file both sides changed in incompatible ways, Cursor wording no rule
covers, or a rule that matches nothing. Upstream commits that touch none of the
carried files open nothing. The workflow needs "Allow GitHub Actions to create
and approve pull requests" under the repository's Actions settings.

```bash
python3 scripts/sync.py              # merge upstream's main into plugin/
python3 scripts/sync.py --ref <sha>  # merge a specific commit
python3 scripts/sync.py --check      # fail on unresolved conflicts
python3 -m unittest discover -s tests
```

Requires Git and Python 3.12 or later.

## Which skills an agent may start

The [flows-bob](https://github.com/vladimir-fsh/flows-bob) sets decide. A skill
that a set names as `pstack:<skill>` stays open. So does every skill an open one
mentions, through any number of skills and subagents, because an agent that an
open skill sends to a reserved one stops and asks the user. The description of
an open skill ends with "Use only when a playbook or the user names this skill."

A mention is the skill's name as `pstack:<name>`, `**<name>**`, `` `<name>` `` or
`/<name>`. A path to a file is none. The skills that need poteto-mode's rules
for subagents link `../poteto-mode/SKILL.md` and say to read it, so poteto-mode
and what it routes to stay reserved.

Every other skill carries `disable-model-invocation: true`. Claude Code leaves
such a skill out of the list the agent sees and refuses it to the Skill tool.
The user starts it as `/pstack:<skill>`. An agent can still read its file.

```bash
python3 scripts/locks.py               # follow the sets locks.json points to
python3 scripts/locks.py --sets <dir>  # follow the sets in another folder, once
```

The script reads the sets from the sibling checkout `../flows-bob` when it
exists, otherwise from the repository in `locks.json`. flows-bob runs it as this
plugin's `port` on every build. It exits with 2 and prints the reason when a
person must act, such as a set that names a skill this plugin does not ship. A
second run changes nothing.

Three limits. A reserved skill that also says `user-invocable: false`, as the
`principle-*` skills do, can be started by no one. The `SessionStart` hook
still tells the agent to invoke `pstack:poteto-mode`: when that skill is
reserved the call is refused and the agent works without it, so turn the hook
off with `/pstack:setup-pstack`. Codex ignores the flag: it hides a skill only
when the skill's `agents/openai.yaml` sets
`policy.allow_implicit_invocation: false`, and no skill here ships that file.

## License

[MIT](LICENSE). Original pstack © Lauren Tan. Port © Michael Denyer. The
bundled cursor-team-kit and thermos skills © Cursor, under the notices in
`plugin/skills/poteto-mode/references/licenses/`.
