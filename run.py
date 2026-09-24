"""Agentic Skill Demo — entry point.

Usage: python run.py [--port 8787] [--model swe] [--no-browser]
"""
import argparse
import sys
import threading
import webbrowser

from demo import auth, devin_cli, skills
from demo.paths import EXAMPLE_DIR, SKILLS_DIR, VENV_DIR
from demo.toolchain import ensure_tools_on_path


def checklist() -> bool:
    ok = True
    try:
        exe = devin_cli.find_devin_exe()
        print(f"devin binary : {exe}")
    except FileNotFoundError as e:
        print(f"devin binary : NOT FOUND\n{e}")
        ok = False
    try:
        key = auth.extract_api_key()
        print(f"IDE token    : OK ({len(key)} chars)")
    except Exception as e:
        print(f"IDE token    : FAIL — {e}")
        ok = False
    manifest = skills.load_manifest()
    print(f"skills       : {len(manifest)} vendored in {SKILLS_DIR}")
    print(f"example app  : {'present' if EXAMPLE_DIR.is_dir() else 'MISSING'}")
    print(f"venv         : {'present' if VENV_DIR.is_dir() else 'MISSING'}")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--model", default="swe")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    print("Agentic Skill Demo\n")
    for d in ensure_tools_on_path():
        print(f"PATH += {d}")
    if not checklist():
        print("\nEnvironment check failed — run install.py and fix the above.")
        return 1

    from demo import server
    url = f"http://127.0.0.1:{args.port}"
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    print(f"\nmodel={args.model}  Open {url}  (Ctrl+C to stop)")
    try:
        server.serve(args.port, args.model)
    except KeyboardInterrupt:
        print("\nbye")
    return 0


if __name__ == "__main__":
    sys.exit(main())
