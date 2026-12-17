"""Append-only project memory. All transitions run under a SQLite write lock."""

import json
import sqlite3
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)
]
Category = Literal["goal", "decision", "constraint", "progress", "next_step", "blocker"]
Source = Literal["chatgpt", "claude", "codex", "claude-code"]


class Delta(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    category: Category
    key: Slug
    value: Text


Batch = Annotated[list[Delta], Field(min_length=1, max_length=10)]


class Conflict(ValueError):
    pass


def initialize(con):
    con.execute("""CREATE TABLE IF NOT EXISTS events(
        project TEXT NOT NULL, revision INTEGER NOT NULL, source TEXT NOT NULL,
        action TEXT NOT NULL, category TEXT NOT NULL, key TEXT NOT NULL,
        value TEXT NOT NULL, target INTEGER, previous INTEGER, verdict TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(project,revision))""")
    con.execute(
        "CREATE INDEX IF NOT EXISTS by_key ON events(project,category,key,revision)"
    )


def version(con, project):
    return con.execute(
        "SELECT COALESCE(MAX(revision),0) FROM events WHERE project=?", (project,)
    ).fetchone()[0]


def lock(con, project, expected):
    con.execute("BEGIN IMMEDIATE")
    current = version(con, project)
    if current != expected:
        raise Conflict(
            f"Memory changed to revision {current}. Read again before retrying."
        )


def active(con, project, category, key):
    return con.execute(
        """SELECT * FROM events WHERE project=? AND category=? AND key=?
        AND action IN ('activate','pin','unpin') ORDER BY revision DESC LIMIT 1""",
        (project, category, key),
    ).fetchone()


def append(con, project, source, action, delta, prev, verdict, target=None):
    rev = version(con, project) + 1
    con.execute(
        """INSERT INTO events(project,revision,source,action,category,key,value,target,previous,verdict)
        VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            project,
            rev,
            source,
            action,
            delta.category,
            delta.key,
            delta.value,
            target,
            prev,
            verdict,
        ),
    )
    return {
        "revision": rev,
        "action": action,
        "key": delta.key,
        "category": delta.category,
        "verdict": verdict,
    }


def validate_batch(changes):
    changes = TypeAdapter(Batch).validate_python(changes)
    if len({(d.category, d.key) for d in changes}) != len(changes):
        raise Conflict("Only one update per category and key in a batch.")
    return changes


def apply(con, project, source, expected, changes, verdicts=None, auto=False):
    """Caller owns transaction lifetime. Never trust a verdict supplied by an MCP client."""
    project = TypeAdapter(Slug).validate_python(project)
    changes = validate_batch(changes)
    if verdicts is None:
        verdicts = ["off"] * len(changes)
    lock(con, project, expected)
    results = []
    for d, verdict in zip(changes, verdicts, strict=True):
        row = active(con, project, d.category, d.key)
        prev = row["revision"] if row else None
        if row and row["value"] == d.value:
            results.append(
                {"action": "unchanged", "key": d.key, "category": d.category}
            )
            continue
        if verdict == "reject":
            action = "reject"
        elif (row and row["action"] == "pin") or verdict == "uncertain":
            action = "propose"
        elif d.category == "progress" or (auto and verdict == "approve"):
            action = "activate"
        else:
            action = "propose"
        results.append(append(con, project, source, action, d, prev, verdict))
    return {"revision": version(con, project), "results": results}


def review(con, project, expected, target, action):
    lock(con, project, expected)
    row = con.execute(
        "SELECT * FROM events WHERE project=? AND revision=?", (project, target)
    ).fetchone()
    if not row:
        raise Conflict("Unknown revision.")
    d = Delta(**{k: row[k] for k in ("category", "key", "value")})
    current = active(con, project, d.category, d.key)
    prev = current["revision"] if current else None
    if action in ("pin", "unpin"):
        if prev != target or (current["action"] == "pin") == (action == "pin"):
            raise Conflict("Select an active item with the opposite pin state.")
    elif action in ("approve", "reject"):
        if (
            row["action"] != "propose"
            or row["previous"] != prev
            or con.execute(
                "SELECT 1 FROM events WHERE project=? AND target=?", (project, target)
            ).fetchone()
        ):
            raise Conflict("Proposal is closed or stale. Submit a new one.")
        if action == "approve":
            if current and current["action"] == "pin":
                raise Conflict("Pinned. Unpin and re-propose first.")
            action = "activate"
    else:
        raise Conflict("Invalid review action.")
    return append(con, project, "owner", action, d, prev, "human", target)


def read(con, project, view="active", before=0, limit=10):
    if not con.in_transaction:
        con.execute("BEGIN")
    filters = {
        "history": "1",
        "active": """e.action IN ('activate','pin','unpin') AND NOT EXISTS (
          SELECT 1 FROM events x WHERE x.project=e.project AND x.category=e.category
          AND x.key=e.key AND x.revision>e.revision AND x.action IN ('activate','pin','unpin'))""",
        "pending": """e.action='propose' AND NOT EXISTS (
          SELECT 1 FROM events x WHERE x.project=e.project AND
          (x.target=e.revision OR (x.category=e.category AND x.key=e.key AND
          x.action IN ('activate','pin','unpin') AND x.revision>e.revision)))""",
    }
    rows = con.execute(
        f"""SELECT e.* FROM events e WHERE project=? AND (?=0 OR revision<?)
        AND ({filters[view]}) ORDER BY revision DESC LIMIT ?""",
        (project, before, before, limit + 1),
    ).fetchall()
    return {
        "project": project,
        "revision": version(con, project),
        "view": view,
        "items": [dict(r) for r in rows[:limit]],
        "next_before": rows[limit - 1]["revision"] if len(rows) > limit else None,
    }


def default_path():
    import os
    from pathlib import Path

    return Path(os.getenv("SPLICE_DB", Path.home() / ".splice" / "notes.db"))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Owner review on the database host")
    parser.add_argument("project", type=TypeAdapter(Slug).validate_python)
    parser.add_argument(
        "action",
        choices=["active", "pending", "history", "approve", "reject", "pin", "unpin"],
    )
    parser.add_argument("target", nargs="?", type=int)
    parser.add_argument("--expected", type=int)
    parser.add_argument("--before", type=int, default=0)
    args = parser.parse_args()
    path = default_path()
    if not path.is_file():
        parser.error("Start Splice and save memory first. Check SPLICE_DB.")
    with sqlite3.connect(path) as con:
        con.row_factory = sqlite3.Row
        initialize(con)
        if args.action in ("active", "pending", "history"):
            result = read(con, args.project, args.action, args.before)
        elif args.target is None or args.expected is None:
            parser.error("Supply target revision and --expected PROJECT_REVISION")
        else:
            try:
                result = review(
                    con, args.project, args.expected, args.target, args.action
                )
            except Conflict as exc:
                parser.error(str(exc))
        print(json.dumps(result, indent=2))
