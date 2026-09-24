"""Run orchestration: N parallel ACP arms per run.

ARMS maps arm name -> skill profile (None = no skills). Baseline is always
present; each skilled arm receives only its selected profile's skills.
"""
import functools
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import integrity, metrics, skills, workspace
from .acp_client import AcpClient, AcpRateLimitError
from .auth import extract_api_key
from .devin_cli import find_devin_exe
from .paths import RUNS_DIR

ARM_TIMEOUT = 30 * 60          # per-arm prompt timeout (s)
FOLLOWUP_TIMEOUT = 120         # /session-stats follow-up
_TESTS_FORBIDDEN = re.compile(
    r"\b(?:do not|don't|must not|mustn't|never)\s+(?:run|execute)\s+"
    r"(?:any\s+)?(?:python|pytest|tests?|test suite)\b", re.I)

# arm name -> skill profile (None = unskilled baseline)
ARMS = {"baseline": None, "lean": "lean", "full": "full",
        "thrifty": "thrifty"}

_RUNS: dict[str, "Run"] = {}
_LOCK = threading.Lock()


def _new_run_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)


class ArmState(dict):
    def __init__(self, profile=None):
        super().__init__(status="pending", workspace=None, session_id=None,
                         started_at=None, finished_at=None, error=None,
                         stop_reason=None, metrics=None, skills_installed=[],
                         profile=profile)
        self.live = {"elapsed": 0.0, "tool_calls": 0, "files_touched": set(),
                     "first_tool_at": None, "first_edit_at": None}


class Run:
    def __init__(self, run_id: str, mode: str,
                 prompt: str, model: str, arms=None):
        self.id = run_id
        self.dir = RUNS_DIR / run_id
        arms = list(arms or ARMS)
        self.data = {
            "id": run_id,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "mode": mode, "prompt": prompt,
            "model": model, "status": "preparing",
            "priming": {a: [] for a in arms},
            "arms": {a: ArmState(ARMS.get(a)) for a in arms},
        }
        self.events: list[dict] = []          # for SSE replay
        self.cond = threading.Condition()     # SSE live tail
        self.clients: dict[str, AcpClient] = {}
        self.threads: list[threading.Thread] = []
        self.cancelled = False

    # -- persistence -----------------------------------------------------
    def save(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        body = json.dumps(self.data, indent=2, default=str)
        dst = self.dir / "run.json"
        with _LOCK:
            tmp = self.dir / f"run.json.{threading.get_ident()}.tmp"
            tmp.write_text(body, encoding="utf-8")
            for attempt in range(10):
                try:
                    os.replace(tmp, dst)
                    break
                except OSError:
                    time.sleep(0.1 * (attempt + 1))
            else:
                # Windows: OneDrive/AV/indexer can pin the destination, so
                # the rename keeps failing — fall back to a plain
                # overwrite. A status file must never crash an arm.
                try:
                    dst.write_text(body, encoding="utf-8")
                except OSError:
                    pass
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def artifacts_dir(self, arm: str) -> Path:
        """Telemetry lives OUTSIDE the agent workspace."""
        d = self.dir / f"{arm}-artifacts"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def emit(self, arm: str, msg: dict, phase: str = "measured"):
        e = {"t": time.time(), "arm": arm, "phase": phase, "msg": msg}
        with self.cond:
            self.events.append(e)
            self.cond.notify_all()
        try:
            f = self.artifacts_dir(arm) / "events.jsonl"
            with f.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(
                    {"t": e["t"], "phase": phase, "msg": msg}) + "\n")
        except OSError:
            pass

    def status(self):
        return self.data["status"]


# ---------------------------------------------------------------------------
def _update_live(arm_state: ArmState, msg: dict):
    live = arm_state.live
    if msg.get("method") != "session/update":
        return
    u = msg.get("params", {}).get("update", {})
    k = u.get("sessionUpdate")
    now = time.time()
    if k == "tool_call":
        live["tool_calls"] += 1
        if live["first_tool_at"] is None:
            live["first_tool_at"] = now
        kind = (u.get("kind") or "").lower()
        title = (u.get("title") or "").lower()
        if kind in ("edit", "write") or "wrote" in title or "edit" in title:
            if live["first_edit_at"] is None:
                live["first_edit_at"] = now
            for c in u.get("content") or []:
                if isinstance(c, dict) and c.get("path"):
                    live["files_touched"].add(c["path"])
            ri = u.get("rawInput") or {}
            for key in ("file_path", "path"):
                if ri.get(key):
                    live["files_touched"].add(ri[key])


