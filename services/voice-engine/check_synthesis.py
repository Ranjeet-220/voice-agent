"""Offline Deepgram HTTP fixture and real LiveKit playout for two replies."""

import asyncio
import base64
import sys
import unittest
from collections.abc import Callable
from contextlib import AsyncExitStack, aclosing
from unittest.mock import Mock, patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from demo_replies import DemoReplies
from dialogue import answer_turn, run_dialogue
from livekit import rtc
from livekit.plugins import deepgram
from replies import Conversation, ReplyError
from synthesis import RATE, Speaker, SpeechError

clips: list[bytes]
MEDIA = {"Content-Type": "audio/l16;rate=16000"}


class SpeechTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.stack = await self.enterAsyncContext(AsyncExitStack())
        self.requests: list[str] = []
        self.first_audio = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.addCleanup(self.release.set)
        self.error: web.Response | None = None
        app = web.Application()
        app.router.add_post("/v1/speak", self.respond)
        app.router.add_post("/v2/speak", self.respond)
        server = await self.stack.enter_async_context(TestServer(app))
        self.speak_url = str(server.make_url("/v1/speak"))
        self.session = await self.stack.enter_async_context(aiohttp.ClientSession())
        self.source = await self.stack.enter_async_context(
            aclosing(rtc.AudioSource(RATE, 1))
        )
        self.speaker = Speaker(
            self.session, self.source, api_key="offline", endpoint=self.speak_url
        )

    async def respond(self, request: web.Request) -> web.StreamResponse:
        if request.headers.get("Authorization") != "Token offline" or dict(
            request.query
        ) != {
            "model": ("flux-anjali-hi" if not self.requests else "flux-priya-en")
            if request.path == "/v2/speak"
            else "aura-2-thalia-en",
            "sample_rate": "16000",
            "encoding": "linear16",
            "container": "none",
            "mip_opt_out": "true",
        }:
            raise web.HTTPBadRequest()
        self.requests.append((await request.json())["text"])
        if self.error is not None:
            return self.error
        pcm = clips[len(self.requests) - 1]
        response = web.StreamResponse(headers=MEDIA)
        await response.prepare(request)
        try:
            await response.write(pcm[:3199])
            await response.write(pcm[3199:6401])
            # Withhold the tail until the client has submitted actual audio.
            await asyncio.wait_for(self.first_audio.wait(), 5)
            await self.release.wait()
            await response.write(pcm[6401:])
        except ConnectionResetError:
            return response
        return response

    async def test_bilingual_voice_switch(self) -> None:
        speaker = Speaker(
            self.session,
            self.source,
            api_key="offline",
            endpoint=self.speak_url.replace("/v1/", "/v2/"),
            bilingual=True,
        )
        self.first_audio.set()
        await speaker.speak("रविवार को हम बंद रहते हैं।")
        await speaker.speak("We're open on Monday.")
        self.assertEqual(len(self.requests), 2)

    async def test_two_spoken_replies(self) -> None:
        demo = DemoReplies()
        chat = Conversation(await demo.open(self.stack), instructions="Opening hours")
        track = rtc.LocalAudioTrack.create_audio_track("reply", self.source)
        stream = await self.stack.enter_async_context(
            aclosing(rtc.AudioStream(track, sample_rate=RATE, num_channels=1))
        )
        capture = self.source.capture_frame
        received = bytearray()

        async def observe(frame: rtc.AudioFrame) -> None:
            await capture(frame)
            received.extend(frame.data.cast("B"))
            self.first_audio.set()

        self.enterContext(patch.object(self.source, "capture_frame", observe))
        for question, clip in zip(
            ("When do you open Saturday?", "And Sunday?"), clips, strict=True
        ):
            self.first_audio.clear()
            received.clear()
            text: list[str] = []
            await answer_turn(question, chat, text.append, self.speaker)
            self.assertTrue("".join(text) == self.requests[-1])
            self.assertTrue(received == clip + bytes(-len(clip) % 320))
            self.assertTrue(any(received))
            # LiveKit may inject silence between turns. Compare every audible sample.
            expected = [s for s in memoryview(clip).cast("h") if s]
            played: list[int] = []
            async with asyncio.timeout(8):
                async for event in stream:
                    played.extend(s for s in event.frame.data if s)
                    if len(played) >= len(expected):
                        break
            self.assertTrue(played == expected)
        self.assertTrue(self.requests == ["We open at nine.", "We open at eleven."])

    async def test_invalid_audio_and_provider_errors(self) -> None:
        for response in (
            web.Response(status=403, text="private provider detail"),
            web.Response(body=b"RIFF", content_type="audio/wav"),
            web.Response(body=b"", headers=MEDIA),
            web.Response(body=b"abc", headers=MEDIA),
            web.Response(body=b"ab", headers={"Content-Type": "audio/l16;rate=8000"}),
        ):
            self.error = response
            with self.assertRaisesRegex(SpeechError, "^Speech stream failed$"):
                await self.speaker.speak("Test")
            self.assertEqual(self.source.queued_duration, 0)
        with patch("synthesis.ENDPOINT", self.speak_url):
            patched_speaker = Speaker(self.session, self.source, api_key="offline")
            with self.assertRaisesRegex(SpeechError, "^Speech stream failed$"):
                await patched_speaker.speak("Test")

    async def test_cancel_during_playback(self) -> None:
        self.release.clear()
        capture = self.source.capture_frame

        async def observe(frame: rtc.AudioFrame) -> None:
            await capture(frame)
            self.first_audio.set()

        self.enterContext(patch.object(self.source, "capture_frame", observe))
        async with asyncio.TaskGroup() as tasks:
            task = tasks.create_task(self.speaker.speak("Test"))
            await asyncio.wait_for(self.first_audio.wait(), 5)
            task.cancel()
        self.assertTrue(task.cancelled())
        self.assertEqual(self.source.queued_duration, 0)

    async def test_incomplete_reply_stays_silent(self) -> None:
        demo = DemoReplies()
        demo.finish = None
        chat = Conversation(await demo.open(self.stack), instructions="Opening hours")
        with self.assertRaises(ReplyError):
            await answer_turn("And Sunday?", chat, lambda _: None, self.speaker)
        with self.assertRaises(ValueError):
            await self.speaker.speak(" ")
        self.assertFalse(self.requests)

    async def test_interrupt_before_corrected_transcript(self) -> None:
        demo = DemoReplies()
        chat = Conversation(await demo.open(self.stack), instructions="Opening hours")
        self.release.clear()
        cleared = asyncio.Event()
        capture = self.source.capture_frame
        clear = self.source.clear_queue
        played = bytearray()

        async def observe(frame: rtc.AudioFrame) -> None:
            await capture(frame)
            played.extend(frame.data.cast("B"))
            self.first_audio.set()

        def stop() -> None:
            clear()
            cleared.set()

        async def microphone(
            *_: object,
            on_speech: Callable[[bool], None],
            on_turn: Callable[[str], None],
        ) -> None:
            on_speech(True)
            on_turn("When do you open Saturday?")
            on_speech(False)
            await self.first_audio.wait()
            on_speech(True)
            # Playback must stop before the correction has a final transcript.
            await cleared.wait()
            self.assertEqual(self.source.queued_duration, 0)
            played.clear()
            self.release.set()
            on_turn("And Sunday?")
            on_speech(False)
            await asyncio.Event().wait()

        self.enterContext(patch.object(self.source, "capture_frame", observe))
        self.enterContext(patch.object(self.source, "clear_queue", stop))
        self.enterContext(patch("dialogue.transcribe_microphone", microphone))
        async with asyncio.timeout(12):
            await run_dialogue(
                Mock(spec=rtc.LocalAudioTrack),
                Mock(spec=deepgram.STT),
                chat,
                lambda _: None,
                lambda _: None,
                speaker=self.speaker,
                silence_seconds=0.2,
            )
        self.assertTrue(self.requests == ["We open at nine.", "We open at eleven."])
        self.assertTrue(played == clips[1] + bytes(-len(clips[1]) % 320))


if __name__ == "__main__":
    clips = [base64.b64decode(line) for line in sys.stdin.buffer if line.strip()]
    if len(clips) != 2 or clips[0] == clips[1] or min(map(len, clips)) <= 6401:
        raise ValueError("Two distinct synthetic clips required")
    unittest.main()
