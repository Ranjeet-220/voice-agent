"""Exercise real Silero and the Deepgram SDK against a loopback test server."""

import asyncio
import base64
import os
import sys
import unittest
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import AsyncExitStack, aclosing
from typing import Any
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import aiohttp
import bridge
import check_deepgram
from aiohttp import web
from aiohttp.test_utils import TestServer
from demo_replies import DemoReplies
from demo_speech import DemoSpeech
from dialogue import run_dialogue
from livekit import rtc
from livekit.agents import APIStatusError
from mock_voice import MockSpeechTurn, MockSTT
from replies import Conversation
from transcription import Transcript, recognizer, select_language, transcribe

SILENCE = bytes(32000)
speech: bytes


async def frames(pcm: bytes) -> AsyncIterator[rtc.AudioFrame]:
    for i in range(0, len(pcm), 640):
        chunk = pcm[i : i + 640]
        yield rtc.AudioFrame(chunk, 16000, 1, len(chunk) // 2)
        await asyncio.sleep(0)


class StreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_language_preference_and_greeting_endpoint(self) -> None:
        async with aiohttp.ClientSession() as session:
            speech_provider = recognizer(session, api_key="offline", bilingual=True)
            try:
                self.assertEqual(speech_provider._opts.endpointing_ms, 400)
                select_language(speech_provider, "voice-en-IN")
                self.assertEqual(speech_provider._opts.language, "en-IN")
                self.assertFalse(speech_provider._opts.language_hint)
                select_language(speech_provider, "voice-hi")
                self.assertEqual(speech_provider._opts.language, "hi")
            finally:
                await speech_provider.aclose()
        untouched = Mock()
        select_language(untouched, "untrusted-name")
        untouched.update_options.assert_not_called()

    async def test_smoke_check_preserves_early_rejection_without_retry(self) -> None:
        attempts = 0

        async def reject(request: web.Request) -> web.Response:
            nonlocal attempts
            attempts += 1
            return web.Response(status=401, reason="private detail")

        app = web.Application()
        app.router.add_get("/v1/listen", reject)
        connect = aiohttp.ClientSession.ws_connect
        async with TestServer(app) as server:

            def local(session: aiohttp.ClientSession, url: str, **kwargs: Any) -> Any:
                return connect(session, server.make_url("/v1/listen"), **kwargs)

            with (
                patch.dict(os.environ, DEEPGRAM_API_KEY="test-only"),
                patch.object(aiohttp.ClientSession, "ws_connect", local),
                self.assertRaises(APIStatusError) as caught,
            ):
                await check_deepgram.check(speech)
        self.assertEqual(attempts, 1)
        summary = check_deepgram.failure_summary(caught.exception)
        self.assertIn("HTTP 401", summary)
        self.assertNotIn("private detail", summary)
        self.assertNotIn("test-only", summary)

    async def test_deepgram_job_streams_only_to_intercepted_socket(self) -> None:
        # Intercept the SDK at its transport boundary, before any DNS or network I/O.
        fixture = MockSTT([MockSpeechTurn(("What",), "What about Friday?")])
        app = web.Application()
        app.router.add_get("/v1/listen", fixture._listen)
        connect = aiohttp.ClientSession.ws_connect
        sessions: list[aiohttp.ClientSession] = []

        async with AsyncExitStack() as stack:
            server = await stack.enter_async_context(TestServer(app))
            source = await stack.enter_async_context(
                aclosing(rtc.AudioSource(16000, 1))
            )

            def loopback(
                session: aiohttp.ClientSession, url: str, **kwargs: Any
            ) -> Any:
                target = urlsplit(str(url))
                self.assertEqual(
                    (target.scheme, target.netloc, target.path),
                    ("wss", "api.deepgram.com", "/v1/listen"),
                )
                query = parse_qs(target.query)
                self.assertEqual(query["language"], ["en-US"])
                self.assertEqual(query["mip_opt_out"], ["true"])
                self.assertEqual(kwargs["headers"]["Authorization"], "Token test-only")
                sessions.append(session)
                return connect(
                    session,
                    server.make_url(target.path).with_query(target.query),
                    **kwargs,
                )

            with (
                patch.dict(os.environ, DEEPGRAM_API_KEY="test-only"),
                patch.object(aiohttp.ClientSession, "ws_connect", loopback),
                patch(
                    "bridge.open_mock_voice",
                    side_effect=AssertionError("mock fallback"),
                ),
            ):
                suite = await bridge._deepgram_audio(stack, source, "")
                completed: list[str] = []
                async with asyncio.timeout(30):
                    await transcribe(
                        frames(SILENCE + speech + SILENCE),
                        suite.stt,
                        self.results.append,
                        on_turn=completed.append,
                    )
                self.assertEqual(completed, ["What about Friday?"])
                self.assertEqual([item.final for item in self.results], [False, True])
                self.assertEqual(fixture.connections, 1)
        self.assertEqual(len(sessions), 1)
        self.assertTrue(sessions[0].closed)

    async def asyncSetUp(self) -> None:
        self.results: list[Transcript] = []
        self.demo = DemoSpeech()
        stack = await self.enterAsyncContext(AsyncExitStack())
        self.provider = await self.demo.open(stack)

    async def test_silence_opens_no_stream(self) -> None:
        await transcribe(frames(SILENCE), self.provider, self.results.append)
        self.assertEqual(self.demo.connections, 0)
        self.assertEqual(len(self.results), 0)

    async def test_two_turns_in_order(self) -> None:
        pcm = SILENCE + (speech + SILENCE) * 2
        completed: list[str] = []
        activity: list[bool] = []
        async with asyncio.timeout(30):
            await transcribe(
                frames(pcm),
                self.provider,
                self.results.append,
                on_turn=completed.append,
                on_speech=activity.append,
            )
        self.assertEqual(activity, [True, False, True, False])
        self.assertTrue(completed == ["When do you open on Sunday?"] * 2)
        self.assertEqual(self.demo.connections, 2)
        self.assertEqual(
            self.results,
            [
                Transcript(turn, text, final)
                for turn in (1, 2)
                for text, final in [
                    ("When", False),
                    ("When do", False),
                    ("When do you open on Sunday?", True),
                ]
            ],
        )

    async def test_livekit_audio_track_to_reply(self) -> None:
        # Queue the whole clip in one native call. Scheduling a Python callback
        # per 20 ms can underrun the real-time source on slower event loops.
        pcm = SILENCE + speech + SILENCE
        samples = len(pcm) // 2
        # LiveKit delivers 10 ms blocks at 16 kHz.
        clip_ms = ((samples + 159) // 160) * 10
        finished = asyncio.Event()
        replies: list[str] = []
        demo = DemoReplies()

        def emit(piece: str) -> None:
            replies.append(piece)
            if len(replies) == 2:
                finished.set()

        async with (
            asyncio.timeout(60),
            AsyncExitStack() as stack,
            aclosing(rtc.AudioSource(16000, 1, queue_size_ms=clip_ms)) as source,
            asyncio.TaskGroup() as tasks,
        ):
            session = Conversation(await demo.open(stack), instructions="Sunday 11 am.")
            track = rtc.LocalAudioTrack.create_audio_track("synthetic", source)
            task = tasks.create_task(
                run_dialogue(track, self.provider, session, self.results.append, emit)
            )
            await source.capture_frame(rtc.AudioFrame(pcm, 16000, 1, samples))
            await finished.wait()
            task.cancel()
        self.assertEqual([item.final for item in self.results], [False, False, True])
        self.assertEqual(len(demo.histories), 1)
        self.assertTrue("".join(replies) == "We open at eleven.")

    async def test_hangup_during_speech(self) -> None:
        async def microphone() -> AsyncGenerator[rtc.AudioFrame, None]:
            async for frame in frames(SILENCE + speech):
                yield frame
            await asyncio.Event().wait()

        async with aclosing(microphone()) as source, asyncio.TaskGroup() as tasks:
            task = tasks.create_task(
                transcribe(source, self.provider, self.results.append)
            )
            await asyncio.wait_for(self.demo.received.wait(), 15)
            task.cancel()
        await asyncio.wait_for(self.demo.closed.wait(), 5)
        self.assertFalse(any(item.final for item in self.results))


if __name__ == "__main__":
    speech = base64.b64decode(sys.stdin.buffer.read())
    if not speech:
        raise ValueError("Synthetic speech is required")
    unittest.main()
