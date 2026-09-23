"""Metrics computation for one arm of a run, plus arm comparison.

Usage: python -m demo.metrics runs/<id>/<arm>
Recomputes metrics from the arm's events.jsonl (replay mode).
"""
import difflib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .paths import VENV_DIR

# Files that are skill/agent scaffolding, not real work product.
SCAFFOLD_TOP = (".agents", "AGENTS.md")
# Telemetry files if ever found inside a workspace (legacy layout, or the
# agent coincidentally creating one) are excluded from diff stats.
ARTIFACT_FILES = ("events.jsonl", "diff.patch", "tests.txt",
                  "final_message.md", "run.json")
SCAFFOLD_DIRS = (".pytest_cache", "__pycache__", ".planning")
SCAFFOLD_MD_DIRS = ("plans", ".planning")
DIFF_TEXT_CAP = 1_500_000
FILE_CAP = 2_000_000


def _is_scaffold(path: str) -> bool:
    p = path.replace("\\", "/")
    parts = p.split("/")
    if parts[0] in (".agents",) or p == "AGENTS.md":
        return True
    if parts[-1] in ARTIFACT_FILES:
        return True
    if any(part in SCAFFOLD_DIRS or part.startswith(".planning")
           for part in parts):
        return True
    if p.endswith(".md") and any(part in SCAFFOLD_MD_DIRS for part in parts[:-1]):
        return True
    return False


def _git(ws: Path, *args) -> str:
    return subprocess.run(
        ["git", *args], cwd=ws, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
    ).stdout


def _norm_kind(update: dict) -> str:
    kind = (update.get("kind") or "").lower()
    if kind in ("read", "edit", "execute", "search", "fetch", "think"):
        return "search" if kind == "fetch" else kind
    title = (update.get("title") or "").lower()
    if any(w in title for w in ("edit", "wrote", "write", "creat")):
        return "edit"
    if any(w in title for w in ("run", "command", "terminal", "shell", "execut")):
        return "execute"
    if any(w in title for w in ("read", "open", "view")):
        return "read"
    if any(w in title for w in ("search", "grep", "find", "glob", "list")):
        return "search"
    return "other"


def _base_ref(ws: Path) -> str:
    r = subprocess.run(["git", "rev-parse", "--verify", "base"], cwd=ws,
                       capture_output=True, text=True)
    return "base" if r.returncode == 0 else "HEAD"


def diff_stats(ws: Path) -> dict:
    """Diff working tree vs the 'base' commit."""
    ws = Path(ws)
    base = _base_ref(ws)
    _git(ws, "add", "-A", "-N")  # intent-to-add so new files appear
    numstat = _git(ws, "diff", "--numstat", base)
    files, scaffold = [], []
    per_file: dict[str, dict] = {}
    lines_added = lines_removed = chars_added = chars_removed = 0
    new_files = deleted_files = 0
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        a, d, path = parts
        if _is_scaffold(path):
            scaffold.append(path)
            continue
        if a == "-":  # binary
            la, ld = 0, 0
        else:
            la, ld = int(a), int(d)
        files.append(path)
        lines_added += la
        lines_removed += ld
        wp = ws / path
        old = _git(ws, "show", f"{base}:{path}")
        pf = per_file[path] = {"added": la, "removed": ld}
        if not wp.is_file():
            deleted_files += 1
            pf["status"] = "deleted"
            new_text = ""
        else:
            try:
                if wp.stat().st_size > FILE_CAP:
                    continue
                new_text = wp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        if not old and not wp.is_file():
            continue
        if not old:
            new_files += 1
        pf.setdefault("status", "added" if not old else "modified")
        for op in difflib.ndiff(old.splitlines(), new_text.splitlines()):
            if op.startswith("+ "):
                chars_added += len(op) - 2
            elif op.startswith("- "):
                chars_removed += len(op) - 2
    patch = _git(ws, "diff", base)
    if len(patch) > DIFF_TEXT_CAP:
        patch = patch[:DIFF_TEXT_CAP] + "\n... [truncated]"
    return {
        "files_changed": len(files), "lines_added": lines_added,
        "lines_removed": lines_removed, "chars_added": chars_added,
        "chars_removed": chars_removed, "new_files": new_files,
        "deleted_files": deleted_files, "changed_files": sorted(files),
        "files": per_file,
        "scaffold_files_touched": sorted(scaffold), "patch": patch,
    }


