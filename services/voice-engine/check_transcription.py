"""Exercise real Silero and the Deepgram SDK against a loopback test server."""

import asyncio
import base64
import json
import sys
import unittest
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing

from aiohttp import ClientSession, WSMsgType, web
from livekit import rtc
from transcription import Transcript, recognizer, transcribe, transcribe_microphone

SILENCE = bytes(32000)
speech: bytes


async def frames(pcm: bytes) -> AsyncIterator[rtc.AudioFrame]:
    for i in range(0, len(pcm), 640):
        chunk = pcm[i : i + 640]
        yield rtc.AudioFrame(chunk, 16000, 1, len(chunk) // 2)
        await asyncio.sleep(0)


class StreamingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.connections = 0
        self.received = asyncio.Event()
        self.closed = asyncio.Event()
        self.results: list[Transcript] = []
        app = web.Application()
        app.router.add_get("/v1/listen", self.listen)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        session = await self.enterAsyncContext(ClientSession())
        self.provider = recognizer(
            session, api_key="offline", endpoint=f"http://127.0.0.1:{port}/v1/listen"
        )
        self.addAsyncCleanup(self.provider.aclose)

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
                    await send("when", False)
                    await send("when do", False)
                    sent = True
                elif message.type == WSMsgType.TEXT:
                    kind = json.loads(message.data)["type"]
                    if kind == "Finalize" and sent:
                        await send("when do you open", True)
                    if kind == "CloseStream":
                        break
        finally:
            await socket.close()
            self.closed.set()
        return socket

    async def test_silence_opens_no_stream(self) -> None:
        await transcribe(frames(SILENCE), self.provider, self.results.append)
        self.assertEqual(self.connections, 0)
        self.assertEqual(len(self.results), 0)

    async def test_two_turns_in_order(self) -> None:
        pcm = SILENCE + (speech + SILENCE) * 2
        async with asyncio.timeout(30):
            await transcribe(frames(pcm), self.provider, self.results.append)
        self.assertEqual(self.connections, 2)
        self.assertEqual(
            self.results,
            [
                Transcript(turn, text, final)
                for turn in (1, 2)
                for text, final in [
                    ("when", False),
                    ("when do", False),
                    ("when do you open", True),
                ]
            ],
        )

    async def test_livekit_audio_track(self) -> None:
        finished = asyncio.Event()

        def emit(item: Transcript) -> None:
            self.results.append(item)
            if item.final:
                finished.set()

        async with (
            asyncio.timeout(20),
            aclosing(rtc.AudioSource(16000, 1)) as source,
            asyncio.TaskGroup() as tasks,
        ):
            track = rtc.LocalAudioTrack.create_audio_track("synthetic", source)
            task = tasks.create_task(transcribe_microphone(track, self.provider, emit))
            async for frame in frames(SILENCE + speech + SILENCE):
                await source.capture_frame(frame)
            await finished.wait()
            task.cancel()
        self.assertEqual([item.final for item in self.results], [False, False, True])

    async def test_hangup_during_speech(self) -> None:
        async def microphone() -> AsyncGenerator[rtc.AudioFrame, None]:
            async for frame in frames(SILENCE + speech):
                yield frame
            await asyncio.Event().wait()

        async with aclosing(microphone()) as source, asyncio.TaskGroup() as tasks:
            task = tasks.create_task(
                transcribe(source, self.provider, self.results.append)
            )
            await asyncio.wait_for(self.received.wait(), 15)
            task.cancel()
        await asyncio.wait_for(self.closed.wait(), 5)
        self.assertFalse(any(item.final for item in self.results))


if __name__ == "__main__":
    speech = base64.b64decode(sys.stdin.buffer.read())
    if not speech:
        raise ValueError("Synthetic speech is required")
    unittest.main()
