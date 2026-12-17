"""Optional local Stop hook. Only copy an explicitly marked progress line."""

import json
import os
import sqlite3
import sys
from argparse import ArgumentParser
from pathlib import Path

import memory


def capture(event, project, source, root, path):
    if (
        event.get("hook_event_name") != "Stop"
        or event.get("stop_hook_active")
        or not event.get("cwd")
    ):
        return
    if Path(event["cwd"]).resolve() != root.resolve():
        return
    text = event.get("last_assistant_message") or ""
    lines = [
        s.removeprefix("SPLICE_PROGRESS: ").strip()
        for s in text.splitlines()
        if s.startswith("SPLICE_PROGRESS: ")
    ]
    if len(lines) != 1 or not lines[0] or len(lines[0]) > 1500:
        return
    d = memory.Delta(category="progress", key=source, value=lines[0])
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sqlite3.connect(path, timeout=2) as con:
        con.row_factory = sqlite3.Row
        memory.initialize(con)
        memory.apply(con, project, source, memory.version(con, project), [d])


if __name__ == "__main__":
    os.umask(0o077)
    parser = ArgumentParser()
    parser.add_argument("project")
    parser.add_argument("source", choices=["codex", "claude-code"])
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    try:
        capture(
            json.load(sys.stdin),
            args.project,
            args.source,
            args.root,
            memory.default_path(),
        )
    except (ValueError, sqlite3.Error, OSError):
        print("Splice skipped invalid or conflicting progress.", file=sys.stderr)
