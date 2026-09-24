"""Create per-run workspaces and the agent environment."""
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

from .paths import EXAMPLE_DIR, RUNS_DIR, VENV_DIR


def _link_node_modules(src: Path, dst: Path) -> None:
    """Link src's node_modules into dst (junction/symlink)."""
    target = src / "frontend" / "node_modules"
    if not target.is_dir():
        return
    link = dst / "frontend" / "node_modules"
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if sys.platform == "win32":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                check=True, capture_output=True)
        else:
            raise


def create_workspace(run_id: str, arm: str, mode: str,
                     prepare: Callable[[Path], None] | None = None) -> Path:
    """Create runs/<run_id>/<arm>/, populate it, and git-commit a `base`.

    ``prepare`` (e.g. a skills.install_into partial) runs after population but
    before the base commit, so installed skills don't pollute the agent diff.
    """
    assert arm and "/" not in arm and ".." not in arm, arm
    dst = RUNS_DIR / run_id / arm
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)

    if mode == "brownfield":
        shutil.copytree(
            EXAMPLE_DIR, dst,
            ignore=shutil.ignore_patterns(
                "node_modules", ".git", "__pycache__", ".pytest_cache", "dist"))
        _link_node_modules(EXAMPLE_DIR, dst)
        _make_arm_venv(dst)
    elif mode == "greenfield":
        dst.mkdir(parents=True)
        (dst / "README.md").write_text("Create index.html here.\n",
                                       encoding="utf-8")
    else:
        raise ValueError(f"unknown mode {mode!r}")

    if prepare:
        prepare(dst)

    subprocess.run(["git", "init", "-q"], cwd=dst, check=True)
    subprocess.run(["git", "add", "-A"], cwd=dst, check=True)
    subprocess.run(
        ["git", "-c", "user.name=demo", "-c", "user.email=demo@local",
         "commit", "-q", "-m", "base"],
        cwd=dst, check=True)
    subprocess.run(["git", "tag", "base"], cwd=dst, check=True)
    return dst


def _site_packages(venv: Path) -> Path:
    if sys.platform == "win32":
        return venv / "Lib" / "site-packages"
    for d in (venv / "lib").glob("python*/site-packages"):
        return d
    return venv / "lib" / "site-packages"


def _make_arm_venv(dst: Path) -> None:
    """Create an isolated per-arm venv that shares the big package set.

    The arm venv is created --without-pip (fast), then ensurepip runs so the
    agent's `pip install X` lands HERE, not in the shared example/.venv.
    A shared.pth adds the shared venv's site-packages for flask/pytest etc.
    """
    shared_py = VENV_DIR / ("Scripts/python.exe" if sys.platform == "win32"
                            else "bin/python")
    if not shared_py.is_file():
        return  # no shared venv; agent will use system python
    venv = dst / ".venv"
    subprocess.run([str(shared_py), "-m", "venv", "--without-pip", str(venv)],
                   check=True, capture_output=True)
    sp = _site_packages(venv)
    sp.mkdir(parents=True, exist_ok=True)
    (sp / "shared.pth").write_text(
        str(_site_packages(VENV_DIR)) + "\n", encoding="utf-8")
    arm_py = venv / ("Scripts/python.exe" if sys.platform == "win32"
                     else "bin/python")
    subprocess.run([str(arm_py), "-m", "ensurepip", "-q"],
                   check=False, capture_output=True, timeout=120)
    # keep the venv out of every diff
    excl = dst / ".git" / "info" / "exclude"
    excl.parent.mkdir(parents=True, exist_ok=True)
    with excl.open("a", encoding="utf-8") as f:
        f.write(".venv/\n")


def agent_env(mode: str, ws: Path | None = None) -> dict:
    """os.environ copy with the arm's (or shared example) venv on PATH."""
    env = os.environ.copy()
    venv = None
    if ws:
        cand = Path(ws) / ".venv"
        if cand.is_dir():
            venv = cand
    if venv is None and VENV_DIR.is_dir():
        venv = VENV_DIR
    if venv:
        scripts = venv / ("Scripts" if sys.platform == "win32" else "bin")
        env["PATH"] = str(scripts) + os.pathsep + env.get("PATH", "")
        env["VIRTUAL_ENV"] = str(venv)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env