_PYTEST_RE = re.compile(
    r"(\d+)\s+(failed|passed|skipped|error|errors|xfailed|xpassed|deselected)")


def parse_pytest_summary(output: str) -> dict:
    """Parse the last '=== ... ===' summary line of pytest output."""
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    for line in reversed(output.splitlines()):
        if " in " in line and ("passed" in line or "failed" in line
                              or "error" in line or "no tests ran" in line):
            for n, word in _PYTEST_RE.findall(line):
                key = "errors" if word.startswith("error") else word
                if key in counts:
                    counts[key] += int(n)
            return counts
    return counts


def _count_test_defs_in(ws: Path) -> int:
    total = 0
    tdir = ws / "tests"
    if tdir.is_dir():
        for f in tdir.rglob("*.py"):
            try:
                total += len(re.findall(r"def test_", f.read_text(
                    encoding="utf-8", errors="replace")))
            except OSError:
                pass
    return total


def _count_test_defs_base(ws: Path) -> int:
    total = 0
    base = _base_ref(ws)
    names = _git(ws, "ls-tree", "-r", base, "--name-only", "tests/")
    for name in names.splitlines():
        if name.endswith(".py"):
            total += len(re.findall(
                r"def test_", _git(ws, "show", f"{base}:{name}")))
    return total


def run_tests(ws: Path, timeout: int = 600) -> dict:
    rel = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    py = Path(ws) / ".venv" / rel
    if not py.is_file():
        py = VENV_DIR / rel
    if not py.is_file():
        py = Path(sys.executable)
    try:
        proc = subprocess.run(
            [str(py), "-m", "pytest", "tests", "-q", "--tb=line",
             "-p", "no:cacheprovider"],
            cwd=ws, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout)
        out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        res = parse_pytest_summary(out)
        res["exit_code"] = proc.returncode
        res["output_tail"] = "\n".join(out.splitlines()[-60:])
    except subprocess.TimeoutExpired as e:
        res = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0,
               "exit_code": -1, "timeout": True,
               "output_tail": str(e)}
    res["new_test_functions"] = max(
        0, _count_test_defs_in(ws) - _count_test_defs_base(ws))
    return res


def greenfield_checks(ws: Path) -> dict:
    f = Path(ws) / "index.html"
    if not f.is_file():
        return {"index_html_exists": False}
    text = f.read_text(encoding="utf-8", errors="replace")
    return {
        "index_html_exists": True,
        "size_bytes": f.stat().st_size,
        "line_count": text.count("\n") + 1,
        "uses_canvas": "<canvas" in text,
        "uses_raf": "requestAnimationFrame" in text,
        "external_deps": len(re.findall(
            r'<script[^>]+src=|<link[^>]+href=["\']https?://', text)),
        "inline_js_chars": sum(len(m) for m in re.findall(
            r"<script[^>]*>(.*?)</script>", text, re.S)),
    }


def events_from_lines(lines) -> list[dict]:
    """Normalize stored event lines to raw JSON-RPC messages.

    Accepts {"t":..,"msg":<rpc>} (runner format) and the probe's
    {"dir":"in"|"result", ...rpc fields} format.
    """
    out = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "msg" in e:
            out.append(e["msg"])
        elif "dir" in e:
            m = dict(e)
            m.pop("dir", None)
            out.append(m)
    return out


