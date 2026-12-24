"""Real SDK transports with isolated ASGI servers; no production app import."""
import asyncio
from contextlib import asynccontextmanager
import httpx


@asynccontextmanager
async def server_lifespan(app):
    # pytest async fixture setup/teardown use distinct tasks. Keep SDK AnyIO
    # scopes inside a single owner task, as an ASGI server does in production.
    ready, stopped = asyncio.Event(), asyncio.Event()
    async def owner():
        async with app.router.lifespan_context(app):
            ready.set()
            await stopped.wait()
    task = asyncio.create_task(owner())
    waiter = asyncio.create_task(ready.wait())
    await asyncio.wait((task, waiter), return_when=asyncio.FIRST_COMPLETED)
    if task.done():
        waiter.cancel()
        await task
    try: yield
    finally:
        stopped.set()
        await task


@asynccontextmanager
async def protocol_server(tools, handler):
    from mcp.server.lowlevel import Server
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp import types
    server = Server('isolated-test')
    @server.list_tools()
    async def listing():
        return [types.Tool.model_validate(tool) for tool in tools]
    @server.call_tool(validate_input=False)
    async def call(name, arguments):
        return await handler(name, arguments)
    manager = StreamableHTTPSessionManager(server, json_response=True, stateless=True,
        security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=True,
            allowed_hosts=['127.0.0.1:*'], allowed_origins=[]), max_request_body_size=65536)
    async with manager.run():
        yield httpx.ASGITransport(app=manager.handle_request)


class TicketRedis:
    """Redis boundary double; use real atomic store logic through eval."""
    def __init__(self):
        self.values = {}
        self.lock = asyncio.Lock()
    async def set(self, key, value, *, ex=None, nx=False):
        async with self.lock:
            if nx and key in self.values: return False
            self.values[key] = value
            return True
    async def eval(self, script, count, key):
        import json
        async with self.lock:
            raw = self.values.get(key)
            if raw is None: return None
            value = json.loads(raw)
            if value['state'] != 'issued': return 'REPLAY'
            value['state'] = 'claimed'
            self.values[key] = json.dumps(value)
            return raw
    async def delete(self, key):
        self.values.pop(key, None)
    async def aclose(self): pass
