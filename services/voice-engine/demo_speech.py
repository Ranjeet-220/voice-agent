"""Loopback Deepgram fixture. No remote provider or recording."""

import asyncio
import json
from contextlib import AsyncExitStack

from aiohttp import ClientSession, WSMsgType, web
from livekit.plugins import deepgram
from transcription import recognizer


class DemoSpeech:
    def __init__(self) -> None:
        self.connections = 0
        self.received = asyncio.Event()
        self.closed = asyncio.Event()

    async def open(self, stack: AsyncExitStack) -> deepgram.STT:
        app = web.Application()
        app.router.add_get("/v1/listen", self.listen)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        stack.push_async_callback(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        session = await stack.enter_async_context(ClientSession())
        provider = recognizer(
            session, api_key="offline", endpoint=f"http://127.0.0.1:{port}/v1/listen"
        )
        stack.push_async_callback(provider.aclose)
        return provider

    async def listen(self, request: web.Request) -> web.WebSocketResponse:
        self.connections += 1
        expected = {
            "model": "nova-3",
            "interim_results": "true",
            "encoding": "linear16",
            "sample_rate": "16000",
        }
        if any(request.query.get(k) != v for k, v in expected.items()):
            raise web.HTTPBadRequest()
        socket = web.WebSocketResponse()
        await socket.prepare(request)

        async def send(text: str, final: bool) -> None:
            await socket.send_json(
                {
                    "type": "Results",
                    "metadata": {"request_id": "mock"},
                    "is_final": final,
                    "speech_final": final,
                    "channel": {
                        "alternatives": [
                            {"transcript": text, "confidence": 0.98, "words": []}
                        ]
                    },
                }
            )

        sent = False
        try:
            async for message in socket:
                if message.type == WSMsgType.BINARY and not sent and any(message.data):
                    self.received.set()
                    await send("When", False)
                    await asyncio.sleep(0.35)
                    await send("When do", False)
                    sent = True
                elif message.type == WSMsgType.TEXT:
                    kind = json.loads(message.data)["type"]
                    if kind == "Finalize" and sent:
                        await send("When do you open on Sunday?", True)
                    if kind == "CloseStream":
                        break
        except ConnectionResetError:
            # A caller can hang up while a scripted partial is pending.
            return socket
        finally:
            await socket.close()
            self.closed.set()
        return socket
