"""Regression checks for response interruption and provider cleanup."""

import asyncio
import unittest
from collections.abc import Callable
from unittest.mock import AsyncMock, Mock, patch

from dialogue import run_dialogue
from livekit import rtc
from livekit.plugins import deepgram
from synthesis import Speaker


class DialogueInterruptionTests(unittest.IsolatedAsyncioTestCase):
    async def test_onset_and_final_transcript_interrupt_only_once(self) -> None:
        started = asyncio.Event()
        cleaning = asyncio.Event()
        continue_cleanup = asyncio.Event()
        cleaned = asyncio.Event()
        completed = asyncio.Event()
        interrupts = Mock()
        replies: list[str] = []

        class Conversation:
            async def reply(self, question: str, emit: Callable[[str], None]) -> None:
                if question == "Saturday?":
                    started.set()
                    try:
                        await asyncio.Event().wait()
                    finally:
                        cleaning.set()
                        await continue_cleanup.wait()
                        cleaned.set()
                else:
                    emit("Closed on Sunday.")

        async def microphone(
            *_: object,
            on_speech: Callable[[bool], None],
            on_turn: Callable[[str], None],
        ) -> None:
            on_turn("Saturday?")
            await started.wait()
            on_speech(True)
            await cleaning.wait()
            on_speech(True)
            on_turn("Sunday?")
            on_speech(False)
            continue_cleanup.set()
            await completed.wait()

        with patch("dialogue.transcribe_microphone", microphone):
            async with asyncio.timeout(2):
                await run_dialogue(
                    Mock(spec=rtc.LocalAudioTrack),
                    Mock(spec=deepgram.STT),
                    Conversation(),
                    lambda _: None,
                    replies.append,
                    on_interrupt=interrupts,
                    on_turn_complete=completed.set,
                )

        interrupts.assert_called_once_with()
        self.assertTrue(cleaned.is_set())
        self.assertEqual(replies, ["Closed on Sunday."])

    async def test_intro_alone_is_not_an_answered_call(self) -> None:
        spoken = asyncio.Event()
        complete = Mock()

        async def voice(_: str) -> None:
            spoken.set()

        async def microphone(*_: object, **__: object) -> None:
            await spoken.wait()

        speaker = Mock(spec=Speaker)
        speaker.speak = AsyncMock(side_effect=voice)
        with patch("dialogue.transcribe_microphone", microphone):
            async with asyncio.timeout(2):
                await run_dialogue(
                    Mock(spec=rtc.LocalAudioTrack),
                    Mock(spec=deepgram.STT),
                    Mock(),
                    lambda _: None,
                    lambda _: None,
                    speaker=speaker,
                    intro="Welcome to A.",
                    on_turn_complete=complete,
                )
        speaker.speak.assert_awaited_once_with("Welcome to A.")
        complete.assert_not_called()
