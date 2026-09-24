"""HTTP + SSE server for the demo UI (stdlib http.server)."""
import json
import mimetypes
import os
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import auth, devin_cli, difftool, integrity, metrics, models, runner, skills
from .paths import PROMPTS_DIR, ROOT, RUNS_DIR, VENV_DIR

WEB_DIR = ROOT / "web"

LEAK_DIRS = [
    os.path.expandvars(r"%APPDATA%\devin\skills"),
    os.path.expanduser("~/.agents/skills"),
    os.path.expanduser("~/.config/devin/skills"),
    os.path.expanduser("~/.codeium/windsurf/skills"),
]


def global_skill_leak() -> list[str]:
    found = []
    for d in LEAK_DIRS:
        p = Path(d)
        if p.is_dir():
            found += [f"{d}/{c.name}" for c in p.iterdir() if c.is_dir()]
    return found


def config_payload(model: str) -> dict:
    try:
        exe = devin_cli.find_devin_exe()
    except FileNotFoundError:
        exe = None
    try:
        auth.extract_api_key()
        ide_ok = True
    except Exception:
        ide_ok = False
    manifest = skills.load_manifest()
    desc = {f"{m['source']}/{m['skill']}": m.get("description", "")
            for m in manifest}
    desc["local/token-thrifty"] = "Minimize tokens while completing and verifying the task"
    profiles = {}
    for mode, profs in skills.PROFILES.items():
        profiles[mode] = {}
        for name in profs:
            entries = skills._profile_entries(mode, name)
            profiles[mode][name] = [
                {"id": e, "description": desc.get(e, "")} for e in entries]
    presets = {}
    for f in sorted(PROMPTS_DIR.glob("*.json")):
        try:
            presets[f.stem] = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "model": model,
        "devin_exe": exe,
        "ide_login_ok": ide_ok,
        "arms": dict(runner.ARMS),
        "profiles": profiles,
        "presets": presets,
        "global_skill_leak": global_skill_leak(),
        "example_tests_ok": (VENV_DIR / ("Scripts/python.exe" if os.name == "nt"
                                       else "bin/python")).is_file(),
        "example_integrity": dict(
            zip(("ok", "changed", "added", "missing"), integrity.verify())),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "SkillDemo/0.1"
    model = "swe"

    # -- helpers ---------------------------------------------------------
    def _json(self, obj, code=200):
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path, content_type=None):
        if not path.is_file():
            self._json({"error": "not found"}, 404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header(
            "Content-Type",
            content_type or mimetypes.guess_type(str(path))[0]
            or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return {}

    def log_message(self, fmt, *args):
        pass

    # -- routing ---------------------------------------------------------
    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/runs":
            b = self._body()
            try:
                run = runner.start_run(
                    b.get("mode", "greenfield"), b["prompt"],
                    b.get("model") or self.model, arms=b.get("arms"))
                self._json(run.data)
            except runner.IntegrityError as e:
                self._json({"error": str(e), "integrity": e.detail}, 409)
            except ValueError as e:
                self._json({"error": str(e)}, 400)
            except Exception as e:
                self._json({"error": str(e)}, 500)
        elif path.startswith("/api/runs/") and path.endswith("/cancel"):
            rid = path.split("/")[3]
            self._json({"cancelled": runner.cancel_run(rid)})
        else:
            self._json({"error": "not found"}, 404)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/" or path == "/index.html":
            self._file(WEB_DIR / "index.html", "text/html")
        elif path.startswith("/web/"):
            self._file(self._safe(WEB_DIR, path[len("/web/"):]))
        elif path == "/api/config":
            self._json(config_payload(self.model))
        elif path == "/api/models":
            try:
                exe = devin_cli.find_devin_exe()
            except FileNotFoundError:
                exe = None
            try:
                key = auth.extract_api_key()
            except Exception:
                key = None
            self._json(models.list_models(exe, key))
        elif path == "/api/runs":
            self._json(runner.list_runs())
        elif path.startswith("/api/runs/"):
            parts = path.split("/")
            rid = parts[3]
            if len(parts) == 4:
                run = runner.get_run(rid)
                if not run:
                    self._json({"error": "not found"}, 404)
                    return
                data = dict(run.data)
                mets = {a: st.get("metrics")
                        for a, st in data["arms"].items()}
                base = "baseline" if "baseline" in mets else \
                    next(iter(mets), None)
                data["compare"] = metrics.compare_multi(mets, base) \
                    if base else None
                self._json(data)
            elif len(parts) == 5 and parts[4] == "events":
                self._sse(rid)
            elif len(parts) == 6:
                arm, what = parts[4], parts[5]
                d = RUNS_DIR / rid / arm          # agent workspace
                art = RUNS_DIR / rid / f"{arm}-artifacts"
                if not art.is_dir():
                    art = d  # legacy layout
                if what == "diff.json":
                    p = art / "diff.patch"
                    files = difftool.parse_patch(
                        p.read_text(encoding="utf-8", errors="replace")
                        if p.is_file() else "")
                    for f in files:
                        f["scaffold"] = metrics._is_scaffold(f["path"] or "")
                    self._json(files)
                elif what == "file":
                    q = dict(p.split("=", 1) for p in
                             urlparse(self.path).query.split("&") if "=" in p)
                    self._arm_file(d, q.get("path", ""), q.get("which", "after"))
                else:
                    name = {"diff": "diff.patch", "final": "final_message.md",
                            "tests": "tests.txt"}.get(what)
                    if name:
                        self._file(art / name, "text/plain; charset=utf-8")
                    else:
                        self._json({"error": "not found"}, 404)
            else:
                self._json({"error": "not found"}, 404)
        elif path.startswith("/preview/"):
            parts = path.split("/")
            if len(parts) >= 4:
                self._preview(parts[2], parts[3])
            else:
                self._json({"error": "not found"}, 404)
        elif path.startswith("/runs/"):
            # serve workspace files for greenfield previews
            parts = path.split("/", 4)
            if len(parts) < 5:
                self._json({"error": "not found"}, 404)
                return
            _, _, rid, arm, rel = parts
            base = (RUNS_DIR / rid / arm).resolve()
            target = self._safe(base, rel or "index.html")
            self._file(target)
        else:
            self._json({"error": "not found"}, 404)

    def _arm_file(self, d: Path, rel: str, which: str):
        """Serve a workspace file: which=base (git) or after (worktree)."""
        if not rel or ".." in rel.split("/"):
            self._json({"error": "bad path"}, 400)
            return
        if which == "base":
            base = metrics._base_ref(d)
            try:
                out = subprocess.run(
                    ["git", "show", f"{base}:{rel}"], cwd=d, check=True,
                    capture_output=True, timeout=30)
                body = out.stdout[:2_000_000]
            except subprocess.CalledProcessError:
                self._json({"error": "not in base"}, 404)
                return
        else:
            p = self._safe(d, rel)
            if not p.is_file() or p.stat().st_size > 2_000_000:
                self._json({"error": "not found"}, 404)
                return
            body = p.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    _PREVIEW_SNIPPET = (
        "<script>window.addEventListener('error',e=>parent.postMessage("
        "{type:'gf-error',message:String(e.message||e.error)},'*'));"
        "window.addEventListener('unhandledrejection',e=>parent.postMessage("
        "{type:'gf-error',message:'rejection: '+String(e.reason)},'*'));"
        "</script>")

    def _preview(self, rid: str, arm: str):
        """Serve the arm's HTML deliverable (metrics.greenfield.target_html,
        falling back to index.html / first top-level *.html) with an
        error-reporting script injected (never on disk)."""
        ws = (RUNS_DIR / rid / arm).resolve()
        names = []
        try:
            run = runner.get_run(rid)
            gf = (((run.data.get("arms", {}).get(arm) or {})
                   .get("metrics") or {}).get("greenfield") or {})
            if gf.get("target_html"):
                names.append(gf["target_html"])
        except Exception:
            pass
        names.append("index.html")
        p = None
        for name in names:
            cand = self._safe(ws, name)
            if cand.is_file():
                p = cand
                break
        if p is None:
            tops = sorted(f for f in ws.glob("*.html") if f.is_file())
            p = tops[0] if tops else None
        if p is None:
            self._json({"error": "no html file produced"}, 404)
            return
        text = p.read_text(encoding="utf-8", errors="replace")
        body = (self._PREVIEW_SNIPPET + text).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _safe(self, base: Path, rel: str) -> Path:
        base = base.resolve()
        t = (base / rel.lstrip("/")).resolve()
        return t if str(t).startswith(str(base)) else base / "__nope__"

    # -- SSE --------------------------------------------------------------
    def _sse(self, rid: str):
        run = runner.get_run(rid)
        if not run:
            self._json({"error": "not found"}, 404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        idx = 0
        try:
            while True:
                with run.cond:
                    while idx < len(run.events):
                        e = run.events[idx]
                        idx += 1
                        msg = e["msg"] or {}
                        payload = {
                            "arm": e["arm"], "t": e["t"],
                            "phase": e.get("phase", "measured"),
                            "update": (msg.get("params", {}) or {}).get(
                                "update") or {"method": msg.get("method"),
                                              "params": msg.get("params")},
                        }
                        self.wfile.write(
                            f"data: {json.dumps(payload, default=str)}\n\n"
                            .encode())
                    done = run.data["status"] in ("done", "error")
                    if not done:
                        run.cond.wait(timeout=15)
                        if idx >= len(run.events):
                            self.wfile.write(b": hb\n\n")
                        continue
                if done:
                    self.wfile.write(b"event: done\ndata: {}\n\n")
                    return
        except (BrokenPipeError, ConnectionResetError, OSError):
            return


def serve(port: int, model: str):
    Handler.model = model
    try:  # warm the model-list cache so /api/models is fast on first hit
        models.warm(devin_cli.find_devin_exe(), auth.extract_api_key())
    except Exception:
        pass
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Serving on http://127.0.0.1:{port}")
    httpd.serve_forever()