def _arm_error(e: Exception) -> str:
    """Short, human-readable arm error (quota messages parsed out of the
    JSON-RPC error blob rather than shown raw)."""
    if isinstance(e, TimeoutError):
        return "timeout"
    if isinstance(e, AcpRateLimitError):
        m = re.search(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)"', str(e))
        if m:
            msg = m.group(1).replace('\\"', '"').replace("\\n", " ")
            return f"rate limit / quota: {msg}"
        return f"rate limit / quota: {e}"
    return f"{type(e).__name__}: {e}"


def _run_arm(run: Run, arm: str, api_key: str, exe: str,
             timeout: int = ARM_TIMEOUT):
    st = run.data["arms"][arm]
    ws = Path(st["workspace"])
    st["status"] = "running"
    st["started_at"] = time.time()
    run.save()
    events: list[dict] = []
    agent_stopped_stats = None
    session_stats = None
    prompt_result = None
    followup_rid = None

    phase = "priming"

    def on_msg(msg):
        events.append({"msg": msg, "phase": phase})
        run.emit(arm, msg, phase)
        _update_live(st, msg)
        nonlocal agent_stopped_stats, session_stats
        if msg.get("method") == "_cognition.ai/agent_stopped" \
                and phase == "measured" and agent_stopped_stats is None:
            agent_stopped_stats = msg.get("params", {}).get("stats")
        meta = (msg.get("params", {}).get("update", {}) or {}).get("_meta", {})
        ss = meta.get("cognition.ai/sessionStats")
        if ss:
            session_stats = ss

    primed = (skills.SKILLED_PRIMING_PROMPTS[st["profile"]]
              if st.get("profile") else skills.BASELINE_PRIMING_PROMPTS)
    run.data["priming"][arm] = primed
    priming = {"prompts": primed,
               "tokens": None, "cost_usd": None, "seconds": 0.0,
               "skills_activated": [p.lstrip("/") for p in primed],
               "source": "session_stats"}
    measured_start = measured_iso = None
    wall = 0.0

    client = AcpClient(exe, run.data["model"], api_key, cwd=str(ws),
                       client_name=f"skill-demo-{arm}",
                       extra_env=workspace.agent_env(run.data["mode"], ws))
    run.clients[arm] = client
    try:
        client.start()
        st["session_id"] = client.new_session(str(ws))
        run.save()
        # capture every notification (handler stays registered whole run)
        client._notification_handlers.append(on_msg)

        # ---- priming phase (excluded from all measured metrics) ----
        t_prime = time.time()
        for p in primed:
            r = client.prompt(st["session_id"], p, timeout=FOLLOWUP_TIMEOUT)
            run.emit(arm, {"result": r["raw"]}, phase)
        priming["seconds"] = round(time.time() - t_prime, 1)

        # ---- measured phase ----
        phase = "measured"
        measured_start = time.time()
        measured_iso = datetime.now(timezone.utc).isoformat()
        # Skilled arms are *instructed* to invoke their skills — that
        # instruction IS the treatment being measured (agents don't always
        # auto-invoke the skill tool). Baseline gets the bare prompt.
        task_prompt = run.data["prompt"]
        if st.get("profile") == "thrifty":
            task_prompt += "\n\nApply /token-thrifty before editing."
        elif st.get("profile"):
            task_prompt += SKILL_NUDGE
            task_prompt += (" Favor minimal code without losing correctness."
                            if st["profile"] == "lean" else
                            " Prioritize thorough correctness and verification over speed or code size.")
        res = client.prompt(st["session_id"], task_prompt,
                            timeout=timeout)
        wall = time.time() - measured_start
        run.emit(arm, {"result": res["raw"]}, phase)
        prompt_result = res["raw"]
        st["stop_reason"] = res["stopReason"]

        # ---- stats follow-up (excluded) ----
        phase = "stats"
        if not run.cancelled:
            try:
                res2 = client.prompt(st["session_id"], "/session-stats",
                                     timeout=FOLLOWUP_TIMEOUT)
                run.emit(arm, {"result": res2["raw"]}, phase)
                for e in events[::-1]:
                    m = e["msg"]
                    if m.get("method") == "_cognition.ai/agent_stopped":
                        followup_rid = (m.get("params", {}).get("stats") or {}
                                        ).get("requestId")
                        break
            except Exception as e:
                st.setdefault("warnings", []).append(f"session-stats: {e}")
    except Exception as e:
        st["status"] = "error"
        st["error"] = _arm_error(e)
    finally:
        try:
            client.stop()
        except Exception:
            pass
        run.clients.pop(arm, None)
        st["finished_at"] = time.time()
        try:
            adir = run.artifacts_dir(arm)
            (adir / "priming.json").write_text(json.dumps({
                "prompts": primed,
                "measured_start_iso": measured_iso}), encoding="utf-8")
            # split sessionStats requests into priming vs measured by time
            reqs = (session_stats or {}).get("requests") or []
            prime_reqs = [r for r in reqs if measured_iso and
                          r.get("createdAt") and r["createdAt"] < measured_iso]
            priming["tokens"] = (metrics.tokens_from_requests(prime_reqs)
                                 if primed else {"input": 0, "input_uncached": 0,
                                                 "output": 0, "cached_read": 0,
                                                 "total": 0,
                                                 "source": "session_stats"})
            priming["cost_usd"] = sum(r["tokenCostUsd"] for r in prime_reqs
                                      if r.get("tokenCostUsd") is not None) \
                if prime_reqs else (0.0 if not primed else None)
            m = metrics.compute(
                ws, run.data["mode"], events, prompt_result,
                agent_stopped_stats, session_stats, followup_rid,
                measured_start_iso=measured_iso)
            m["priming"] = priming
            m["wall_seconds"] = round(wall, 1)
            m["diff"] = metrics.diff_stats(ws)
            patch = m["diff"].pop("patch", "")
            adir = run.artifacts_dir(arm)
            (adir / "diff.patch").write_text(patch, encoding="utf-8")
            if run.data["mode"] == "brownfield":
                if _TESTS_FORBIDDEN.search(run.data["prompt"]):
                    m["tests"] = {
                        "passed": None, "failed": None, "skipped": None,
                        "errors": None, "exit_code": None, "not_run": True,
                        "output_tail": "Tests not run: the prompt prohibited Python or test execution."}
                else:
                    m["tests"] = metrics.run_tests(ws)
                (adir / "tests.txt").write_text(
                    m["tests"].get("output_tail", ""), encoding="utf-8")
            else:
                m["greenfield"] = metrics.greenfield_checks(ws)
                target = m["greenfield"].get("target_html") or "index.html"
                m["greenfield"]["preview_url"] = (
                    f"/runs/{run.id}/{arm}/{target}")
            fm = m.pop("_final_message", "")
            if fm:
                (adir / "final_message.md").write_text(fm, encoding="utf-8")
            st["metrics"] = m
        except Exception as e:
            st.setdefault("warnings", []).append(f"metrics: {e}")
        if st["status"] != "error":
            st["status"] = "done"
        st["live"] = {k: (sorted(v) if isinstance(v, set) else v)
                      for k, v in st.live.items()}
        run.save()


