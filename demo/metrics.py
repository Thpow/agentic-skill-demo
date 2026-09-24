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
    """Greenfield quality checks on the arm's HTML deliverable.

    target_html: "index.html" when the agent followed the spec, else the
    first top-level *.html so checks still run on a misnamed deliverable.
    spec_index_html records whether the name was correct. extra_files lists
    files new vs base that are NOT index.html (unrequested artifacts).
    """
    ws = Path(ws)
    spec = (ws / "index.html").is_file()
    target = "index.html" if spec else None
    if target is None:
        tops = sorted(p.name for p in ws.glob("*.html") if p.is_file())
        target = tops[0] if tops else None
    extra = []
    base = _base_ref(ws)
    _git(ws, "add", "-A", "-N")  # intent-to-add so new files appear
    for p in _git(ws, "diff", "--name-only", "--diff-filter=A",
                  base).splitlines():
        p = p.strip()
        if p and p != "index.html" and not _is_scaffold(p):
            extra.append(p)
    out = {
        "index_html_exists": spec,   # legacy alias of spec_index_html
        "spec_index_html": spec,
        "target_html": target,
        "extra_files": sorted(extra),
        "extra_files_count": len(extra),
    }
    if target is None:
        return out
    f = ws / target
    text = f.read_text(encoding="utf-8", errors="replace")
    out.update({
        "size_bytes": f.stat().st_size,
        "line_count": text.count("\n") + 1,
        "uses_canvas": "<canvas" in text,
        "uses_raf": "requestAnimationFrame" in text,
        "external_deps": len(re.findall(
            r'<script[^>]+src=|<link[^>]+href=["\']https?://', text)),
        "inline_js_chars": sum(len(m) for m in re.findall(
            r"<script[^>]*>(.*?)</script>", text, re.S)),
    })
    return out


