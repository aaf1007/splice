"""Run a local handoff against a throwaway database. No provider or credentials."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastmcp import Client

from server import build


async def run(path):
    async with Client(build(path)) as client:

        async def propose(value, rev):
            response = await client.call_tool(
                "update_memory",
                {
                    "project": "demo",
                    "source": "chatgpt",
                    "expected_revision": rev,
                    "changes": [
                        {"category": "decision", "key": "database", "value": value}
                    ],
                },
            )
            assert response.data["results"][0]["action"] == "propose"
            print("Proposed", value)

        def approve(target):
            subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("memory.py")),
                    "demo",
                    "approve",
                    str(target),
                    "--expected",
                    str(target),
                ],
                env={**os.environ, "SPLICE_DB": str(path)},
                check=True,
                capture_output=True,
            )

        async def check(value):
            response = await client.call_tool("read_memory", {"project": "demo"})
            assert [row["value"] for row in response.data["items"]] == [value]
            print("Receiving agent reads", value)

        await propose("PostgreSQL", 0)
        approve(1)
        await check("PostgreSQL")
        await propose("SQLite", 2)
        await check("PostgreSQL")
        print("Demo owner approves the switch")
        approve(3)
        await check("SQLite")


if __name__ == "__main__":
    with (
        TemporaryDirectory() as tmp,
        patch.dict(os.environ, SPLICE_JUDGE_MODEL="", SPLICE_AUTO_APPROVE="0"),
    ):
        asyncio.run(run(Path(tmp) / "demo.db"))
