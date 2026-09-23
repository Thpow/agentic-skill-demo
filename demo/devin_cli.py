"""Locate the Devin CLI binary."""
import os
import shutil

IDE_PATH = os.path.expandvars(
    r"%LOCALAPPDATA%\Programs\Devin\resources\app\extensions\windsurf\devin\bin\devin.exe"
)
MAC_PATH = "/Applications/Devin.app/Contents/Resources/app/extensions/windsurf/devin/bin/devin"
LOCAL_BIN = os.path.expanduser("~/.local/bin/devin")


def find_devin_exe() -> str:
    """Return the path to the devin binary, searching in priority order."""
    tried = []
    env = os.environ.get("DEVIN_EXE")
    if env:
        if os.path.isfile(env):
            return env
        tried.append(f"DEVIN_EXE={env} (not a file)")
    else:
        tried.append("DEVIN_EXE (unset)")

    if os.path.isfile(IDE_PATH):
        return IDE_PATH
    tried.append(IDE_PATH)

    exe = shutil.which("devin")
    if exe:
        return exe
    tried.append("devin on PATH")

    if os.path.isfile(MAC_PATH):
        return MAC_PATH
    tried.append(MAC_PATH)

    if os.path.isfile(LOCAL_BIN):
        return LOCAL_BIN
    tried.append(LOCAL_BIN)

    raise FileNotFoundError(
        "Could not find the devin binary. Looked in:\n  - "
        + "\n  - ".join(tried)
        + "\nInstall the Devin IDE/CLI or set DEVIN_EXE."
    )
