"""Put a usable git + bash on PATH (Windows).

Resolution order:
  1. nothing to do if `git` works and `bash` isn't the WSL launcher stub
  2. portable Git for Windows at %LOCALAPPDATA%\\PortableGit (install.py
     --with-tools / the setup docs install it there; provides git AND
     Git Bash, which the agent's bash-flavored exec commands need)
  3. newest git bundled inside GitHub Desktop (git only, no bash)
"""
import os
import shutil
import sys
from pathlib import Path

_PORTABLE_GIT = Path(os.environ.get("LOCALAPPDATA", "")) / "PortableGit"
_GHD_ROOT = Path(os.environ.get("LOCALAPPDATA", "")) / "GitHubDesktop"


def _real_bash() -> bool:
    bash = shutil.which("bash")
    if not bash:
        return False
    low = bash.lower()
    # the System32/WindowsApps `bash` is the WSL launcher stub, not a shell
    return "system32" not in low and "windowsapps" not in low


def _github_desktop_git() -> Path | None:
    best: Path | None = None
    for p in _GHD_ROOT.glob("app-*/resources/app/git/cmd/git.exe"):
        if best is None or p.stat().st_mtime > best.stat().st_mtime:
            best = p
    return best.parent if best else None


def ensure_tools_on_path() -> list[str]:
    """Prepend missing git/bash dirs to os.environ['PATH'].

    Mutates this process's environment, so everything spawned later —
    workspace git ops, `devin acp` children and their exec'd commands —
    inherits it. No-op off Windows. Returns the dirs added.
    """
    if sys.platform != "win32":
        return []
    have_git = shutil.which("git") is not None
    have_bash = _real_bash()
    added: list[Path] = []
    pg = _PORTABLE_GIT
    if (not have_git or not have_bash) and (pg / "bin" / "bash.exe").is_file():
        # bin first so `bash` wins; cmd last so `git` resolves too
        added = [pg / "bin", pg / "usr" / "bin", pg / "cmd"]
    elif not have_git:
        ghd = _github_desktop_git()
        if ghd:
            added = [ghd]
    elif not have_bash:
        # real git present but bash hits the WSL stub: a Git for Windows
        # install keeps bash.exe in the sibling bin/ of cmd/
        cand = Path(shutil.which("git")).parent.parent / "bin"
        if (cand / "bash.exe").is_file():
            added = [cand]
    if added:
        os.environ["PATH"] = (os.pathsep.join(str(d) for d in added)
                              + os.pathsep + os.environ.get("PATH", ""))
    return [str(d) for d in added]
