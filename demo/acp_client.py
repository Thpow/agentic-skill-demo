"""ACP (Agent Client Protocol) client.

Speaks JSON-RPC 2.0 over stdin/stdout with a `devin acp` subprocess.
Adapted from devin-autopilot/autopilot/acp_client.py with additions:
  - every notification is appended raw to ``self.raw_updates``
  - ``prompt()`` returns {"stopReason", "updates", "raw"} where ``raw`` is the
    raw JSON-RPC result of session/prompt
  - ``extra_env`` is merged into the subprocess environment
"""
import json
import logging
import os
import queue
import re as _re
import subprocess
import threading
from typing import Any

logger = logging.getLogger(__name__)

_RATE_LIMIT_PATTERNS = [
    _re.compile(r"reset\s+in\s+(\d+)\s*minutes?", _re.IGNORECASE),
    _re.compile(r"reset\s+in\s+(\d+)\s*seconds?", _re.IGNORECASE),
    _re.compile(r"reset\s+in\s+(\d+)\s*hours?", _re.IGNORECASE),
]


def _parse_rate_limit_reset(text: str) -> int:
    for pat in _RATE_LIMIT_PATTERNS:
        m = pat.search(text)
        if m:
            val = int(m.group(1))
            if "hour" in pat.pattern.lower():
                return val * 3600
            if "minute" in pat.pattern.lower():
                return val * 60
            return val
    return 1200


class AcpError(Exception):
    """Base error for all ACP client failures."""


class AcpTransportError(AcpError):
    """Low-level transport failure communicating with the devin acp subprocess."""


class AcpProcessCrashed(AcpTransportError):
    def __init__(self, message: str, exit_code: int | None = None,
                 stderr: list[str] | None = None):
        super().__init__(message)
        self.exit_code = exit_code
        self.stderr = list(stderr) if stderr else []


class AcpTimeoutError(AcpError, TimeoutError):
    """A JSON-RPC call did not complete within the configured timeout."""


class AcpRateLimitError(AcpError):
    def __init__(self, message: str, reset_seconds: int = 1200):
        super().__init__(message)
        self.reset_seconds = reset_seconds


