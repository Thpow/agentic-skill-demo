"""ACP probe: inspect what a `devin acp` session reports.

Usage: python -m demo.probe [--model glm]

Creates a greenfield workspace under runs/probe-<ts>/baseline, opens a
session, sends one real prompt plus /session-stats, /usage and /context,
saves all raw traffic to runs/probe-<ts>/probe.jsonl, and prints:
  - distinct sessionUpdate kinds seen
  - any object whose keys mention usage/token/credit/cost/acu
  - agent text for each slash command
  - initialize result (model info if present)
"""
import argparse
import json
import sys
import time
from pathlib import Path

from .acp_client import AcpClient
from .auth import extract_api_key
from .devin_cli import find_devin_exe
from .paths import RUNS_DIR
from .workspace import agent_env, create_workspace

PROMPT_TIMEOUT = 300  # seconds per prompt

_NEEDLE = ("usage", "token", "credit", "cost", "acu")


def _find_needles(obj, path="$", out=None):
    if out is None:
        out = []
    if isinstance(obj, dict):
        if any(any(n in str(k).lower() for n in _NEEDLE) for k in obj):
            out.append((path, obj))
        for k, v in obj.items():
            _find_needles(v, f"{path}.{k}", out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _find_needles(v, f"{path}[{i}]", out)
    return out


def main() -> int:
    # Agent output can contain unicode the Windows console can't encode.
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="glm")
    args = ap.parse_args()

    run_id = f"probe-{int(time.time())}"
    ws = create_workspace(run_id, "baseline", "greenfield")
    out_file = RUNS_DIR / run_id / "probe.jsonl"

    exe = find_devin_exe()
    key = extract_api_key()
    print(f"devin: {exe}")
    print(f"workspace: {ws}")

    prompts = [
        "Create a file hello.txt containing the single word hello, "
        "then reply with exactly: done",
        "/session-stats",
        "/usage",
        "/context",
    ]

    with AcpClient(exe, args.model, key, cwd=str(ws),
                   extra_env=agent_env("greenfield")) as client:
        print("initialize result:")
        print(json.dumps(client.init_result, indent=2)[:4000])

        sid = client.new_session(str(ws))
        print(f"session: {sid}")

        replies = []
        for p in prompts:
            print(f"\n=== prompt: {p[:60]}")
            try:
                res = client.prompt(sid, p, timeout=PROMPT_TIMEOUT)
            except Exception as e:
                print(f"PROMPT FAILED: {e}")
                replies.append((p, f"<error: {e}>"))
                continue
            text = AcpClient.extract_text(res["updates"])
            replies.append((p, text))
            print(f"stopReason={res['stopReason']} "
                  f"updates={len(res['updates'])}")
            print(f"raw result: {json.dumps(res['raw'])[:2000]}")

    # persist everything
    with out_file.open("w", encoding="utf-8") as f:
        for m in client.raw_updates:
            f.write(json.dumps({"dir": "in", **m}) + "\n")
        for m in client.raw_results:
            f.write(json.dumps({"dir": "result", **m}) + "\n")
    print(f"\nwrote {out_file}")

    kinds = sorted({
        m.get("params", {}).get("update", {}).get("sessionUpdate")
        for m in client.raw_updates if m.get("method") == "session/update"
    } - {None})
    print(f"\nsessionUpdate kinds: {kinds}")

    print("\n=== objects mentioning usage/token/credit/cost/acu ===")
    found = _find_needles(client.raw_updates) + _find_needles(client.raw_results)
    if not found:
        print("(none)")
    for path, obj in found:
        print(f"{path}: {json.dumps(obj)[:2000]}")

    print("\n=== slash command replies ===")
    for p, text in replies[1:]:
        print(f"--- {p}\n{text}\n")

    stderr = client.get_stderr()
    if stderr:
        print("=== devin stderr (tail) ===")
        print("\n".join(stderr[-20:]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
