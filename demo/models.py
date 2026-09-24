"""Enumerate the models available to this account via `devin acp`.

Spawns a throwaway `devin acp --model swe` process in a temp directory,
runs initialize + authenticate + session/new, and reads the ``model`` entry
of the ``configOptions`` array (present in the session/new result and echoed
by ``config_option_update`` notifications).

The result is cached in-process for 5 minutes and on disk at
``runs/.models-cache.json`` so the UI loads fast even when the live probe
fails (e.g. CLI busy, token expired). Fallback order:
in-process cache -> live probe -> disk cache -> static default list.
"""
import json
import tempfile
import threading
import time

from .acp_client import AcpClient, AcpTimeoutError
from .paths import RUNS_DIR

DEFAULT_MODEL = "swe"
PROBE_TIMEOUT = 60          # whole-probe budget (s)
NOTIFY_WAIT = 5             # extra wait for config_option_update (s)
MEM_TTL = 300               # in-process cache lifetime (s)
CACHE_FILE = RUNS_DIR / ".models-cache.json"

FALLBACK_MODELS = [
    {"value": "swe", "name": "SWE (latest)"},
    {"value": "glm", "name": "GLM"},
    {"value": "opus", "name": "Claude Opus"},
    {"value": "sonnet", "name": "Claude Sonnet"},
    {"value": "codex", "name": "Codex"},
    {"value": "gemini", "name": "Gemini"},
    {"value": "gpt", "name": "GPT"},
]

_mem: dict = {"at": 0.0, "data": None}
_lock = threading.Lock()


def _model_option(config_options) -> dict | None:
    """Find the model select inside a configOptions array."""
    for opt in config_options or []:
        if isinstance(opt, dict) and (
                opt.get("id") == "model" or opt.get("category") == "model"):
            if isinstance(opt.get("options"), list):
                return opt
    return None


def _option_from_messages(messages: list[dict]) -> dict | None:
    """Scan raw JSON-RPC notifications for a config_option_update payload."""
    for msg in messages:
        params = msg.get("params", {}) or {}
        update = params.get("update", {}) or {}
        opt = _model_option(update.get("configOptions")
                            or params.get("configOptions"))
        if opt:
            return opt
    return None


def _norm_options(opt: dict) -> list[dict]:
    out = []
    for o in opt.get("options") or []:
        if isinstance(o, dict) and o.get("value"):
            out.append({"value": o["value"],
                        "name": o.get("name") or o["value"],
                        "supportsImages": o.get("supportsImages")})
    return out


def parse_model_config(result: dict | None,
                       notifications: list[dict] | None = None) -> dict:
    """Extract {"currentValue", "models"} from a session/new result,
    falling back to config_option_update notifications. Raises if absent."""
    opt = _model_option((result or {}).get("configOptions"))
    if opt is None:
        opt = _option_from_messages(notifications or [])
    if opt is None or not opt.get("options"):
        raise RuntimeError("no model configOptions found in ACP handshake")
    return {"currentValue": opt.get("currentValue"),
            "models": _norm_options(opt)}


def _probe_live(devin_exe: str, api_key: str) -> dict:
    """Spawn `devin acp --model swe`, handshake, read configOptions."""
    with tempfile.TemporaryDirectory(prefix="model-probe-") as tmp:
        client = AcpClient(devin_exe, DEFAULT_MODEL, api_key, cwd=tmp,
                           client_name="skill-demo-model-probe",
                           rpc_timeout=30)
        box: dict = {}

        def work():
            try:
                client.start()
                box["res"] = client.call(
                    "session/new", {"cwd": tmp, "mcpServers": []}, timeout=30)
            except BaseException as e:          # noqa: BLE001 - re-raised below
                box["err"] = e

        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(PROBE_TIMEOUT)
        try:
            if t.is_alive():
                raise AcpTimeoutError(
                    f"model probe timed out after {PROBE_TIMEOUT}s")
            if "err" in box:
                raise box["err"]
            # configOptions may arrive via notification right after session/new
            deadline = time.time() + NOTIFY_WAIT
            while True:
                try:
                    return parse_model_config(box.get("res"),
                                              client.raw_updates)
                except RuntimeError:
                    if time.time() >= deadline:
                        raise
                    time.sleep(0.25)
        finally:
            client.stop()


def _read_disk_cache() -> dict | None:
    try:
        d = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        if d.get("models"):
            return d
    except Exception:
        pass
    return None


def _write_disk_cache(data: dict) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(
            {"at": time.time(), "currentValue": data.get("currentValue"),
             "models": data.get("models")}, indent=2), encoding="utf-8")
    except OSError:
        pass


def list_models(devin_exe: str | None, api_key: str | None,
                force: bool = False) -> dict:
    """Return {"default", "currentValue", "models", "source"}.

    source is "live" (fresh probe), "cache" (in-process or disk cache),
    or "fallback" (static list). Never raises.
    """
    with _lock:
        hit = _mem["data"]
        if not force and hit and time.time() - _mem["at"] < MEM_TTL:
            return dict(hit)
    if devin_exe and api_key:
        try:
            data = _probe_live(devin_exe, api_key)
            data["source"] = "live"
            data["default"] = DEFAULT_MODEL
            with _lock:
                _mem["at"] = time.time()
                _mem["data"] = dict(data)
            _write_disk_cache(data)
            return data
        except Exception:
            pass
    cached = _mem["data"] or _read_disk_cache()
    if cached:
        data = dict(cached)
        data["source"] = "cache"
        data["default"] = DEFAULT_MODEL
        with _lock:
            _mem["at"] = time.time()
            _mem["data"] = dict(data)
        return data
    return {"default": DEFAULT_MODEL, "currentValue": DEFAULT_MODEL,
            "models": list(FALLBACK_MODELS), "source": "fallback"}


def warm(devin_exe: str | None, api_key: str | None) -> None:
    """Kick off a background probe so /api/models is fast on first hit."""
    threading.Thread(target=list_models, args=(devin_exe, api_key),
                     daemon=True).start()


if __name__ == "__main__":
    from .auth import extract_api_key
    from .devin_cli import find_devin_exe
    print(json.dumps(list_models(find_devin_exe(), extract_api_key(),
                                 force=True), indent=2))