def compute(arm_workspace, mode, events, prompt_result=None,
            agent_stopped_stats=None, session_stats=None,
            followup_request_id=None) -> dict:
    """Compute the metrics dict for one arm.

    events: raw JSON-RPC messages (notifications and/or responses).
    prompt_result: result of the first session/prompt (has .usage).
    agent_stopped_stats: params.stats of the first-turn agent_stopped.
    session_stats: cognition.ai/sessionStats object (requests w/ tokenCostUsd).
    followup_request_id: requestId of the /session-stats turn (excluded
        from cost sum).
    """
    events = list(events)
    m: dict = {"source": "provider"}

    # -- tokens from first prompt result --------------------------------
    if prompt_result is None:
        for msg in events:
            r = msg.get("result")
            if isinstance(r, dict) and isinstance(r.get("usage"), dict):
                prompt_result = r
                break
    usage = (prompt_result or {}).get("usage") or {}
    m["tokens"] = {
        "input": usage.get("inputTokens"),
        "output": usage.get("outputTokens"),
        "cached_read": usage.get("cachedReadTokens"),
        "total": usage.get("totalTokens"),
        "source": "provider",
    }

    # -- agent_stopped / session_stats from events if not given ----------
    stopped = []
    for msg in events:
        if msg.get("method") == "_cognition.ai/agent_stopped":
            st = msg.get("params", {}).get("stats") or {}
            if st:
                stopped.append(st)
        # sessionStats embedded in a session/update _meta
        meta = (msg.get("params", {}).get("update", {}) or {}).get("_meta", {})
        ss = meta.get("cognition.ai/sessionStats")
        if ss and session_stats is None:
            session_stats = ss
    if agent_stopped_stats is None and stopped:
        agent_stopped_stats = stopped[0]
    if followup_request_id is None and len(stopped) > 1:
        followup_request_id = stopped[-1].get("requestId")

    st = agent_stopped_stats or {}
    m["agent"] = {
        "tool_calls": st.get("toolCalls"),
        "files_changed": st.get("filesChanged"),
        "commands_run": st.get("commandsRun"),
        "ttft_ms": st.get("ttftMs"),
        "total_time_ms": st.get("totalTimeMs"),
        "tokens_per_sec": st.get("tokensPerSec"),
        "model_label": st.get("modelLabel"),
        "source": "provider",
    }

    cost = None
    reqs = (session_stats or {}).get("requests") or []
    # /session-stats is answered client-side and reuses the first turn's
    # last requestId in its agent_stopped — only exclude the follow-up when
    # its id is genuinely different (i.e. it actually hit the model).
    excl = followup_request_id
    if excl and excl == (agent_stopped_stats or {}).get("requestId"):
        excl = None
    for r in reqs:
        if excl and r.get("requestId") == excl:
            continue
        if r.get("tokenCostUsd") is not None:
            cost = (cost or 0.0) + r["tokenCostUsd"]
    m["cost_usd"] = {"value": cost, "source": "provider"}

    # -- from events -----------------------------------------------------
    tool_by_kind: dict[str, int] = {}
    n_tools = 0
    msg_chars = 0
    msg_words = 0
    thought_chars = 0
    cur_text = ""
    final_message = ""
    first_turn_open = True  # until the first agent_stopped
    skills_consulted: set[str] = set()
    updates = []
    for msg in events:
        if msg.get("method") == "_cognition.ai/agent_stopped":
            if first_turn_open:
                first_turn_open = False
                if cur_text:
                    final_message = cur_text
            continue
        if msg.get("method") != "session/update":
            continue
        u = msg.get("params", {}).get("update", {})
        updates.append(u)
        k = u.get("sessionUpdate")
        if k == "tool_call":
            n_tools += 1
            ri = u.get("rawInput") or {}
            meta = u.get("_meta") or {}
            # Skills are invoked via a dedicated "skill" tool (no file read)
            invoked = ri.get("skill")
            if not invoked:
                mt = re.match(r"Invoked skill\s+(\S+)",
                              u.get("title") or "", re.I)
                if mt or meta.get("cognition.ai/inferenceToolName") == "skill":
                    invoked = mt.group(1) if mt else True
            if invoked:
                skills_consulted.add(
                    invoked if isinstance(invoked, str) else
                    (u.get("title") or "").rsplit(" ", 1)[-1])
            kind = ("skill" if invoked else _norm_kind(u))
            tool_by_kind[kind] = tool_by_kind.get(kind, 0) + 1
            if kind == "read":
                paths = []
                if ri.get("file_path"):
                    paths.append(ri["file_path"])
                for loc in u.get("locations") or []:
                    if isinstance(loc, dict) and loc.get("path"):
                        paths.append(loc["path"])
                for p in paths:
                    mm = re.search(r"\.agents[/\\]skills[/\\]([^/\\]+)",
                                   str(p))
                    if mm:
                        skills_consulted.add(mm.group(1))
        elif k == "agent_message_chunk":
            c = u.get("content", {})
            if c.get("type") == "text":
                t = c.get("text", "")
                cur_text += t
                if first_turn_open:
                    msg_chars += len(t)
                    msg_words += len(t.split())
        elif k == "agent_thought_chunk":
            c = u.get("content", {})
            if c.get("type") == "text" and first_turn_open:
                thought_chars += len(c.get("text", ""))
    m["_final_message"] = final_message or cur_text

    m["activity"] = {
        "tool_calls_total": n_tools,
        "tool_calls_by_kind": tool_by_kind,
        "message_chars": msg_chars,
        "message_words": msg_words,
        "thought_chars": thought_chars,
        "updates": len(updates),
        "skills_consulted": sorted(skills_consulted),
        "skills_consulted_count": len(skills_consulted),
        "source": "estimate",
    }
    m["_final_message"] = final_message or cur_text
    return m


