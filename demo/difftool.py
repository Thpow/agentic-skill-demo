"""Parse unified diffs into per-file hunk structures for the UI."""
import re
from pathlib import Path

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_patch(patch: str) -> list[dict]:
    """-> [{path, status, old_path?, hunks:[{header, lines:[{type,old_no,new_no,text}]}]}]"""
    files = []
    cur = None
    hunk = None
    old_no = new_no = 0
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            cur = {"path": None, "old_path": None, "status": "modified",
                   "hunks": []}
            files.append(cur)
            hunk = None
            m = re.match(r"diff --git a/(.+?) b/(.+)$", line)
            if m:
                cur["old_path"], cur["path"] = m.group(1), m.group(2)
        elif cur is None:
            continue
        elif line.startswith("new file mode"):
            cur["status"] = "added"
        elif line.startswith("deleted file mode"):
            cur["status"] = "deleted"
        elif line.startswith("rename from "):
            cur["status"] = "renamed"
            cur["old_path"] = line[len("rename from "):]
        elif line.startswith("rename to "):
            cur["status"] = "renamed"
            cur["path"] = line[len("rename to "):]
        elif line.startswith("similarity index"):
            cur["status"] = "renamed"
        elif line.startswith("+++ b/") or line == "+++ /dev/null":
            if line.startswith("+++ b/"):
                cur["path"] = line[6:]
        elif line.startswith("--- a/") or line == "--- /dev/null":
            if line.startswith("--- a/"):
                cur["old_path"] = line[6:]
        elif m := _HUNK.match(line):
            old_no = int(m.group(1))
            new_no = int(m.group(3))
            hunk = {"header": line, "lines": []}
            cur["hunks"].append(hunk)
        elif hunk is not None:
            if line.startswith("+"):
                hunk["lines"].append({"type": "+", "old_no": None,
                                      "new_no": new_no, "text": line[1:]})
                new_no += 1
            elif line.startswith("-"):
                hunk["lines"].append({"type": "-", "old_no": old_no,
                                      "new_no": None, "text": line[1:]})
                old_no += 1
            elif line.startswith("\\"):
                pass  # "\ No newline at end of file"
            else:
                text = line[1:] if line.startswith(" ") else line
                hunk["lines"].append({"type": " ", "old_no": old_no,
                                      "new_no": new_no, "text": text})
                old_no += 1
                new_no += 1
    for f in files:
        if f["path"] is None and f["old_path"]:
            f["path"] = f["old_path"]
        if f["status"] == "modified" and f["old_path"] and f["path"] \
                and f["old_path"] != f["path"]:
            f["status"] = "renamed"
    return files
