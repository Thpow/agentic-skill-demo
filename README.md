# Agentic Skill Demo

A local, single-machine experiment: take one coding prompt and run it **twice
in parallel** through the Devin CLI's ACP server (`devin acp`), then compare.

- **Baseline arm** — a fresh copy of the target, no agent skills.
- **Skilled arm** — an identical fresh copy, plus a curated set of skills
  installed at `.agents/skills/` (the directory scanned by both the Devin
  IDE/CLI and VS Code Copilot).

Both arms run the same model at the same moment against identical copies, so
the only variable is the skills. The web UI streams both sessions live and
then shows token/cost/time/diff/test comparisons, a per-file changes
explorer, and (for greenfield runs) side-by-side live canvas previews.

## Install (60 seconds)

```sh
git clone <this repo>
cd "agentic skill demo"
python install.py            # add --with-frontend for npm ci (slow, optional)
python run.py                # opens http://127.0.0.1:8787
```

`install.py` checks the environment, creates `example/.venv` with the
CommonCare backend deps + pytest, vendors the skill catalog into `skills/`,
and writes the integrity manifest `example/CommonCare.manifest.json`.

**Requirements:** Windows/macOS/Linux, Python ≥ 3.10, git, and the **Devin IDE
installed and signed in** (the CLI binary ships inside it; the login token is
read from the IDE's local state DB). Node is optional (frontend dev only).
Runs default to the **free SWE-2 High model** — no paid-model quota needed
(see *Models* below).

## How a run works

1. The example app is verified pristine (`demo/integrity.py` — sha256
   manifest; a brownfield run refuses to start on drift).
2. One fresh workspace per arm under `runs/<id>/<arm>` — baseline (no
   skills), lean, and full (any subset selectable in the UI). For brownfield, each gets its own `.venv` (created
   `--without-pip` + `ensurepip`, plus a `shared.pth` pointing at the shared
   venv's site-packages) so `pip install` by an agent can never leak across
   arms. Nothing ever writes to `example/`.
3. The skilled workspace gets `.agents/skills/<name>/` + a generated
   `AGENTS.md`, committed into the `base` tag so they never pollute the diff.
4. Each arm spawns its own `devin acp --model <model>` process (`swe` by default)
   (`--permission-mode dangerous`, auto-approved), opens a session, and gets
   a **priming phase**: the skilled arms (lean and full) receive `/caveman` + `/ponytail`
   (slash commands the ACP server expands into the skill content); the
   baseline arm receives the same number of neutral turns (no
   format instructions, so they can't leak a reply style). Priming
   tokens/time/cost are recorded separately (`metrics.priming`) and excluded
   from the measured numbers — the timer starts with the task prompt.
5. The measured prompt runs, then a `/session-stats` follow-up for
   per-request cost data.
6. Metrics are computed from the raw ACP stream, the git diff vs `base`, and
   (brownfield) a real `pytest` run in the arm's venv.

## Modes

- **Brownfield** — target is a vendored copy of
  [cbuttitta/CommonCare](https://github.com/cbuttitta/CommonCare)
  (Flask + React; pinned sha in `example/CommonCare/UPSTREAM.md`). It is used
  as a **read-only evaluation target**: arms always work on copies.
- **Greenfield** — empty workspace; the agent must produce a self-contained
  animated `index.html` (canvas, no external deps). Results show both files
  running side by side in sandboxed iframes, with injected JS-error reporting.

## Models

The default model is `swe`, which resolves to **SWE-2 High** — the free,
included tier, so runs don't consume paid-model quota. The setup panel has a
model dropdown populated live from `GET /api/models` (which spawns a
throwaway `devin acp` session and reads the `configOptions` model list your
account offers — hundreds of variants, grouped by family). Pick e.g.
"Claude Opus 5.5 Max" and every arm of that run is spawned with
`devin acp --model claude-opus-5-5-max`; the resolved model label is shown in
the results header. The picker is locked while a run is in flight so all
arms always share one model.

The enumerated list is cached for 5 minutes in-process and on disk at
`runs/.models-cache.json`; if the live probe fails the UI silently falls
back to the cache, then to a short static list. Override the default with
`python run.py --model <value>` (short family names like `opus` or `glm` also
work — the CLI resolves them to the latest variant).

**Quota recovery:** if a paid model's daily quota is exhausted, the arm
fails cleanly with the provider's message ("daily usage quota exhausted …
resets …") in its live column and status strip — the run ends as `error`,
nothing hangs. Either wait for the stated reset window or switch the picker
back to a `SWE-*` (free) model and rerun.

## Metrics glossary

Provider-reported (`"source": "provider"`): priming usage/cost/seconds in
`metrics.priming` (excluded from the headline numbers); token counts from
`session/prompt`'s `result.usage`; cost from per-request `tokenCostUsd` in
`sessionStats`; `toolCalls/filesChanged/ttft/tokensPerSec/modelLabel` from
`_cognition.ai/agent_stopped`.

Computed (`"source": "estimate"`): tool-call counts by kind, prose/thought
volume, skills consulted (`skill` tool invocations or reads of
`.agents/skills/<name>/SKILL.md`),
diff stats vs the `base` commit (scaffolding like `.agents/`, `AGENTS.md`,
plan files excluded), pytest pass/fail, greenfield canvas checks.

See `docs/SKILLS.md` for the skill catalog rationale and how to read the
numbers honestly.

## Layout

```
run.py            entry point (checklist + web server)
install.py        one-shot installer (venv, deps, skills, manifest)
demo/             acp_client, auth, devin_cli, models, skills, workspace,
                  runner, metrics, difftool, integrity, server, probe, paths
web/              vanilla JS UI (no CDN, works offline)
prompts/          preset prompts (brownfield.json, greenfield.json)
skills/           vendored skills + MANIFEST.json
example/CommonCare                 vendored target app (never modified)
example/CommonCare.manifest.json   sha256 integrity baseline (committed)
runs/<id>/<arm>/                   agent workspaces (gitignored)
runs/<id>/<arm>-artifacts/         events.jsonl, diff.patch, tests.txt,
                                   final_message.md — outside the workspace
tests/            unittest suite for metrics/difftool/integrity
```

## Customizing

- **New preset prompt**: add an `{id, title, prompt}` entry to the right
  `prompts/*.json`.
- **New skill**: add the repo + skill paths to `SOURCES` in
  `demo/skills.py`, list it in `PROFILES`, run
  `python -c "from demo.skills import fetch_all; fetch_all()"`.

## Troubleshooting

- **IDE login token FAIL** — open the Devin IDE and sign in, then rerun
  `install.py`.
- **devin binary not found** — set `DEVIN_EXE` to the binary path.
- **Integrity failure (HTTP 409)** — `git checkout -- example/CommonCare`
  to restore the pristine copy.
- **Global skill leak warning** — skills under `%APPDATA%\devin\skills`,
  `~/.agents/skills`, `~/.config/devin/skills`, `~/.codeium/windsurf/skills`
  leak into *both* arms; remove them for a clean comparison.
- **Rate limits** — the ACP client surfaces provider rate-limit errors; wait
  for the reset window and retry the run.
- Recompute metrics for any arm offline:
  `python -m demo.metrics runs/<id>/<arm> [mode]`.