class AcpClient:
    """Manages one `devin acp` subprocess and its JSON-RPC communication."""

    def __init__(self, devin_exe: str, model: str, api_key: str,
                 cwd: str, client_name: str = "agentic-skill-demo",
                 rpc_timeout: float = 120.0,
                 extra_env: dict | None = None):
        self.devin_exe = devin_exe
        self.model = model
        self.api_key = api_key
        self.cwd = cwd
        self.client_name = client_name
        self.rpc_timeout = rpc_timeout
        self.extra_env = dict(extra_env or {})
        self._proc: subprocess.Popen | None = None
        self._next_id = 1
        self._id_lock = threading.Lock()
        self._responses: dict[int | str, queue.Queue] = {}
        self._lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._initialized = False
        self._init_result: dict = {}
        self._notification_handlers: list = []
        self._request_handlers: dict[str, Any] = {}
        self._stderr_lines: list[str] = []
        self._dead = False
        self._crash_lock = threading.Lock()
        self._crash_exc: AcpProcessCrashed | None = None
        # Raw capture: every server->client notification, verbatim.
        self.raw_updates: list[dict] = []
        # Raw capture: full JSON-RPC responses keyed by request id.
        self.raw_results: list[dict] = []

    # -- lifecycle -------------------------------------------------------
    def start(self) -> None:
        with self._crash_lock:
            self._dead = False
            self._crash_exc = None
        env = os.environ.copy()
        env.update(self.extra_env)
        env["WINDSURF_API_KEY"] = self.api_key
        env["DEVIN_PERMISSION_MODE"] = "dangerous"
        self._proc = subprocess.Popen(
            [self.devin_exe, "--permission-mode", "dangerous", "acp", "--model", self.model],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=self.cwd,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stderr_thread.start()
        self._initialize()

    def stop(self) -> None:
        with self._crash_lock:
            self._dead = True
        if self._proc:
            try:
                self._proc.stdin.close()
            except Exception:
                pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    # -- JSON-RPC transport ----------------------------------------------
    def _next_request_id(self) -> int:
        with self._id_lock:
            rid = self._next_id
            self._next_id += 1
            return rid

    def _mark_crashed(self, reason: str, exit_code: int | None = None,
                      stderr: list[str] | None = None) -> None:
        with self._crash_lock:
            if self._dead:
                return
            self._dead = True
            exc = AcpProcessCrashed(
                reason, exit_code=exit_code,
                stderr=stderr if stderr is not None else list(self._stderr_lines),
            )
            self._crash_exc = exc
            pending = list(self._responses.items())
            self._responses.clear()
        for _, q in pending:
            q.put(exc)
        logger.error("ACP process crashed: %s", reason)

    def _send(self, obj: dict) -> None:
        with self._crash_lock:
            if self._dead:
                raise self._crash_exc or AcpProcessCrashed("ACP process is not running")
        proc = self._proc
        if not proc or not proc.stdin:
            self._mark_crashed("ACP process stdin is not available")
            raise AcpProcessCrashed("ACP process stdin is not available")
        data = json.dumps(obj) + "\n"
        result_q: queue.Queue = queue.Queue()

        def _write() -> None:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
                result_q.put(None)
            except (BrokenPipeError, OSError, ValueError) as e:
                result_q.put(AcpTransportError(f"Failed to write to ACP stdin: {e}"))

        t = threading.Thread(target=_write, daemon=True)
        t.start()
        try:
            res = result_q.get(timeout=self.rpc_timeout)
        except queue.Empty:
            raise AcpTimeoutError(
                f"Timed out writing to ACP stdin after {self.rpc_timeout}s "
                f"(method={obj.get('method')!r})"
            )
        if res is not None:
            self._mark_crashed(str(res))
            raise res

    def _read_loop(self) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            self._mark_crashed("ACP process stdout is not available")
            return
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("ACP: skipping malformed JSON line: %r", line[:200])
                    continue
                if not isinstance(msg, dict):
                    continue
                try:
                    self._dispatch(msg)
                except Exception:
                    logger.exception("ACP: error dispatching JSON-RPC message")
        except Exception:
            logger.exception("ACP: reader thread crashed")
        finally:
            exit_code = None
            try:
                exit_code = proc.poll()
                if exit_code is None:
                    proc.wait(timeout=2)
                    exit_code = proc.returncode
            except Exception:
                pass
            self._mark_crashed(
                f"ACP process closed stdout (exit_code={exit_code})",
                exit_code=exit_code,
            )

    def _read_stderr(self) -> None:
        proc = self._proc
        if not proc or not proc.stderr:
            return
        try:
            for line in proc.stderr:
                self._stderr_lines.append(line.rstrip())
                if len(self._stderr_lines) > 50:
                    self._stderr_lines = self._stderr_lines[-50:]
        except Exception:
            logger.exception("ACP: stderr reader thread crashed")

    def _dispatch(self, msg: dict) -> None:
        if "id" in msg and ("result" in msg or "error" in msg):
            self.raw_results.append(msg)
            q = self._responses.pop(msg["id"], None)
            if q is not None:
                q.put(msg)
        elif "method" in msg and "id" in msg:
            self.raw_updates.append(msg)
            self._handle_server_request(msg)
        elif "method" in msg:
            self.raw_updates.append(msg)
            self._handle_notification(msg)

    def _handle_notification(self, msg: dict) -> None:
        for handler in self._notification_handlers:
            try:
                handler(msg)
            except Exception:
                pass

    def _handle_server_request(self, msg: dict) -> None:
        method = msg.get("method", "")
        rid = msg.get("id")
        if rid is None:
            return
        handler = self._request_handlers.get(method)
        if handler:
            try:
                result = handler(msg.get("params", {}))
                self._send({"jsonrpc": "2.0", "id": rid, "result": result})
            except Exception as e:
                try:
                    self._send({"jsonrpc": "2.0", "id": rid,
                                "error": {"code": -1, "message": str(e)}})
                except Exception:
                    pass
        else:
            try:
                if "permission" in method:
                    self._send({"jsonrpc": "2.0", "id": rid, "result": {"outcome": "allow"}})
                else:
                    self._send({"jsonrpc": "2.0", "id": rid, "result": {}})
            except Exception:
                pass

    def call(self, method: str, params: dict | None = None, timeout: int = 1800) -> Any:
        with self._crash_lock:
            if self._dead:
                raise self._crash_exc or AcpProcessCrashed("ACP process is not running")
        rid = self._next_request_id()
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._responses[rid] = q
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        except BaseException:
            with self._lock:
                self._responses.pop(rid, None)
            raise
        try:
            msg = q.get(timeout=timeout)
        except queue.Empty:
            with self._lock:
                self._responses.pop(rid, None)
            raise AcpTimeoutError(
                f"Timeout waiting for response to {method} (id={rid}) after {timeout}s"
            )
        if isinstance(msg, Exception):
            with self._lock:
                self._responses.pop(rid, None)
            raise msg
        if "error" in msg:
            err_str = json.dumps(msg["error"])
            lower = err_str.lower()
            if ("rate limit" in lower or "message rate limit" in lower
                    or "quota" in lower or "resource_exhausted" in lower):
                reset_seconds = _parse_rate_limit_reset(err_str)
                if "quota" in lower and reset_seconds == 1200:
                    reset_seconds = 86400
                raise AcpRateLimitError(
                    f"{method} rate-limited or quota-exhausted: {err_str}",
                    reset_seconds=reset_seconds,
                )
            raise AcpError(f"{method} error: {err_str}")
        return msg.get("result")

    # -- ACP protocol methods -------------------------------------------
    @property
    def init_result(self) -> dict:
        return self._init_result

    def _initialize(self) -> None:
        result = self.call("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
            },
            "clientInfo": {
                "name": self.client_name,
                "title": self.client_name,
                "version": "1.0.0",
            },
        }, timeout=30)
        self._init_result = result
        self._authenticate()
        self._initialized = True
        return result

    def _authenticate(self) -> None:
        auth_methods = self._init_result.get("authMethods", [])
        if not auth_methods:
            return
        method_id = auth_methods[0]["id"]
        self.call("authenticate", {
            "methodId": method_id,
            "meta": {"api_key": self.api_key},
        }, timeout=30)

    def new_session(self, cwd: str) -> str:
        result = self.call("session/new", {"cwd": cwd, "mcpServers": []}, timeout=30)
        return result["sessionId"]

    def prompt(self, session_id: str, text: str,
               on_update=None, timeout: int = 1800) -> dict:
        """Send a prompt; returns {"stopReason", "updates", "raw"}.

        ``updates`` is the list of update params objects; ``raw`` is the raw
        JSON-RPC result of session/prompt.
        """
        updates: list[dict] = []

        def handler(msg):
            if msg.get("method") != "session/update":
                return
            params = msg.get("params", {})
            update = params.get("update", {})
            updates.append(update)
            if on_update:
                on_update(update)

        self._notification_handlers.append(handler)
        try:
            result = self.call("session/prompt", {
                "sessionId": session_id,
                "prompt": [{"type": "text", "text": text}],
            }, timeout=timeout)
        finally:
            self._notification_handlers.remove(handler)

        return {"stopReason": (result or {}).get("stopReason"),
                "updates": updates, "raw": result}

    @staticmethod
    def extract_text(updates: list[dict]) -> str:
        parts: list[str] = []
        for u in updates:
            kind = u.get("sessionUpdate")
            if kind == "agent_message_chunk":
                content = u.get("content", {})
                if content.get("type") == "text":
                    parts.append(content.get("text", ""))
            elif kind == "tool_call":
                title = u.get("title", "")
                if title:
                    parts.append(f"[tool: {title}]")
            elif kind == "tool_call_update":
                status = u.get("status", "")
                if status == "completed":
                    content_list = u.get("content", [])
                    for item in (content_list if isinstance(content_list, list) else []):
                        inner = item.get("content", {}) if isinstance(item, dict) else {}
                        if inner.get("type") == "text":
                            txt = inner.get("text", "")
                            if txt:
                                parts.append(f"[tool result: {txt[:500]}]")
        return "".join(parts)

    def get_stderr(self) -> list[str]:
        return list(self._stderr_lines)