def events_from_lines(lines) -> list[dict]:
    """Normalize stored event lines to {"msg": <rpc>, "phase": str}.

    Accepts {"t":..,"phase":..,"msg":<rpc>} (runner format), the probe's
    {"dir":..., ...rpc fields} format, and bare rpc messages. Missing phase
    defaults to "measured" (legacy files).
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
            out.append({"msg": e["msg"], "phase": e.get("phase", "measured")})
        elif "dir" in e:
            m = dict(e)
            m.pop("dir", None)
            out.append({"msg": m, "phase": "measured"})
        else:
            out.append({"msg": e, "phase": e.get("phase", "measured")})
    return out


def _split_event(e):
    """-> (msg, phase). Accepts raw rpc msg or {"msg":..,"phase":..}."""
    if isinstance(e, dict) and "msg" in e:
        return e["msg"], e.get("phase", "measured")
    return e, "measured"


def tokens_from_requests(requests: list[dict]) -> dict:
    totals = {"input": 0, "input_uncached": 0, "output": 0,
              "cached_read": 0, "total": 0, "source": "unavailable"}
    seen = set()
    for request in requests:
        rid = request.get("requestId")
        if rid and rid in seen:
            continue
        dims = {d.get("uid"): d.get("kind", {}).get("value")
                for d in request.get("responseDimensions") or []}
        values = [dims.get(k) for k in ("input_tokens", "output_tokens",
                                         "cached_input_tokens")]
        if not all(isinstance(v, (int, float)) and v >= 0 for v in values):
            return dict.fromkeys(totals, None) | {"source": "unavailable"}
        seen.add(rid)
        uncached, output, cached = values
        # input minus cache hits: the genuinely new context cost
        totals["input_uncached"] += uncached
        totals["cached_read"] += cached
        totals["output"] += output
        totals["input"] += uncached + cached
        totals["total"] += uncached + cached + output
    if requests:
        totals["source"] = "session_stats"
    else:
        return dict.fromkeys(totals, None) | {"source": "unavailable"}
    return totals


def compute(arm_workspace, mode, events, prompt_result=None,
            agent_stopped_stats=None, session_stats=None,
            followup_request_id=None, measured_start_iso=None) -> dict:
    """Compute the metrics dict for one arm.

    events: raw JSON-RPC messages, or {"msg", "phase"} pairs. Only the
    "measured" phase feeds activity/prose/tool metrics; "priming" and
    "stats" phases are ignored there (priming is reported separately).
    prompt_result: result of the MEASURED session/prompt (has .usage).
    agent_stopped_stats: params.stats of the measured-turn agent_stopped.
    session_stats: cognition.ai/sessionStats object (requests w/ tokenCostUsd).
    followup_request_id: requestId of the /session-stats turn.
    measured_start_iso: ISO timestamp when the measured prompt was sent;
        cost counts only sessionStats requests created at/after it.
    """
    events = [_split_event(e) for e in events]
    m: dict = {"source": "provider"}

    # -- tokens from the measured prompt result --------------------------
    if prompt_result is None:
        for msg, phase in events:
            if phase != "measured":
                continue
            r = msg.get("result")
            if isinstance(r, dict) and isinstance(r.get("usage"), dict):
                prompt_result = r
                break
        else:
            for msg, _ in events:  # legacy: no phases, take first usage
                r = msg.get("result")
                if isinstance(r, dict) and isinstance(r.get("usage"), dict):
                    prompt_result = r
                    break

    # -- agent_stopped / session_stats from events if not given ----------
    stopped = []
    for msg, phase in events:
        # sessionStats embedded in a session/update _meta (any phase)
        meta = (msg.get("params", {}).get("update", {}) or {}).get("_meta", {})
        ss = meta.get("cognition.ai/sessionStats")
        if ss and session_stats is None:
            session_stats = ss
        if msg.get("method") == "_cognition.ai/agent_stopped" \
                and phase == "measured":
            st = msg.get("params", {}).get("stats") or {}
            if st:
                stopped.append(st)
    if agent_stopped_stats is None and stopped:
        agent_stopped_stats = stopped[0]
    if followup_request_id is None:
        # last agent_stopped overall (stats phase) is the follow-up turn
        all_stopped = [m.get("params", {}).get("stats") or {}
                       for m, _ in events
                       if m.get("method") == "_cognition.ai/agent_stopped"]
        if len(all_stopped) > len(stopped):
            followup_request_id = all_stopped[-1].get("requestId")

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
    measured_reqs = []
    for r in reqs:
        if excl and r.get("requestId") == excl:
            continue
        # only requests belonging to the measured turn
        if measured_start_iso and (not r.get("createdAt") or
                r["createdAt"] < measured_start_iso):
            continue
        measured_reqs.append(r)
        if r.get("tokenCostUsd") is not None:
            cost = (cost or 0.0) + r["tokenCostUsd"]
    m["cost_usd"] = {"value": cost, "source": "provider"}
    m["tokens"] = tokens_from_requests(measured_reqs)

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
    for msg, phase in events:
        if phase != "measured":
            continue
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
    priming = {}
    pj = art / "priming.json"
    if pj.is_file():
        try:
            priming = json.loads(pj.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    m = compute(ws, mode, events,
                measured_start_iso=priming.get("measured_start_iso"))
    m["diff"] = diff_stats(ws)
    (art / "diff.patch").write_text(m["diff"].pop("patch"),
                                    encoding="utf-8")
    if mode == "brownfield":
        m["tests"] = run_tests(ws)
    else:
        m["greenfield"] = greenfield_checks(ws)
        target = m["greenfield"].get("target_html") or "index.html"
        m["greenfield"]["preview_url"] = (
            f"/runs/{Path(run_dir).name}/{arm}/{target}")
    if wall_seconds is not None:
        m["wall_seconds"] = wall_seconds
    fm = m.pop("_final_message", "")
    if fm:
        (art / "final_message.md").write_text(fm, encoding="utf-8")
    if m.get("tests", {}).get("output_tail"):
        (art / "tests.txt").write_text(
            m["tests"]["output_tail"], encoding="utf-8")
    return m


# Dict paths that must NOT be flattened into a.b.c keys: their keys are
# filenames whose own dots would corrupt the path (diff.files.index.html
# .added). The UI renders those dicts directly instead.
OPAQUE_KEYS = frozenset({"diff.files"})


def _leaves(d, prefix=""):
    for k, v in (d or {}).items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and key not in OPAQUE_KEYS:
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


def compare_multi(metrics_by_arm: dict, baseline: str = "baseline") -> dict:
    """{arm: {path: {baseline, value, delta, pct}}} vs the baseline arm."""
    b = metrics_by_arm.get(baseline) or {}
    out = {}
    for arm, m in metrics_by_arm.items():
        if arm == baseline or not m:
            continue
        cmp_ = compare(b, m)
        out[arm] = {k: {"baseline": v["baseline"], "value": v["skilled"],
                        "delta": v["delta"], "pct": v["pct"]}
                    for k, v in cmp_.items()}
    return out


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python -m demo.metrics runs/<id>/<arm> [mode] "
              "[--write]")
        return 1
    write = "--write" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--write"]
    arm_dir = Path(args[0])
    mode = args[1] if len(args) > 1 else (
        "greenfield" if not (arm_dir / "tests").is_dir() else "brownfield")
    m = compute_all(arm_dir.parent, arm_dir.name, mode)
    if write:
        rj = arm_dir.parent / "run.json"
        data = json.loads(rj.read_text(encoding="utf-8"))
        data["arms"][arm_dir.name]["metrics"] = m
        rj.write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(f"wrote metrics -> {rj} [{arm_dir.name}]", file=sys.stderr)
    print(json.dumps(m, indent=2, default=str)[:8000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
