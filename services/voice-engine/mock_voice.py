"""Loopback mock STT, LLM, and TTS providers for offline and browser-demo runs."""

import asyncio
import json
import math
import struct
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass

import aiohttp
import httpx2
from aiohttp import WSMsgType, web
from google import genai
from google.genai import types
from google.genai.client import AsyncClient
from livekit import rtc
from livekit.plugins import deepgram
from replies import MODEL, Conversation
from synthesis import RATE, Speaker
from transcription import recognizer

DUMMY_KEY = "offline"


@dataclass(frozen=True, slots=True)
class MockSpeechTurn:
    partials: tuple[str, ...]
    final: str
    partial_delay: float = 0.08


DEFAULT_STT_TURNS: tuple[MockSpeechTurn, ...] = (
    MockSpeechTurn(("When", "When do"), "When do you open Saturday?"),
    MockSpeechTurn(("Actually", "Actually what"), "Actually, what about Sunday?"),
)


class MockSTT:
    """Loopback Deepgram WebSocket fixture supporting multi-turn scripted speech."""

    def __init__(self, turns: Sequence[MockSpeechTurn] = DEFAULT_STT_TURNS) -> None:
        if not turns:
            raise ValueError("Expected at least one scripted turn")
        self._turns = tuple(turns)
        self.connections = 0
        self.closed = asyncio.Event()
        self.fail_connection = False

    async def open(self, stack: AsyncExitStack) -> deepgram.STT:
        app = web.Application()
        app.router.add_get("/v1/listen", self._listen)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        stack.push_async_callback(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        session = await stack.enter_async_context(aiohttp.ClientSession())
        provider = recognizer(
            session, api_key=DUMMY_KEY, endpoint=f"http://127.0.0.1:{port}/v1/listen"
        )
        stack.push_async_callback(provider.aclose)
        return provider

    async def _listen(self, request: web.Request) -> web.WebSocketResponse:
        if self.fail_connection:
            raise web.HTTPForbidden(text="private stt error")
        expected = {
            "model": "nova-3",
            "interim_results": "true",
            "encoding": "linear16",
            "sample_rate": "16000",
        }
        if any(request.query.get(key) != value for key, value in expected.items()):
            raise web.HTTPBadRequest()
        index = self.connections
        self.connections += 1
        turn = self._turns[min(index, len(self._turns) - 1)]
        socket = web.WebSocketResponse()
        await socket.prepare(request)

        async def send(text: str, *, final: bool) -> None:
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
                    sent = True
                    for partial in turn.partials:
                        await send(partial, final=False)
                        await asyncio.sleep(turn.partial_delay)
                elif message.type == WSMsgType.TEXT:
                    kind = json.loads(message.data).get("type")
                    if kind == "Finalize" and sent:
                        await send(turn.final, final=True)
                    elif kind == "CloseStream":
                        break
        except ConnectionResetError:
            return socket
        finally:
            await socket.close()
            self.closed.set()
        return socket


class _MockReplyStream(httpx2.AsyncByteStream):
    def __init__(
        self, first: str, second: str, gate: asyncio.Event, chunk_delay: float
    ) -> None:
        self._first = first
        self._second = second
        self._gate = gate
        self._chunk_delay = chunk_delay

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for index, text in enumerate(("private", self._first, self._second)):
            if index == 2:
                await self._gate.wait()
                if self._chunk_delay > 0:
                    await asyncio.sleep(self._chunk_delay)
            part = {"text": text, "thought": index == 0}
            candidate: dict[str, object] = {
                "content": {"role": "model", "parts": [part]}
            }
            if index == 2:
                candidate["finishReason"] = "STOP"
            payload = json.dumps({"candidates": [candidate]})
            yield f"data: {payload}\n\n".encode()


def _answer_from_instructions(instructions: str, question: str) -> tuple[str, str]:
    inst = instructions.casefold()
    prompt = question.casefold()
    if "saturday" in prompt:
        if "saturday" in inst and "closed" in inst and "saturday closed" in inst:
            return ("We're ", "closed on Saturday.")
        if "saturday" in inst or "9" in inst:
            return ("On Saturday, ", "we open from 9 am to 5 pm.")
        return ("I don't have ", "confirmed Saturday hours.")
    if "sunday" in prompt:
        if "closed on sunday" in inst or "sunday closed" in inst:
            return ("We're ", "closed on Sunday.")
        if "11 am to 4 pm" in inst or "eleven" in inst or "sunday" in inst:
            return ("On Sunday, ", "we open from 11 am to 4 pm.")
        return ("I don't have ", "confirmed Sunday hours.")
    return ("Which day ", "would you like to check?")


class MockLLM:
    """In-memory Gemini transport honoring pinned instructions without network calls."""

    def __init__(self, *, chunk_delay: float = 0.04) -> None:
        self.gate = asyncio.Event()
        self.gate.set()
        self.fail_request = False
        self.chunk_delay = chunk_delay
        self.seen_instructions: list[str] = []
        self.histories: list[list[str]] = []

    async def open(self, stack: AsyncExitStack) -> AsyncClient:
        transport = httpx2.MockTransport(self._respond)
        http = await stack.enter_async_context(httpx2.AsyncClient(transport=transport))
        sdk = genai.Client(
            api_key=DUMMY_KEY,
            enterprise=False,
            http_options=types.HttpOptions(
                base_url="https://gemini.invalid",
                httpx_async_client=http,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        stack.callback(sdk.close)
        return await stack.enter_async_context(sdk.aio)

    async def _respond(self, request: httpx2.Request) -> httpx2.Response:
        if not request.url.path.endswith(f"/{MODEL}:streamGenerateContent"):
            return httpx2.Response(404)
        if self.fail_request:
            return httpx2.Response(
                403, json={"error": {"message": "private llm failure"}}
            )
        body = json.loads(request.content)
        sys_parts = body.get("systemInstruction", {}).get("parts", [])
        instructions = "".join(part.get("text", "") for part in sys_parts)
        self.seen_instructions.append(instructions)
        history = [
            "".join(part.get("text", "") for part in item.get("parts", []))
            for item in body.get("contents", [])
        ]
        self.histories.append(history)
        first, second = _answer_from_instructions(
            instructions, history[-1] if history else ""
        )
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_MockReplyStream(first, second, self.gate, self.chunk_delay),
        )


def _pcm_tone(hz: int, duration_seconds: float) -> bytes:
    samples_count = round(RATE * duration_seconds)
    samples = (
        round(6000 * math.sin(math.tau * hz * index / RATE))
        for index in range(samples_count)
    )
    return struct.pack(f"<{samples_count}h", *samples)


class MockTTS:
    """Loopback Deepgram Speak server injecting explicit localhost endpoint."""

    def __init__(
        self,
        *,
        frequencies: tuple[int, ...] = (600, 1000),
        durations: tuple[float, ...] = (2.5, 1.2),
        chunk_delay: float = 0.02,
    ) -> None:
        self._frequencies = frequencies
        self._durations = durations
        self._chunk_delay = chunk_delay
        self.requests: list[str] = []
        self.first_chunk_sent = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.fail_request = False

    async def open(self, stack: AsyncExitStack, source: rtc.AudioSource) -> Speaker:
        app = web.Application()
        app.router.add_post("/v1/speak", self._speak)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        stack.push_async_callback(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        session = await stack.enter_async_context(aiohttp.ClientSession())
        return Speaker(
            session,
            source,
            api_key=DUMMY_KEY,
            endpoint=f"http://127.0.0.1:{port}/v1/speak",
        )

    async def _speak(self, request: web.Request) -> web.StreamResponse:
        if request.headers.get("Authorization") != f"Token {DUMMY_KEY}" or dict(
            request.query
        ) != {
            "model": "aura-2-thalia-en",
            "sample_rate": str(RATE),
            "encoding": "linear16",
            "container": "none",
            "mip_opt_out": "true",
        }:
            raise web.HTTPBadRequest()
        if self.fail_request:
            return web.Response(status=403, text="private tts detail")
        payload = await request.json()
        self.requests.append(payload["text"])
        index = len(self.requests) - 1
        hz = self._frequencies[min(index, len(self._frequencies) - 1)]
        duration = self._durations[min(index, len(self._durations) - 1)]
        pcm = _pcm_tone(hz, duration)
        response = web.StreamResponse(
            headers={"Content-Type": f"audio/l16;rate={RATE}"}
        )
        await response.prepare(request)
        try:
            step = 3200  # 100 ms of 16 kHz mono PCM
            await response.write(pcm[:step])
            self.first_chunk_sent.set()
            await self.release.wait()
            for offset in range(step, len(pcm), step):
                if self._chunk_delay > 0:
                    await asyncio.sleep(self._chunk_delay)
                await response.write(pcm[offset : offset + step])
        except ConnectionResetError:
            return response
        return response


@dataclass(slots=True)
class MockVoiceSuite:
    stt: deepgram.STT
    conversation: Conversation
    speaker: Speaker
    mock_stt: MockSTT
    mock_llm: MockLLM
    mock_tts: MockTTS


async def open_mock_voice(
    stack: AsyncExitStack,
    source: rtc.AudioSource,
    *,
    instructions: str,
    turns: Sequence[MockSpeechTurn] = DEFAULT_STT_TURNS,
    frequencies: tuple[int, ...] = (600, 1000),
    tts_durations: tuple[float, ...] = (2.5, 1.2),
    tts_chunk_delay: float = 0.02,
) -> MockVoiceSuite:
    mock_stt = MockSTT(turns)
    mock_llm = MockLLM()
    mock_tts = MockTTS(
        frequencies=frequencies,
        durations=tts_durations,
        chunk_delay=tts_chunk_delay,
    )
    stt = await mock_stt.open(stack)
    client = await mock_llm.open(stack)
    speaker = await mock_tts.open(stack, source)
    conversation = Conversation(client, instructions=instructions)
    return MockVoiceSuite(
        stt=stt,
        conversation=conversation,
        speaker=speaker,
        mock_stt=mock_stt,
        mock_llm=mock_llm,
        mock_tts=mock_tts,
    )
