import json
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from fastmcp import Client

import evaluate
import memory
from server import build
from stop_hook import capture


def check_store(path):
    with sqlite3.connect(path) as con:
        con.row_factory = sqlite3.Row
        memory.initialize(con)

        def write(rev, value, verdict="off", auto=False):
            with con:
                return memory.apply(
                    con,
                    "loopy",
                    "claude",
                    rev,
                    [{"category": "decision", "key": "database", "value": value}],
                    [verdict],
                    auto,
                )

        def decide(rev, target, action="approve"):
            with con:
                return memory.review(con, "loopy", rev, target, action)

        def items(view="active"):
            with con:
                return memory.read(con, "loopy", view, limit=20)["items"]

        def blocked(*args):
            try:
                decide(*args)
            except memory.Conflict:
                return
            raise AssertionError("Expected conflict")

        write(0, "PostgreSQL")
        assert not items()
        decide(1, 1)
        write(2, "SQLite", "approve")
        assert items()[0]["value"] == "PostgreSQL"
        blocked(2, 3)
        write(3, "MySQL")
        decide(4, 3)
        blocked(5, 4)
        assert not items("pending") and items()[0]["value"] == "SQLite"
        decide(5, 5, "pin")
        write(6, "MySQL", "approve", True)
        blocked(7, 7)
        decide(7, 6, "unpin")
        blocked(8, 7)
        write(8, "MySQL", "approve", True)
        write(9, "PostgreSQL", "reject", True)
        assert items()[0]["value"] == "MySQL" and len(items("history")) == 10
        write(10, "SQLite")
        decide(11, 11, "reject")
        blocked(12, 11)
        assert len(items("history")) == 12
        assert write(12, "MySQL")["revision"] == 12
        assert not memory.read(con, "other")["items"]


async def check_mcp(a, b):
    base = {"project": "shared", "source": "codex", "expected_revision": 0}
    progress = {"category": "progress", "key": "build", "value": "tests pass"}
    decision = {"category": "decision", "key": "database", "value": "SQLite"}
    for bad in [
        [progress, progress],
        [dict(decision, approved=True)],
        [],
        [dict(progress, value=" ")],
    ]:
        assert (
            await a.call_tool(
                "update_memory", dict(base, changes=bad), raise_on_error=False
            )
        ).is_error
    import asyncio

    result = await asyncio.gather(
        *(
            c.call_tool(
                "update_memory",
                dict(base, changes=[progress, decision]),
                raise_on_error=False,
            )
            for c in [a, b]
        )
    )
    assert sum(r.is_error for r in result) == 1
    data = (await b.call_tool("read_memory", {"project": "shared"})).data
    assert data["revision"] == 2 and [x["value"] for x in data["items"]] == [
        "tests pass"
    ]
    assert (
        await a.call_tool("read_memory", {"project": "shared", "view": "pending"})
    ).data["items"][0]["value"] == "SQLite"
    assert (
        await a.call_tool(
            "read_memory", {"project": "shared", "view": "history", "limit": 1}
        )
    ).data["next_before"] == 2
    assert (await b.call_tool("read_context", {"project": "shared"})).data[
        "snapshots"
    ] == []
    assert (
        next(
            r
            for r in (await b.call_tool("list_projects", {})).data
            if r["project"] == "shared"
        )["memory_revision"]
        == 2
    )


async def fake_models(path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            data = json.loads(request["messages"][1]["content"])
            question = "?" in data["excerpt"]
            if request["model"] == "extract":
                output = {
                    "changes": [
                        {"category": "decision", "key": "database", "value": "SQLite"}
                    ]
                }
            else:
                output = {"verdict": "reject" if question else "approve"}
            if data["excerpt"] == "broken" and request["model"] == "judge":
                output = {"bad": 1}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {"choices": [{"message": {"content": json.dumps(output)}}]}
                ).encode()
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with patch.dict(
            os.environ,
            SPLICE_API_URL=f"http://127.0.0.1:{server.server_port}/v1",
            SPLICE_API_KEY="",
            SPLICE_EXTRACT_MODEL="extract",
            SPLICE_JUDGE_MODEL="judge",
            SPLICE_AUTO_APPROVE="1",
        ):
            async with Client(build(path)) as client:
                for i, (text, action) in enumerate(
                    [
                        ("Why SQLite?", "reject"),
                        ("broken", "propose"),
                        ("Choose SQLite", "activate"),
                    ]
                ):
                    result = await client.call_tool(
                        "update_memory",
                        {
                            "project": "example",
                            "source": "chatgpt",
                            "expected_revision": i,
                            "excerpt": text,
                        },
                    )
                    assert result.data["results"][0]["action"] == action
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


async def run(root):
    check_store(root / "store.db")
    path = root / "hook.db"
    event = {
        "hook_event_name": "Stop",
        "cwd": str(root),
        "last_assistant_message": "private material",
    }
    capture(event, "project", "codex", root, path)
    assert not path.exists()
    event["last_assistant_message"] += "\nSPLICE_PROGRESS: build ready"
    capture(event, "project", "codex", root, path)
    capture(event, "project", "codex", root, path)
    with sqlite3.connect(path) as con:
        assert con.execute("SELECT value FROM events").fetchall() == [("build ready",)]
    await fake_models(root / "models.db")
    assert evaluate.run()["extraction"]["false_switches"] == 8
    print("Memory, review, pins, hook, scripted evaluation and mock models OK")
