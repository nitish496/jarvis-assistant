"""read_webpage reads public pages only: never this Mac, the home network or a cloud metadata address."""
import asyncio

import pytest
from aiohttp import web

from jarvis.tools import web as W
from jarvis.tools.registry import ToolError


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8080/", "http://localhost/admin", "http://192.168.1.1/", "http://10.0.0.5/x",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://[fe80::1]/", "http://printer.local/",
    "http://2130706433/", "http://127.1/", "http://0x7f.1/", "file:///etc/passwd", "http://[::ffff:192.168.0.1]/",
])
def test_home_network_and_local_addresses_are_refused(url):
    with pytest.raises(ToolError):
        W._check_public_url(url)


def test_public_addresses_pass():
    for url in ("https://example.com/a", "http://93.184.216.34/", "https://en.wikipedia.org/wiki/Mac"):
        assert W._check_public_url(url) == url


def test_a_name_that_points_at_the_home_network_is_refused(monkeypatch):
    class Fake:
        async def resolve(self, host, port=0, family=0):
            return [{"host": "192.168.1.20", "hostname": host, "port": port, "family": 2, "proto": 0, "flags": 0},
                    {"host": "93.184.216.34", "hostname": host, "port": port, "family": 2, "proto": 0, "flags": 0}]

        async def close(self):
            pass
    import aiohttp.resolver
    monkeypatch.setattr(aiohttp.resolver, "DefaultResolver", Fake)
    r = W._PublicResolver()
    got = asyncio.run(r.resolve("mixed.example", 80))
    assert [x["host"] for x in got] == ["93.184.216.34"]                  # only the public one is used

    class AllPrivate(Fake):
        async def resolve(self, host, port=0, family=0):
            return [{"host": "10.1.2.3", "hostname": host, "port": port, "family": 2, "proto": 0, "flags": 0}]
    monkeypatch.setattr(aiohttp.resolver, "DefaultResolver", AllPrivate)
    with pytest.raises(ToolError):
        asyncio.run(W._PublicResolver().resolve("rebind.example", 80))


def test_reading_a_page_on_this_mac_is_refused():
    async def go():
        app = web.Application()
        async def page(request):
            return web.Response(text="secret " * 50)
        app.router.add_get("/", page)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            with pytest.raises(ToolError):
                await W.read_webpage(f"http://127.0.0.1:{port}/")
        finally:
            await runner.cleanup()
    asyncio.run(go())


def test_a_redirect_to_the_home_network_is_refused(monkeypatch):
    """A public page answering 'go to http://192.168.1.1/' must not be followed."""
    checked = []
    real = W._check_public_url

    def check(url):
        checked.append(url)
        if url.startswith("http://127.0.0.1"):
            return url                                   # stands in for the public first page
        return real(url)
    monkeypatch.setattr(W, "_check_public_url", check)

    class Plain:                                         # the first hop is on this test machine
        def __init__(self):
            from aiohttp.resolver import ThreadedResolver
            self._inner = ThreadedResolver()

        async def resolve(self, host, port=0, family=0):
            return await self._inner.resolve(host, port, family)

        async def close(self):
            await self._inner.close()
    monkeypatch.setattr(W, "_PublicResolver", Plain)

    async def go():
        app = web.Application()

        async def bounce(request):
            raise web.HTTPFound("http://192.168.1.1/admin")
        app.router.add_get("/", bounce)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            with pytest.raises(ToolError):
                await W.read_webpage(f"http://127.0.0.1:{port}/")
        finally:
            await runner.cleanup()
    asyncio.run(go())
    assert checked[-1] == "http://192.168.1.1/admin"


def test_the_address_checker_is_closed_after_each_page(monkeypatch):
    """The session does not close a resolver it was handed; one left open per page read would pile up."""
    closed = []

    class Counting:
        def __init__(self):
            from aiohttp.resolver import ThreadedResolver
            self._inner = ThreadedResolver()

        async def resolve(self, host, port=0, family=0):
            return await self._inner.resolve(host, port, family)

        async def close(self):
            closed.append(1)
            await self._inner.close()
    monkeypatch.setattr(W, "_PublicResolver", Counting)
    monkeypatch.setattr(W, "_check_public_url", lambda u: u)

    async def go():
        app = web.Application()

        async def page(request):
            return web.Response(text="<p>hello</p>", content_type="text/html")
        app.router.add_get("/", page)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            assert "hello" in await W._get(f"http://127.0.0.1:{port}/", public_only=True)
        finally:
            await runner.cleanup()
    asyncio.run(go())
    assert closed == [1]
