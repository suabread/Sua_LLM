"""Shared streaming lifetime for chat replies and comparison previews."""

import asyncio

from anyio import CancelScope
from fastapi import HTTPException
from fastapi.responses import StreamingResponse


async def until_disconnect(work, receive):
    """Only after reading the request body. Watch the socket while the model is busy."""
    async def disconnected():
        while (await receive())["type"] != "http.disconnect":
            pass

    running = asyncio.create_task(work)
    closed = asyncio.create_task(disconnected())
    try:
        await asyncio.wait((running, closed), return_when=asyncio.FIRST_COMPLETED)
        if running.done():
            await running
    finally:
        # A failed socket write may also cancel the middleware's request scope.
        with CancelScope(shield=True):
            running.cancel()
            closed.cancel()
            await asyncio.gather(running, closed, return_exceptions=True)


class GenerationResponse(StreamingResponse):
    """Watch for disconnects even during startup or a long wait for the first token."""

    def __init__(self, stream, busy, busy_detail):
        super().__init__(stream, media_type="application/x-ndjson")
        self.busy = busy
        self.busy_detail = busy_detail

    async def __call__(self, scope, receive, send):
        if self.busy.locked():
            raise HTTPException(409, self.busy_detail)
        # Keep the lock until the model stream closes and any partial turn has
        # been saved. Only the listener should read from the ASGI receive channel.
        async with self.busy:
            try:
                await until_disconnect(self.stream_response(send), receive)
            except OSError:
                # ASGI 2.4 can report a closed connection directly from send().
                return
            finally:
                with CancelScope(shield=True):
                    await self.body_iterator.aclose()
