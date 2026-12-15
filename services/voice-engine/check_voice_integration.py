"""Offline integration checks for D8 mock browser-to-voice loop."""

import asyncio
import importlib
import json
import os
import sys
import tempfile
import unittest
from collections.abc import Callable
from contextlib import AsyncExitStack, aclosing
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import bridge
import dialogue
from captions import ReplySnapshotSession, TopicSnapshots
from dialogue import ReplySession
from livekit import agents, rtc
from livekit.plugins import deepgram
from mock_voice import MockVoiceSuite, open_mock_voice
from session_end import SessionEnd
from synthesis import RATE, Speaker
from worker import MIC

API_DIR = str(Path(__file__).resolve().parents[1] / "api")
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

_assistant: Any = importlib.import_module("assistant")
Settings = _assistant.Settings
pin_assistant = _assistant.pin_assistant
settings = _assistant.settings


class FakeRoomContext:
    """Minimal JobContext harness for exercising bridge.dialogue_entrypoint."""

    def __init__(self, *, caller: str, room_name: str) -> None:
        self.ctx = Mock(spec=agents.JobContext)
        self.ctx.job.metadata = caller
        self.ctx.job.room.name = room_name
        self.ctx.room.name = room_name
        self._connected = True
        self.ctx.room.isconnected = lambda: self._connected
        self.published: list[tuple[str, dict[str, object]]] = []
        self.listeners: dict[str, list[Callable[..., None]]] = {}
        self.track_published = asyncio.Event()

        def on(name: str, cb: Callable[..., None]) -> None:
            self.listeners.setdefault(name, []).append(cb)

        def off(name: str, cb: Callable[..., None]) -> None:
            items = self.listeners.get(name, [])
            if cb in items:
                items.remove(cb)

        async def publish_track(*_: object, **__: object) -> Mock:
            pub = Mock()
            pub.sid = "TR_REPLY"
            self.track_published.set()
            return pub

        async def unpublish_track(*_: object, **__: object) -> None:
            return None

        async def publish_data(payload: str, *, topic: str = "", **__: object) -> None:
            self.published.append((topic, json.loads(payload)))

        self.ctx.room.on.side_effect = on
        self.ctx.room.off.side_effect = off
        self.ctx.room.local_participant.publish_track = AsyncMock(
            side_effect=publish_track
        )
        self.ctx.room.local_participant.unpublish_track = AsyncMock(
            side_effect=unpublish_track
        )
        self.ctx.room.local_participant.publish_data = AsyncMock(
            side_effect=publish_data
        )
        self.ctx.connect = AsyncMock()


class VoiceIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_mock_providers_use_loopback_and_cannot_hit_real_endpoints(
        self,
    ) -> None:
        async with AsyncExitStack() as stack:
            source = await stack.enter_async_context(aclosing(rtc.AudioSource(RATE, 1)))
            with (
                patch("synthesis.ENDPOINT", "http://127.0.0.1:9/forbidden"),
                patch(
                    "mock_voice.recognizer",
                    wraps=__import__("transcription").recognizer,
                ) as rec_spy,
            ):
                suite = await open_mock_voice(
                    stack, source, instructions="Closed on Sunday."
                )
                self.assertEqual(rec_spy.call_args.kwargs["api_key"], "offline")
                self.assertTrue(
                    str(rec_spy.call_args.kwargs["endpoint"]).startswith(
                        "http://127.0.0.1:"
                    )
                )
                self.assertIsNotNone(suite.speaker._endpoint)
                self.assertTrue(
                    str(suite.speaker._endpoint).startswith("http://127.0.0.1:")
                )
                pieces: list[str] = []
                await suite.conversation.reply("Sunday?", pieces.append)
                self.assertEqual("".join(pieces), "We're closed on Sunday.")
                await suite.speaker.speak("".join(pieces))
                self.assertEqual(suite.mock_tts.requests, ["We're closed on Sunday."])

    def test_fail_closed_room_lookup_and_pinned_instructions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "assistant.sqlite3")
            with patch.dict(os.environ, {"ASSISTANT_DB": db_path}):
                saved = settings(
                    "demo",
                    Settings(
                        greeting="Pinned hello",
                        instructions="Saturday 9 am to 5 pm. Closed on Sunday.",
                    ),
                )
                pin_assistant("demo", "demo-room-1", "browser-1", saved)
                # Mutate workspace settings after pinning; room must keep v1.
                settings(
                    "demo",
                    Settings(
                        greeting="Updated hello",
                        instructions="Open Sunday 11 am to 4 pm.",
                    ),
                )

                async def run_missing_cases() -> None:
                    for caller, room in (
                        ("", "demo-room-1"),
                        ("browser-1", ""),
                        ("wrong-caller", "demo-room-1"),
                        ("browser-1", "wrong-room"),
                    ):
                        events: list[SessionEnd] = []
                        fake = FakeRoomContext(caller=caller, room_name=room)
                        await bridge.dialogue_entrypoint(
                            fake.ctx, on_session_end=events.append
                        )
                        fake.ctx.connect.assert_not_awaited()
                        self.assertEqual([e.reason for e in events], ["error"])

                    with patch("assistant.time.time", return_value=4_000_000_000):
                        expired_events: list[SessionEnd] = []
                        fake = FakeRoomContext(
                            caller="browser-1", room_name="demo-room-1"
                        )
                        await bridge.dialogue_entrypoint(
                            fake.ctx, on_session_end=expired_events.append
                        )
                        fake.ctx.connect.assert_not_awaited()
                        self.assertEqual([e.reason for e in expired_events], ["error"])

                    # Valid pinned session receives original v1 instructions.
                    captured_instructions: list[str] = []

                    async def factory(
                        stack: AsyncExitStack,
                        source: rtc.AudioSource,
                        instructions: str,
                    ) -> MockVoiceSuite:
                        captured_instructions.append(instructions)
                        return await open_mock_voice(
                            stack, source, instructions=instructions
                        )

                    valid_events: list[SessionEnd] = []
                    fake = FakeRoomContext(caller="browser-1", room_name="demo-room-1")

                    async def fake_dialogue(*_: object, **__: object) -> None:
                        return None

                    async def connect_and_emit(*_: object, **__: object) -> None:
                        return None

                    fake.ctx.connect.side_effect = connect_and_emit
                    with patch("bridge.run_dialogue", fake_dialogue):
                        task = asyncio.create_task(
                            bridge.dialogue_entrypoint(
                                fake.ctx,
                                provider_factory=factory,
                                on_session_end=valid_events.append,
                            )
                        )
                        await asyncio.wait_for(fake.track_published.wait(), 3)
                        for cb in list(fake.listeners.get("track_subscribed", [])):
                            pub = Mock()
                            pub.source = MIC
                            track = Mock(spec=rtc.RemoteAudioTrack)
                            track.kind = rtc.TrackKind.KIND_AUDIO
                            participant = Mock()
                            participant.identity = "browser-1"
                            cb(track, pub, participant)
                        await asyncio.wait_for(task, 3)

                    self.assertEqual(
                        captured_instructions,
                        ["Saturday 9 am to 5 pm. Closed on Sunday."],
                    )
                    self.assertEqual([e.reason for e in valid_events], ["hangup"])
                    self.assertNotIn(
                        "Saturday 9 am to 5 pm",
                        fake.ctx.shutdown.call_args.kwargs["reason"],
                    )

                asyncio.run(run_missing_cases())

    async def test_distinguishes_mic_end_silence_hangup_provider_failure_and_timeout(
        self,
    ) -> None:
        async def run_case(mode: str) -> tuple[list[SessionEnd], FakeRoomContext]:
            events: list[SessionEnd] = []
            fake = FakeRoomContext(caller="caller-1", room_name="demo-1")
            snapshot = Mock()
            snapshot.version = 1
            snapshot.greeting = "Hi"
            snapshot.instructions = "Closed on Sunday."

            async def factory(
                stack: AsyncExitStack, source: rtc.AudioSource, instructions: str
            ) -> MockVoiceSuite:
                suite = await open_mock_voice(stack, source, instructions=instructions)
                if mode == "provider_failure":
                    suite.mock_llm.fail_request = True
                return suite

            async def fake_dialogue(
                track: object,
                speech: object,
                chat: ReplySession,
                on_tx: object,
                on_reply: object,
                *,
                speaker: Speaker | None = None,
                silence_seconds: float = 10.0,
                on_interrupt: Callable[[], None] | None = None,
                on_end: Callable[[SessionEnd], None] | None = None,
            ) -> None:
                if mode == "mic_end":
                    if on_end is not None:
                        on_end(SessionEnd("hangup", 5))
                    return
                if mode == "silence":
                    if on_end is not None:
                        on_end(SessionEnd("silence", 10))
                    return
                if mode == "provider_failure":
                    await chat.reply("Sunday?", lambda _: None)
                await asyncio.Event().wait()

            with patch("bridge.run_dialogue", fake_dialogue):
                if mode == "time_limit":
                    orig_timeout = asyncio.timeout
                    with patch(
                        "bridge.asyncio.timeout",
                        side_effect=lambda _: orig_timeout(0.6),
                    ):
                        task = asyncio.create_task(
                            bridge.dialogue_entrypoint(
                                fake.ctx,
                                lookup=lambda *_: snapshot,
                                provider_factory=factory,
                                on_session_end=events.append,
                            )
                        )
                        await asyncio.wait_for(fake.track_published.wait(), 3)
                        await asyncio.wait_for(task, 3)
                    return events, fake

                task = asyncio.create_task(
                    bridge.dialogue_entrypoint(
                        fake.ctx,
                        lookup=lambda *_: snapshot,
                        provider_factory=factory,
                        on_session_end=events.append,
                    )
                )
                await asyncio.wait_for(fake.track_published.wait(), 3)
                pub = Mock()
                pub.source = MIC
                track = Mock(spec=rtc.RemoteAudioTrack)
                track.kind = rtc.TrackKind.KIND_AUDIO
                participant = Mock()
                participant.identity = "caller-1"
                for cb in list(fake.listeners.get("track_subscribed", [])):
                    cb(track, pub, participant)
                if mode == "hangup":
                    await asyncio.sleep(0.05)
                    for cb in list(fake.listeners.get("participant_disconnected", [])):
                        cb(participant)
                if mode == "provider_failure":
                    with self.assertRaisesRegex(RuntimeError, "^Voice job failed$"):
                        await asyncio.wait_for(task, 3)
                else:
                    await asyncio.wait_for(task, 3)
            return events, fake

        for mode, expected_reason in (
            ("mic_end", "hangup"),
            ("silence", "silence"),
            ("hangup", "hangup"),
            ("provider_failure", "provider_failure"),
            ("time_limit", "time_limit"),
        ):
            events, fake = await run_case(mode)
            self.assertEqual([e.reason for e in events], [expected_reason], msg=mode)
            fake.ctx.shutdown.assert_called_once()
            fake.ctx.room.local_participant.unpublish_track.assert_awaited_once()
            self.assertEqual(
                fake.listeners,
                {
                    "track_subscribed": [],
                    "participant_disconnected": [],
                    "disconnected": [],
                },
            )

    async def test_cancelled_turn_drops_stale_text_and_audio_with_monotonic_revisions(
        self,
    ) -> None:
        async with AsyncExitStack() as stack:
            source = await stack.enter_async_context(aclosing(rtc.AudioSource(RATE, 1)))
            suite = await open_mock_voice(
                stack,
                source,
                instructions="Closed on Sunday.",
                tts_duration=0.8,
                tts_chunk_delay=0.01,
            )
            sent_packets: list[dict[str, object]] = []
            room = Mock(spec=rtc.Room)
            room.isconnected.return_value = True

            async def record_data(payload: str, **__: object) -> None:
                sent_packets.append(json.loads(payload))

            room.local_participant.publish_data = AsyncMock(side_effect=record_data)
            snapshots = TopicSnapshots(room, "caller-1", "demo.reply.v1")
            tracked = ReplySnapshotSession(suite.conversation, snapshots)

            suite.mock_llm.gate.clear()
            suite.mock_tts.release.clear()
            captured_pcm = bytearray()
            orig_capture = source.capture_frame

            async def spy_capture(frame: rtc.AudioFrame) -> None:
                await orig_capture(frame)
                captured_pcm.extend(frame.data.cast("B"))

            self.enterContext(patch.object(source, "capture_frame", spy_capture))

            async def mic(
                *_: object,
                on_speech: Callable[[bool], None],
                on_turn: Callable[[str], None],
            ) -> None:
                on_speech(True)
                on_turn("When do you open Saturday?")
                on_speech(False)
                # Wait until Turn 1 emits its first partial, then interrupt mid-stream.
                while not suite.mock_llm.histories:
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0.03)
                on_speech(True)
                suite.mock_llm.gate.set()
                suite.mock_tts.release.set()
                await asyncio.sleep(0.03)
                on_turn("Actually, what about Sunday?")
                on_speech(False)
                await asyncio.sleep(0.25)

            writer = asyncio.create_task(snapshots.run())
            with patch("dialogue.transcribe_microphone", mic):
                try:
                    await dialogue.run_dialogue(
                        Mock(spec=rtc.LocalAudioTrack),
                        Mock(spec=deepgram.STT),
                        tracked,
                        lambda _: None,
                        lambda _: None,
                        speaker=suite.speaker,
                        silence_seconds=0.15,
                        on_interrupt=tracked.invalidate_active,
                    )
                finally:
                    snapshots.close()
                    await writer

            # Turn 1 must never publish final=True or stale completed Saturday answer.
            self.assertFalse(
                any("open from 9 am to 5 pm" in str(p["text"]) for p in sent_packets)
            )
            finals = [p for p in sent_packets if p["final"] is True]
            self.assertEqual(len(finals), 1)
            self.assertEqual(finals[0]["text"], "We're closed on Sunday.")
            revisions = [int(str(p["revision"])) for p in sent_packets]
            self.assertEqual(revisions, sorted(set(revisions)))
            # Turn 1 never reached TTS; only Turn 2 ("We're closed on Sunday.") was spoken.
            self.assertEqual(suite.mock_tts.requests, ["We're closed on Sunday."])
            self.assertTrue(any(captured_pcm))


if __name__ == "__main__":
    unittest.main()
