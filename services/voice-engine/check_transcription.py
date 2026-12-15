"""Exercise real Silero and the Deepgram SDK against a loopback test server."""

import asyncio
import base64
import sys
import unittest
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import AsyncExitStack, aclosing

from demo_replies import DemoReplies
from demo_speech import DemoSpeech
from dialogue import run_dialogue
from livekit import rtc
from replies import Conversation
from transcription import Transcript, transcribe

SILENCE = bytes(32000)
speech: bytes


async def frames(pcm: bytes) -> AsyncIterator[rtc.AudioFrame]:
    for i in range(0, len(pcm), 640):
        chunk = pcm[i : i + 640]
        yield rtc.AudioFrame(chunk, 16000, 1, len(chunk) // 2)
        await asyncio.sleep(0)


class StreamingTests(unittest.IsolatedAsyncioTestCase):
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
