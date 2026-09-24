# Skill selection: what is installed, why, and what was deliberately left out

The skilled arms of every run (lean and full profiles, run in parallel) get a curated set of skills copied flat into
`<workspace>/.agents/skills/<name>/SKILL.md`. That location was chosen on
purpose: it is scanned by **both** the Devin CLI/IDE and **VS Code GitHub
Copilot** (`.github/skills`, `.claude/skills`, `.agents/skills`), so the same
workspace can be opened in either tool with zero duplication and no
tool-specific config. Each skill's frontmatter `name` is forced to equal its
directory name because Copilot refuses to load a skill otherwise.

The vendored copies live in `skills/<source>/<skill>/` (see
`skills/MANIFEST.json` for upstream repo, commit sha and description). They are
refreshed by `python install.py` / `demo.skills.fetch_all()`.

## The five requested sources, and how they interact

| Source | What it changes | Verdict |
|---|---|---|
| **caveman** (`caveman`) | *Prose* volume: terse replies, code/paths kept byte-exact. | Keep. On its own it does not shrink code (ponytail's benchmark shows +7% tokens in agentic runs), but paired with a code-minimalism skill it removes the "explain everything" tax on every turn. |
| **ponytail** (`ponytail`, `ponytail-review`) | *Code* volume: YAGNI, stdlib first, shortest diff that works. | Keep. Best independently measured effect (−54% LOC, −20% cost on a FastAPI+React repo). Complementary to caveman: say less / write less. |
| **karpathy-guidelines** | Think before coding, surgical changes, no touching orthogonal code, verify. | Keep. This is the "don't wreck the rest of the repo" layer that matters most on CommonCare, where a feature spans models → schemas → routes → React → tests. Overlaps ponytail's simplicity rule without contradicting it. |
| **superpowers** | A full development methodology (brainstorm → plan → TDD → subagent dispatch → review). | **Partial.** `brainstorming`, `writing-plans`, `executing-plans`, `subagent-driven-development` are interactive (they ask the user questions, which stalls a headless ACP run), verbose (plan files inflate the diff and tokens), and lean on Claude-Code-specific hooks/subagents. The Lean profile keeps only `systematic-debugging` and `verification-before-completion`. The Full profile installs the rest so the "kitchen sink" cost can be demonstrated. |
| **addyosmani/agent-skills** | 25 workflow skills. | **Partial.** Lean keeps `code-simplification`, `incremental-implementation`, `test-driven-development` (brownfield) and `frontend-ui-engineering` (greenfield). Skipped: `interview-me`, `idea-refine` (interactive), `context-engineering`, `spec-driven-development` (duplicative with planning-with-files / karpathy). Its `test-driven-development` wins over superpowers' copy of the same name because it does not require the superpowers bootstrap skill. |

### Conflicts checked

* caveman vs. superpowers: superpowers' `using-superpowers` bootstrap wants
  long structured output; caveman wants terse output. Only one can win per
  turn, so they are never in the same *Lean* profile. Full profile includes
  both intentionally so the conflict cost is visible.
* Two `test-driven-development` skills (superpowers, addyosmani) collide on
  name. The installer keeps the first in profile order (addyosmani) and logs
  the collision; both are never installed together.
* No skill here ships hooks or MCP servers that Devin or Copilot would try to
  execute — they are pure `SKILL.md` prompts. Third-party scripts inside the
  repos are not copied.

## Must-have additions (not in the original list)

| Skill | Why it is a "knock your socks off" addition |
|---|---|
| **anthropics/skills → `frontend-design`** | Official Anthropic skill for non-generic visual direction (typography, palette, motion). The single biggest lift for the greenfield canvas mode, where the *look* is the result. |
| **anthropics/skills → `algorithmic-art`** | p5.js/canvas particle systems, flow fields, seeded randomness — literally the "waterfall / aurora / rain on canvas" prompt space. |
| **OthmanAdi/planning-with-files** | Manus-style `task_plan.md` / `notes.md` for multi-step brownfield changes. Cheaper than superpowers' planning and non-interactive. Plan files are excluded from the diff stats so they never inflate "lines changed". |

## Profiles

| Mode | Lean (optimized: fewer tokens, precise diffs) | Full (kitchen sink) |
|---|---|---|
| brownfield (CommonCare) | caveman, ponytail, karpathy-guidelines, verification-before-completion, code-simplification, test-driven-development (addyosmani) | every vendored skill except `anthropic/*` |
| greenfield (canvas) | caveman, ponytail, karpathy-guidelines, frontend-design, algorithmic-art | every vendored skill |

Lean was re-tuned for the demo's goal (skills reduce tokens and sharpen
diffs): `ponytail-review`, `systematic-debugging`,
`incremental-implementation`, `planning-with-files` and
`frontend-ui-engineering` were moved to Full — each costs extra reads or
plan-file tokens without proven payoff here.

## Always-on priming

`caveman` and `ponytail` are *primed* before the measured turn in every
skilled arm (both lean and full — they are in every profile via ALWAYS_ON): the runner sends `/caveman` then `/ponytail` as real slash
commands (the ACP server expands them to the SKILL.md content in context).
The baseline arm gets the same number of neutral priming turns
("confirm you are ready" / "Acknowledged?") for symmetry — deliberately
not phrased as an output-format instruction, so they don't leak a reply
style into the measured turn. Priming tokens, cost and seconds
are recorded separately (`metrics.priming`) and excluded from all measured
numbers — the timer starts only when the task prompt is sent. Context
carry-over into the measured turn is unavoidable; it shows up mostly as
cached-input tokens.

In addition, skilled arms get a short directive appended to the *measured*
task prompt (after priming, so it is honestly part of the task): skills are
installed under `.agents/skills/` and the relevant ones must be invoked via
their slash commands before writing code. The baseline prompt is unchanged.
This is deliberate — agents like SWE-2 do not reliably auto-invoke the
skill tool, and "skills are installed and the agent is told to use them"
is exactly the treatment being measured. It slightly raises skilled-arm
input tokens by design.

## How to read the numbers honestly

* Skills **cost input tokens**: the skilled arm reads each relevant `SKILL.md`
  before working (visible as `read` tool calls in the live transcript and as
  the "skills consulted" metric). Expect input tokens to go *up*.
* Skills **save output tokens, code volume, and prose**: watch output tokens,
  lines/chars changed, message words, and the size of `index.html`.
* On brownfield tasks the interesting numbers are `tests passed/failed`,
  `files changed` (did it touch orthogonal code?) and `new test functions`.
* The **model affects the absolute numbers**: a bigger model burns more
  tokens and writes different code, so token/diff counts are only comparable
  within one model. All arms of a run share a single model (enforced — the
  picker locks while a run is in flight and every arm spawns with the same
  `--model`), and for fairness you should keep the same model across runs
  you compare. The default `swe` resolves to the free SWE-2 High tier.
* Global skills in `%APPDATA%\devin\skills`, `~/.agents/skills`,
  `~/.config/devin/skills` leak into **both** arms. The UI warns when any are
  present; remove them for a clean comparison.
