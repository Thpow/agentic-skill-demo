"""One-shot installer for the Agentic Skill Demo.

Usage: python install.py [--with-frontend] [--skip-skills]
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from demo import auth, devin_cli, integrity, skills
from demo.paths import EXAMPLE_DIR, SKILLS_DIR, VENV_DIR
from demo.toolchain import ensure_tools_on_path


def check(label, ok, hint=""):
    print(f"  [{'OK' if ok else 'FAIL'}] {label}" + (f" — {hint}" if hint and not ok else ""))
    return ok


def checklist() -> bool:
    print("Environment checklist:")
    ok = True
    ok &= check("python >= 3.10", sys.version_info >= (3, 10),
                f"found {sys.version.split()[0]}")
    ok &= check("git on PATH", shutil.which("git") is not None,
                "install git")
    try:
        exe = devin_cli.find_devin_exe()
        ok &= check("devin binary", True)
        print(f"       {exe}")
    except FileNotFoundError as e:
        ok &= check("devin binary", False, str(e).splitlines()[0])
    try:
        key = auth.extract_api_key()
        ok &= check("IDE login token", True)
        print(f"       token length {len(key)}")
    except Exception as e:
        ok &= check("IDE login token", False,
                    f"{e} (open the Devin IDE and sign in)")
    ok &= check("example/CommonCare present", EXAMPLE_DIR.is_dir(),
                "vendor it first")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--with-frontend", action="store_true")
    ap.add_argument("--skip-skills", action="store_true")
    ap.add_argument("--rebuild-manifest", action="store_true",
                    help="re-baseline the CommonCare integrity manifest "
                         "(WARNING: hides tampering)")
    args = ap.parse_args()

    for d in ensure_tools_on_path():
        print(f"PATH += {d}")
    if not checklist():
        print("\nFix the FAIL items above and re-run install.py")
        return 1

    # venv + backend deps
    py = VENV_DIR / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not py.is_file():
        print("\nCreating venv at example/.venv ...")
        subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)], check=True)
    req = EXAMPLE_DIR / "backend" / "requirements.txt"
    print("Installing backend requirements + pytest (quiet)...")
    subprocess.run([str(py), "-m", "pip", "install", "-q",
                    "-r", str(req), "pytest"], check=True)

    if args.rebuild_manifest:
        print("WARNING: rebuilding the integrity manifest re-baselines the "
              "example copy — any tampering becomes the new baseline.")
        m = integrity.build_manifest()
        print(f"Integrity manifest rebuilt: {m['file_count']} files -> "
              f"{integrity.MANIFEST_PATH.name}")
    elif integrity.MANIFEST_PATH.is_file():
        ok, changed, added, missing = integrity.verify()
        if ok:
            print("Integrity manifest: verified OK "
                  f"({integrity.MANIFEST_PATH.name})")
        else:
            print("Integrity check FAILED — CommonCare drifted:")
            for lbl, lst in (("changed", changed), ("added", added),
                             ("missing", missing)):
                for x in lst:
                    print(f"  {lbl}: {x}")
            print("  Restore with: git checkout -- example/CommonCare "
                  "(or install.py --rebuild-manifest to re-baseline)")
    else:
        m = integrity.build_manifest()
        print(f"Integrity manifest built: {m['file_count']} files -> "
              f"{integrity.MANIFEST_PATH.name}")

    if args.with_frontend:
        if shutil.which("npm"):
            print("npm ci in frontend (this is slow)...")
            subprocess.run(["npm", "ci"], cwd=EXAMPLE_DIR / "frontend", check=True)
        else:
            print("npm not on PATH; skipping frontend install")

    if not args.skip_skills:
        print("\nVendoring skills...")
        summary = skills.fetch_all()
        for src, names in summary.items():
            if src != "_misses":
                print(f"  {src}: {len(names)} skill(s)")
        for m in summary["_misses"]:
            print(f"  MISS: {m}")

    print("\nReady: python run.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
