import asyncio
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError
from server import verify_owner, build


async def main(root):
    def client():
        return Client(StdioTransport(command=sys.executable,
            args=[str(Path(__file__).with_name("server.py").resolve())],
            env={"SPLICE_DB": str(root/"test.db")}))
    async with client() as a, client() as b:
        assert len(await a.list_tools()) == 3
        for chat in ("chatgpt", "claude"):
            for agent in ("codex", "claude-code"):
                key = chat+"-"+agent
                args = dict(project=key, source=chat, expected_revision=0, summary="plan "+key)
                await a.call_tool("save_context",args)
                data = (await b.call_tool("read_context",dict(project=key))).data
                assert data["snapshots"][0]["summary"] == args["summary"]
                await b.call_tool("save_context",dict(args,source=agent,expected_revision=1,summary="done"))
                rows = (await a.call_tool("read_context",dict(project=key,limit=2))).data["snapshots"]
                assert [r["source"] for r in rows] == [agent,chat]
                print(chat, "<->",agent,"OK")
        args.update(expected_revision=2)
        results = await asyncio.gather(*(c.call_tool("save_context",args,raise_on_error=False)
                                         for c in [a,b]))
        assert sum(r.is_error for r in results)==1
        assert "Revision conflict" in next(r for r in results if r.is_error).content[0].text
        assert (await a.call_tool("save_context",dict(args,project="../x"),raise_on_error=False)).is_error
    async with client() as c:
        assert len((await c.call_tool("list_projects",{})).data)==4
        assert (await c.call_tool("read_context",dict(project=key))).data["snapshots"][0]["revision"]==3
    owner = "me@example.com"
    verify_owner(owner,dict(email=owner,email_verified="true"))
    for claims in [{},dict(email=owner,email_verified="false"),dict(email="other@example.com",email_verified=True)]:
        try:
            verify_owner(owner,claims)
        except ToolError:
            continue
        raise AssertionError("Unauthorized")
    import httpx2 as httpx
    with patch.dict(os.environ, BASE_URL="https://splice.example.org", OWNER_EMAIL=owner,
                    GOOGLE_CLIENT_ID="fake",GOOGLE_CLIENT_SECRET="x"*40):
        app = build(root/"remote.db",True).http_app(path="/mcp",stateless_http=True)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="https://splice.example.org") as web:
                response = await web.post("/mcp",json={})
                assert response.status_code==401, response
                assert (await web.get("/.well-known/oauth-authorization-server")).status_code==200
    print("Concurrent updates, validation, restart, owner checks and HTTP auth OK")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(main(Path(folder)))
