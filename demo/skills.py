"""Skill catalog, vendoring (fetch_all) and workspace installation.

Skills are vendored into skills/<source>/<skillname>/ and installed into a
workspace at .agents/skills/<skillname>/ (the location scanned by both the
Devin CLI/IDE and VS Code Copilot).
"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .paths import SKILLS_DIR

SOURCES = {
    "caveman":     {"repo": "https://github.com/JuliusBrussee/caveman",
                    "skills": ["skills/caveman"]},
    "ponytail":    {"repo": "https://github.com/DietrichGebert/ponytail",
                    "skills": ["skills/ponytail", "skills/ponytail-review"]},
    "karpathy":    {"repo": "https://github.com/forrestchang/andrej-karpathy-skills",
                    "skills": ["skills/karpathy-guidelines"]},
    "superpowers": {"repo": "https://github.com/obra/superpowers",
                    "skills": ["skills/systematic-debugging",
                               "skills/verification-before-completion",
                               "skills/test-driven-development",
                               "skills/brainstorming",
                               "skills/writing-plans",
                               "skills/executing-plans",
                               "skills/using-superpowers"]},
    "addyosmani":  {"repo": "https://github.com/addyosmani/agent-skills",
                    "skills": ["skills/code-simplification",
                               "skills/incremental-implementation",
                               "skills/test-driven-development",
                               "skills/frontend-ui-engineering",
                               "skills/debugging-and-error-recovery",
                               "skills/code-review-and-quality",
                               "skills/planning-and-task-breakdown"]},
    "anthropic":   {"repo": "https://github.com/anthropics/skills",
                    "skills": ["skills/frontend-design", "skills/algorithmic-art"]},
    # SKILL.md lives at skills/planning-with-files (not the repo root; the
    # repo also ships per-tool copies under .agents/, .codex/ etc. and i18n
    # variants under skills/i18n/).
    "planning":    {"repo": "https://github.com/OthmanAdi/planning-with-files",
                    "skills": ["skills/planning-with-files"]},
}

# Profile-specific skills primed (slash-invoked) before the measured turn.
ALWAYS_ON = []

# Skill slash commands are expanded by the ACP server (verified experimentally).
SKILLED_PRIMING_PROMPTS = {"lean": ["/caveman lite", "/ponytail"],
                          "full": [],
                          "thrifty": ["/caveman wenyan-ultra"]}
# Baseline is literally no-tooling: no skills installed, no skill nudge,
# and no priming turns at all.
BASELINE_PRIMING_PROMPTS: list[str] = []

PROFILES = {
    "brownfield": {
        "lean": ["caveman/caveman", "ponytail/ponytail",
                 "addyosmani/code-simplification",
                 "superpowers/verification-before-completion"],
        "full": ["superpowers/systematic-debugging",
                 "superpowers/verification-before-completion",
                 "superpowers/test-driven-development",
                 "addyosmani/code-review-and-quality",
                 "addyosmani/incremental-implementation",
                 "karpathy/karpathy-guidelines"],
        "thrifty": ["caveman/caveman", "local/token-thrifty"],
    },
    "greenfield": {
        "lean": ["caveman/caveman", "ponytail/ponytail",
                 "addyosmani/code-simplification",
                 "anthropic/frontend-design"],
        "full": ["anthropic/frontend-design", "anthropic/algorithmic-art",
                 "addyosmani/frontend-ui-engineering",
                 "superpowers/verification-before-completion",
                 "addyosmani/code-review-and-quality"],
        "thrifty": ["caveman/caveman", "local/token-thrifty"],
    },
}

AGENTS_MD_HEADER = (
    "Skills are installed in .agents/skills. Read and apply the relevant "
    "SKILL.md before editing; favor the selected profile's objective.\n"
)


def _parse_frontmatter(skill_md: Path) -> dict:
    """Very small YAML-frontmatter reader (name/description only)."""
    out = {}
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    if not text.startswith("---"):
        return out
    end = text.find("\n---", 3)
    if end == -1:
        return out
    lines = text[3:end].splitlines()
    for i, line in enumerate(lines):
        if ":" in line and not line.startswith((" ", "\t", "-")):
            k, _, v = line.partition(":")
            v = v.strip().strip('"').strip("'")
            if v in (">", "|", ">-", "|-"):  # folded/literal scalar
                for j in range(i + 1, len(lines)):
                    nl = lines[j]
                    if nl.strip() and nl.startswith((" ", "\t")):
                        v = nl.strip()
                        break
                    if nl.strip():
                        break
            if k.strip() in ("name", "description"):
                out[k.strip()] = v
    return out


def fetch_all(skills_dir: Path = SKILLS_DIR) -> dict:
    """Clone every source repo and vendor the listed skills into skills/.

    Returns a summary dict {source: [installed skillnames]} and writes
    skills/MANIFEST.json. Missing skill paths are collected under
    summary["_misses"].
    """
    skills_dir.mkdir(parents=True, exist_ok=True)
    manifest: list[dict] = []
    misses: list[str] = []
    summary: dict = {"_misses": misses}

    for source, spec in SOURCES.items():
        repo = spec["repo"]
        summary[source] = []
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "repo"
            subprocess.run(
                ["git", "clone", "--depth", "1", repo, str(dst)],
                check=True, capture_output=True, text=True,
            )
            sha = subprocess.run(
                ["git", "-C", str(dst), "rev-parse", "HEAD"],
                check=True, capture_output=True, text=True,
            ).stdout.strip()
            for rel in spec["skills"]:
                src = dst / rel
                if not src.is_dir() or not (src / "SKILL.md").is_file():
                    misses.append(f"{source}:{rel} (missing or no SKILL.md)")
                    print(f"WARNING: {repo} has no skill at {rel!r}; skipped")
                    continue
                fm = _parse_frontmatter(src / "SKILL.md")
                name = fm.get("name") or (src.name if rel != "." else dst.name)
                target = skills_dir / source / name
                if target.exists():
                    shutil.rmtree(target)
                shutil.copytree(src, target,
                                ignore=shutil.ignore_patterns(".git"))
                manifest.append({
                    "source": source, "repo": repo, "sha": sha,
                    "skill": name,
                    "path": str(target.relative_to(skills_dir.parent)),
                    "description": fm.get("description", ""),
                })
                summary[source].append(name)
                print(f"vendored {source}/{name}")

    (skills_dir / "MANIFEST.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return summary


def load_manifest(skills_dir: Path = SKILLS_DIR) -> list[dict]:
    f = skills_dir / "MANIFEST.json"
    if not f.is_file():
        return []
    return json.loads(f.read_text(encoding="utf-8"))


def _profile_entries(mode: str, profile: str,
                     skills_dir: Path = SKILLS_DIR) -> list[str]:
    """Profile entries, deduped against any shared skills."""
    spec = PROFILES[mode][profile]
    if spec == "__ALL__":
        rest = [f"{m['source']}/{m['skill']}" for m in load_manifest(skills_dir)]
    elif spec == "__ALL_EXCEPT_ANTHROPIC__":
        rest = [f"{m['source']}/{m['skill']}" for m in load_manifest(skills_dir)
                if m["source"] != "anthropic"]
    else:
        rest = list(spec)
    out = []
    for e in [*ALWAYS_ON, *rest]:
        if e not in out:
            out.append(e)
    return out


def _fix_skill_name(skill_dir: Path) -> None:
    """Ensure SKILL.md frontmatter name equals the directory name."""
    md = skill_dir / "SKILL.md"
    if not md.is_file():
        return
    text = md.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---"):
        return
    end = text.find("\n---", 3)
    if end == -1:
        return
    lines = text[3:end].splitlines()
    changed = False
    for i, line in enumerate(lines):
        if line.split(":")[0].strip() == "name" and ":" in line:
            if line.partition(":")[2].strip().strip('"').strip("'") != skill_dir.name:
                lines[i] = f"name: {skill_dir.name}"
                changed = True
            break
    else:
        lines.append(f"name: {skill_dir.name}")
        changed = True
    if changed:
        md.write_text("---\n" + "\n".join(lines) + text[end:], encoding="utf-8")


def install_into(workspace_dir, mode: str, profile: str,
                 skills_dir: Path = SKILLS_DIR) -> list[str]:
    """Install a skill profile into <workspace>/.agents/skills/ + AGENTS.md.

    Returns the list of installed skill names.
    """
    workspace_dir = Path(workspace_dir)
    target_root = workspace_dir / ".agents" / "skills"
    target_root.mkdir(parents=True, exist_ok=True)

    installed: list[tuple[str, str]] = []  # (name, description)
    seen: set[str] = set()
    for entry in _profile_entries(mode, profile, skills_dir):
        source, _, name = entry.partition("/")
        src = skills_dir / source / name
        if not src.is_dir():
            print(f"WARNING: skill {entry} not vendored; skipped")
            continue
        dest_name = name
        if dest_name in seen:
            print(f"WARNING: skill name collision on {dest_name!r} "
                  f"({entry}); first wins, skipping")
            continue
        seen.add(dest_name)
        dest = target_root / dest_name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest)
        _fix_skill_name(dest)
        fm = _parse_frontmatter(dest / "SKILL.md")
        installed.append((dest_name, fm.get("description", "")))

    rows = "\n".join(
        f"| {name} | {desc} |" for name, desc in installed)
    agents_md = (
        AGENTS_MD_HEADER
        + "\n| Skill | Description |\n|---|---|\n"
        + rows + "\n"
    )
    (workspace_dir / "AGENTS.md").write_text(agents_md, encoding="utf-8")
    return [name for name, _ in installed]
