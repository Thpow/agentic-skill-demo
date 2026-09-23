"""Extract the Devin IDE's auth token from its local state database.

The IDE (Windsurf/Devin desktop) stores its API key in the VSCode global
state SQLite DB. We read it and expose it as WINDSURF_API_KEY for the
`devin acp` subprocess, which accepts that env var for authentication.
"""
import json
import os
import sqlite3
import sys


def _state_db_path() -> str:
    return os.path.join(
        os.environ["APPDATA"], "devin", "User", "globalStorage", "state.vscdb"
    )


def extract_api_key() -> str:
    """Return the IDE's API key string (e.g. 'devin-session-token$eyJ...')."""
    db = _state_db_path()
    if not os.path.isfile(db):
        raise FileNotFoundError(
            f"Devin IDE state DB not found at {db}.\n"
            "Make sure the Devin IDE is installed and you are logged in."
        )
    conn = sqlite3.connect(db)
    try:
        row = conn.execute(
            "SELECT value FROM ItemTable WHERE key='windsurfAuthStatus'"
        ).fetchone()
        if row is None:
            raise RuntimeError(
                "No windsurfAuthStatus in IDE state DB. "
                "Log into the Devin IDE first."
            )
        data = json.loads(row[0])
        api_key = data.get("apiKey")
        if not api_key:
            raise RuntimeError("IDE auth status has no apiKey field.")
        return api_key
    finally:
        conn.close()


def main() -> None:
    try:
        key = extract_api_key()
        print(f"Found IDE auth token ({len(key)} chars)")
        print(key, file=sys.stderr)
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
