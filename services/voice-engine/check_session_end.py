"""Offline voice lifecycle checks. No network, storage or credentials required."""

import asyncio
import unittest
from collections.abc import Callable
from unittest.mock import AsyncMock, Mock, patch

import worker
from dialogue import run_dialogue
from livekit import agents, rtc
from livekit.plugins import deepgram
from replies import Conversation, ReplyError
from session_end import SessionEnd, session_end
from synthesis import Speaker, SpeechError


class EndTests(unittest.IsolatedAsyncioTestCase):
    async def test_duration_is_monotonic_and_per_session(self) -> None:
        events: list[SessionEnd] = []
        with patch("session_end.time.monotonic_ns", side_effect=[1, 2_301_999_999]):
            async with session_end(events.append):
                pass
        self.assertEqual(events, [SessionEnd("hangup", 2301)])

    async def test_disconnect_during_reply(self) -> None:
        started = asyncio.Event()
        released = asyncio.Event()
        events: list[SessionEnd] = []

        async def listen(
            *_: object, on_turn: Callable[[str], None], **kwargs: object
        ) -> None:
            on_turn("Saturday?")
            await started.wait()

        async def reply(*_: object) -> None:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                released.set()

        def receive(event: SessionEnd) -> None:
            self.assertTrue(released.is_set())
            events.append(event)

        chat = Mock(spec=Conversation)
        chat.reply = reply
        with patch("dialogue.transcribe_microphone", listen):
            await run_dialogue(
                Mock(spec=rtc.LocalAudioTrack),
                Mock(spec=deepgram.STT),
                chat,
                lambda _: None,
                lambda _: None,
                on_end=receive,
            )
        self.assertEqual([event.reason for event in events], ["hangup"])

    async def test_provider_failures_release_listener_once(self) -> None:
        for failure in ("stt", "model", "tts"):
            await self.check_failure(failure)

    async def check_failure(self, failure: str) -> None:
        events: list[SessionEnd] = []
        closed = asyncio.Event()

        async def listen(
            *_: object, on_turn: Callable[[str], None], **kwargs: object
        ) -> None:
            try:
                if failure == "stt":
                    raise agents.APIError("private")
                on_turn("Sunday?")
                await asyncio.Event().wait()
            finally:
                closed.set()

        async def reply(question: str, emit: Callable[[str], None]) -> None:
            if failure == "model":
                raise ReplyError("private")
            emit("Test")

        chat = Mock(spec=Conversation)
        chat.reply = reply
        speaker = Mock(spec=Speaker)
        speaker.speak = AsyncMock(side_effect=SpeechError("private"))
        with (
            patch("dialogue.transcribe_microphone", listen),
            self.assertRaises(ExceptionGroup),
        ):
            await run_dialogue(
                Mock(spec=rtc.LocalAudioTrack),
                Mock(spec=deepgram.STT),
                chat,
                lambda _: None,
                lambda _: None,
                speaker=speaker,
                on_end=events.append,
            )
        self.assertTrue(closed.is_set())
        self.assertEqual([event.reason for event in events], ["provider_failure"])
        self.assertNotIn("private", repr(events))

    async def test_worker_duplicate_disconnect_and_cancellation(self) -> None:
        for cancel in (False, True):
            ctx = Mock(spec=agents.JobContext)
            ctx.job.metadata = "assigned"
            ctx.connect = AsyncMock()
            ready = asyncio.Event()
            ctx.connect.side_effect = lambda ready=ready, **kwargs: ready.set()
            task = asyncio.create_task(worker.entrypoint(ctx))
            await asyncio.wait_for(ready.wait(), 3)
            callbacks = {
                call.args[0]: call.args[1] for call in ctx.room.on.call_args_list
            }
            if cancel:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            else:
                callbacks["participant_disconnected"](Mock(identity="other"))
                await asyncio.sleep(0)
                ctx.shutdown.assert_not_called()
                callbacks["participant_disconnected"](Mock(identity="assigned"))
                callbacks["disconnected"]()
                await asyncio.wait_for(task, 3)
            ctx.shutdown.assert_called_once()
            self.assertRegex(
                ctx.shutdown.call_args.kwargs["reason"], r"^hangup duration_ms=\d+$"
            )
            for name, callback in callbacks.items():
                ctx.room.off.assert_any_call(name, callback)

    async def test_worker_provider_failure(self) -> None:
        ctx = Mock(spec=agents.JobContext)
        ctx.job.metadata = "assigned"
        ctx.connect = AsyncMock()
        with (
            patch("worker.publish_captions", side_effect=agents.APIError("private")),
            self.assertRaisesRegex(RuntimeError, "^Voice job failed$"),
        ):
            await worker.entrypoint(ctx, captions=True)
        ctx.shutdown.assert_called_once()
        self.assertRegex(
            ctx.shutdown.call_args.kwargs["reason"],
            r"^provider_failure duration_ms=\d+$",
        )

    async def test_callback_failure_does_not_hide_provider_error(self) -> None:
        def failing_emit(_: SessionEnd) -> None:
            raise RuntimeError("callback failed")

        async def listen(*_: object, **kwargs: object) -> None:
            raise agents.APIError("provider boom")

        with (
            patch("dialogue.transcribe_microphone", listen),
            self.assertRaises(ExceptionGroup) as caught,
        ):
            await run_dialogue(
                Mock(spec=rtc.LocalAudioTrack),
                Mock(spec=deepgram.STT),
                Mock(spec=Conversation),
                lambda _: None,
                lambda _: None,
                on_end=failing_emit,
            )
        self.assertTrue(
            any(isinstance(exc, agents.APIError) for exc in caught.exception.exceptions)
        )

    async def test_callback_failure_does_not_hide_cancellation(self) -> None:
        started = asyncio.Event()
        seen: list[SessionEnd] = []

        def failing_emit(event: SessionEnd) -> None:
            seen.append(event)
            raise RuntimeError("callback failed")

        async def hang() -> None:
            async with session_end(failing_emit):
                started.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(hang())
        await asyncio.wait_for(started.wait(), 3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual([event.reason for event in seen], ["hangup"])

    async def test_callback_cancelled_error_does_not_hide_provider_error(self) -> None:
        seen: list[SessionEnd] = []

        def cancelled_emit(event: SessionEnd) -> None:
            seen.append(event)
            raise asyncio.CancelledError("callback cancelled")

        async def listen(*_: object, **kwargs: object) -> None:
            raise agents.APIError("provider boom")

        with (
            patch("dialogue.transcribe_microphone", listen),
            self.assertRaises(ExceptionGroup) as caught,
        ):
            await run_dialogue(
                Mock(spec=rtc.LocalAudioTrack),
                Mock(spec=deepgram.STT),
                Mock(spec=Conversation),
                lambda _: None,
                lambda _: None,
                on_end=cancelled_emit,
            )
        self.assertEqual([event.reason for event in seen], ["provider_failure"])
        self.assertTrue(
            any(isinstance(exc, agents.APIError) for exc in caught.exception.exceptions)
        )

    async def test_callback_system_exception_not_suppressed(self) -> None:
        def fatal_emit(_: SessionEnd) -> None:
            raise SystemExit(2)

        with self.assertRaises(SystemExit):
            async with session_end(fatal_emit):
                raise ReplyError("provider boom")


if __name__ == "__main__":
    unittest.main()