def compute_all(run_dir, arm, mode, wall_seconds=None) -> dict:
    """Replay-mode entry: compute metrics for runs/<id>/<arm> from disk.

    Events/artifacts live in runs/<id>/<arm>-artifacts/; the workspace at
    runs/<id>/<arm>/ stays pristine.
    """
    ws = Path(run_dir) / arm
    art = Path(run_dir) / f"{arm}-artifacts"
    art.mkdir(parents=True, exist_ok=True)
    events_file = art / "events.jsonl"
    if not events_file.is_file():
        events_file = ws / "events.jsonl"  # legacy layout
    events = events_from_lines(
        events_file.read_text(encoding="utf-8", errors="replace").splitlines()
        if events_file.is_file() else [])
    m = compute(ws, mode, events)
    m["diff"] = diff_stats(ws)
    (art / "diff.patch").write_text(m["diff"].pop("patch"),
                                    encoding="utf-8")
    if mode == "brownfield":
        m["tests"] = run_tests(ws)
    else:
        m["greenfield"] = greenfield_checks(ws)
        m["greenfield"]["preview_url"] = f"/runs/{Path(run_dir).name}/{arm}/index.html"
    if wall_seconds is not None:
        m["wall_seconds"] = wall_seconds
    fm = m.pop("_final_message", "")
    if fm:
        (art / "final_message.md").write_text(fm, encoding="utf-8")
    if m.get("tests", {}).get("output_tail"):
        (art / "tests.txt").write_text(
            m["tests"]["output_tail"], encoding="utf-8")
    return m


def _leaves(d, prefix=""):
    for k, v in (d or {}).items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            yield from _leaves(v, key + ".")
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            yield key, v


def compare(baseline: dict, skilled: dict) -> dict:
    """Per-leaf {baseline, skilled, delta, pct} for shared numeric leaves."""
    b = dict(_leaves(baseline))
    s = dict(_leaves(skilled))
    out = {}
    for key in sorted(set(b) & set(s)):
        bv, sv = b[key], s[key]
        pct = None
        if bv:
            pct = (sv - bv) / abs(bv) * 100.0
        out[key] = {"baseline": bv, "skilled": sv,
                    "delta": sv - bv, "pct": pct}
    return out


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python -m demo.metrics runs/<id>/<arm> [mode]")
        return 1
    arm_dir = Path(sys.argv[1])
    mode = sys.argv[2] if len(sys.argv) > 2 else (
        "greenfield" if not (arm_dir / "tests").is_dir() else "brownfield")
    m = compute_all(arm_dir.parent, arm_dir.name, mode)
    print(json.dumps(m, indent=2, default=str)[:8000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