class IntegrityError(RuntimeError):
    def __init__(self, changed, added, missing):
        super().__init__(
            f"example/CommonCare has drifted: {len(changed)} changed, "
            f"{len(added)} added, {len(missing)} missing. "
            "Restore with: git checkout -- example/CommonCare")
        self.detail = {"changed": changed, "added": added,
                       "missing": missing}


NO_SERVER_HINT = (" Do not start any servers or Docker; "
                  "running the test suite is sufficient.")

# Appended to the MEASURED prompt of skilled arms only (after priming, so
# it is honestly part of the task instructions). It slightly raises input
# tokens by design — see docs/SKILLS.md.
SKILL_NUDGE = (
    "\n\nSkills are installed under .agents/skills/. Invoke the relevant "
    "ones before editing and follow their guidance.")


def start_run(mode: str, prompt: str, model: str,
              arms=None, timeout: int = ARM_TIMEOUT) -> Run:
    arms = list(arms or ARMS)
    for a in arms:
        if a not in ARMS:
            raise ValueError(f"unknown arm: {a}")
    if "baseline" not in arms or len(arms) < 2:
        raise ValueError("arms must include 'baseline' plus at least one "
                         "skilled arm")
    if mode == "brownfield":
        ok, changed, added, missing = integrity.verify()
        if not ok:
            raise IntegrityError(changed, added, missing)
        if "server" not in prompt.lower():
            prompt += NO_SERVER_HINT
    run = Run(_new_run_id(), mode, prompt, model, arms=arms)
    run.dir.mkdir(parents=True, exist_ok=True)

    api_key = extract_api_key()
    exe = find_devin_exe()

    for arm in arms:
        profile = ARMS[arm]
        prepare = None
        if profile:
            def prepare(d, _mode=mode, _profile=profile, _st=None):
                return skills.install_into(d, _mode, _profile)
        ws = workspace.create_workspace(run.id, arm, mode, prepare=prepare)
        st = run.data["arms"][arm]
        st["workspace"] = str(ws)
        if profile:
            st["skills_installed"] = [
                p.name for p in (ws / ".agents" / "skills").iterdir()
            ] if (ws / ".agents" / "skills").is_dir() else []

    run.data["status"] = "running"
    run.save()
    with _LOCK:
        _RUNS[run.id] = run

    def runner(arm_name):
        try:
            _run_arm(run, arm_name, api_key, exe, timeout)
        except Exception as e:
            st = run.data["arms"][arm_name]
            st["status"] = "error"
            st["error"] = f"arm crash: {e}"
            run.save()

    for arm_name in arms:
        t = threading.Thread(target=runner, args=(arm_name,), daemon=True)
        t.start()
        run.threads.append(t)

    def waiter():
        for t in run.threads:
            t.join()
        statuses = [a["status"] for a in run.data["arms"].values()]
        run.data["status"] = "done" if all(s == "done" for s in statuses) \
            else "error"
        run.save()
        with run.cond:
            run.cond.notify_all()

    threading.Thread(target=waiter, daemon=True).start()
    return run


