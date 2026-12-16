"""End-to-end test: starts server.py over stdio as an MCP client would, and plays a short scene.

Run with: python test_mcp_client.py  (needs the mcp package, version 1.x)
"""
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = Path(__file__).resolve().parent / "server.py"


async def main() -> None:
    campaigns = Path(tempfile.mkdtemp())
    params = StdioServerParameters(command=sys.executable,
                                   args=[str(SERVER), "--profile", "author", "--campaigns-dir", str(campaigns)])
    try:
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = [t.name for t in (await session.list_tools()).tools]
                print(f"✓ {len(tools)} tools: {tools}")
                assert len(tools) == 23

                async def call(name, **args):
                    res = await session.call_tool(name, arguments=args)
                    data = json.loads(res.content[0].text)
                    print(f"  {name}({', '.join(f'{k}={v!r}' for k, v in args.items())}) -> "
                          f"{data.get('summary', data.get('error', data))}")
                    return data

                assert not (await call("get_state"))["ok"]
                r = await call("new_campaign", id="e2e", setting="Elerin", party=["kasaa"], seed=5,
                               description="End-to-end test campaign.",
                               scenario="Kasaa meets two bandits on the road.",
                               year=1200, month=1, day=1)
                assert r["ok"] and (campaigns / "e2e" / "campaign.json").is_file()
                assert (await call("instantiate_template", template="bandit", count=2))["ok"]
                assert (await call("encounter", action="start", combatants=["kasaa", "bandit#1", "bandit#2"]))["ok"]
                r = await call("attack", attacker="kasaa", defender="bandit#1")
                assert r["ok"] and r["rolls"]
                assert r.get("notes") or json.loads((await session.call_tool("get_state", arguments={"who": "encounter"})).content[0].text)["encounter"]["turn"] == "kasaa"
                r = await call("cast_spell", caster="kasaa", spell="Fireballl")
                assert not r["ok"] and "Fireball" in r["did_you_mean"]
                assert (await call("encounter", action="next"))["ok"]
                assert (await call("encounter", action="end"))["ok"]
                assert (await call("rest", who="party", hours=8))["ok"]
                assert (await call("lookup", kind="spell", query="fireball"))["cast_dc"] == 13
                assert (await call("story", action="note", text="The bandits fled into the woods"))["ok"]
                assert (await call("story", action="thread", target="bandit-camp",
                                   text="Where is the bandits' camp?"))["ok"]
                assert (await call("undo"))["ok"]
                assert (await call("validate"))["ok"]
        print("\nALL RULES ENGINE MCP TESTS PASSED ✓")
    finally:
        shutil.rmtree(campaigns, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
