"""Live check over real MCP: python tests/check_mcp.py  (needs the internet; not part of pytest)"""
import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

URL = "https://www.youtube.com/watch?v=aircAruvnKk"


async def main():
    import os
    server = StdioServerParameters(command=sys.executable, args=["-c", "from ytwatch.server import main; main()"],
                                   env={**os.environ, "YTWATCH_WAIT": "2"})
    async with stdio_client(server) as (r, w), ClientSession(r, w) as session:
        await session.initialize()
        print("tools:", [t.name for t in (await session.list_tools()).tools])

        async def call(name, **arguments):
            while True:
                result = await session.call_tool(name, arguments)
                text = result.content[0].text
                if "Still working" not in text:
                    images = [c for c in result.content if c.type == "image"]
                    print(f"{name}: error={result.isError} text={len(text)} images={[len(i.data) // 1024 for i in images]}KB")
                    return result
                print("  ", text[:110])
        await call("get_video_info", url=URL)
        await call("get_transcript", url=URL, start="1:00", end="1:30")
        assert len((await call("watch_video", url=URL, part=2)).content) == 3
        assert len((await call("look_at", url=URL, start="5:00", end="5:04", count=3)).content) == 4
        assert len((await call("look_at", url=URL, start="7:77")).content) == 2
        assert (await call("watch_video", url=URL, part=99)).isError
        assert (await call("get_video_info", url="https://example.com/x")).isError
        await call("get_report", url=URL)
        print("ok")

asyncio.run(main())