def cancel_run(run_id: str) -> bool:
    run = _RUNS.get(run_id)
    if not run:
        return False
    run.cancelled = True
    for c in run.clients.values():
        try:
            c.stop()
        except Exception:
            pass
    for a in run.data["arms"].values():
        if a["status"] == "running":
            a["status"] = "error"
            a["error"] = "cancelled"
    run.data["status"] = "error"
    run.save()
    return True


def get_run(run_id: str) -> Run | None:
    with _LOCK:
        if run_id in _RUNS:
            return _RUNS[run_id]
    d = RUNS_DIR / run_id / "run.json"
    if d.is_file():
        data = json.loads(d.read_text(encoding="utf-8"))
        # legacy 2-arm runs: "skilled" arm gets the legacy run.profile
        if "skilled" in data.get("arms", {}) and data.get("profile"):
            data["arms"]["skilled"].setdefault("profile", data["profile"])
        run = Run(run_id, data["mode"], data["prompt"], data["model"],
                  arms=list(data["arms"]))
        run.data = data
        # rehydrate events for SSE replay
        for arm in data["arms"]:
            f = run.artifacts_dir(arm) / "events.jsonl"
            if f.is_file():
                for line in f.read_text(encoding="utf-8",
                                        errors="replace").splitlines():
                    try:
                        e = json.loads(line)
                        run.events.append({"t": e.get("t"), "arm": arm,
                                           "phase": e.get("phase", "measured"),
                                           "msg": e.get("msg")})
                    except json.JSONDecodeError:
                        pass
        run.events.sort(key=lambda e: e["t"] or 0)
        with _LOCK:
            _RUNS[run_id] = run
        return run
    return None


def list_runs() -> list[dict]:
    out = []
    if RUNS_DIR.is_dir():
        for d in sorted(RUNS_DIR.iterdir(), reverse=True):
            f = d / "run.json"
            if f.is_file():
                try:
                    r = json.loads(f.read_text(encoding="utf-8"))
                    out.append({"id": r["id"], "created_at": r["created_at"],
                                "mode": r["mode"],
                                "profile": r.get("profile", ""),
                                "arms": list(r.get("arms", {})),
                                "status": r["status"],
                                "prompt": r["prompt"][:80]})
                except Exception:
                    pass
    return out
