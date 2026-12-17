"""Offline integration checks for D8 mock browser-to-voice loop."""

import asyncio
import importlib
import json
import os
import sqlite3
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
_sessions: Any = importlib.import_module("sessions")
HoursUpdate = _assistant.HoursUpdate
Settings = _assistant.Settings
hours = _assistant.hours
pin_assistant = _assistant.pin_assistant
pin_hours = _assistant.pin_hours
settings = _assistant.settings
register_session = _sessions.register_session
review_sessions = _sessions.review_sessions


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
    def test_live_stt_requires_explicit_selection_and_key(self) -> None:
        args = ("ws://127.0.0.1:7880", "local", "offline")
        with (
            patch.dict(os.environ, DEEPGRAM_API_KEY="offline", VOICE_MODE="hours"),
            patch("bridge.agents.AgentServer") as server,
        ):
            register = server.return_value.rtc_session.return_value
            bridge.create_dialogue_server(*args)
            register.assert_called_once_with(bridge.dialogue_job)
            bridge.create_dialogue_server(*args, deepgram_stt=True)
            register.assert_called_with(bridge.deepgram_job)
            os.environ["VOICE_MODE"] = "instructions"
            with self.assertRaisesRegex(ValueError, "VOICE_MODE"):
                bridge.create_dialogue_server(*args, deepgram_stt=True)
            os.environ["VOICE_MODE"] = "hours"
            for key in ("", "   ", "bad\nkey"):
                os.environ["DEEPGRAM_API_KEY"] = key
                with self.assertRaisesRegex(ValueError, "DEEPGRAM_API_KEY"):
                    bridge.create_dialogue_server(*args, deepgram_stt=True)
            self.assertEqual(register.call_count, 2)

    async def test_live_job_checks_room_before_opening_speech(self) -> None:
        fake = FakeRoomContext(caller="caller", room_name="room")
        with (
            patch("bridge.default_workspace_lookup", side_effect=PermissionError),
            patch("bridge._deepgram_audio") as factory,
        ):
            await bridge.deepgram_job(fake.ctx)
            factory.assert_not_called()
            fake.ctx.connect.assert_not_called()
            fake.ctx.shutdown.assert_called_once()

    async def test_shutdown_survives_database_failure(self) -> None:
        fake = FakeRoomContext(caller="caller", room_name="room")
        persist = Mock(side_effect=sqlite3.OperationalError("private details"))
        events: list[SessionEnd] = []
        with (
            patch.object(bridge, "_run_voice_room", return_value="hangup"),
            self.assertLogs("bridge", level="WARNING") as logs,
        ):
            await bridge.dialogue_entrypoint(
                fake.ctx,
                workspace="demo",
                dialogue_mode="instructions",
                claim_session_fn=Mock(return_value="session"),
                lookup=Mock(return_value=Mock(instructions="")),
                hours_lookup=Mock(),
                complete_session_fn=persist,
                on_session_end=events.append,
            )
        self.assertNotIn("private details", str(logs.output))
        persist.assert_called_once()
        self.assertEqual([event.reason for event in events], ["hangup"])
        fake.ctx.shutdown.assert_called_once_with(
            reason=f"hangup duration_ms={events[0].duration_ms}"
        )

    async def test_shutdown_survives_callback_errors_and_preserves_failures(
        self,
    ) -> None:
        for failure, hook_error, expected, reason in (
            (None, RuntimeError(), RuntimeError, "hangup"),
            (None, SystemExit(), SystemExit, "hangup"),
            (
                TimeoutError(),
                asyncio.CancelledError(),
                TimeoutError,
                "provider_failure",
            ),
            (
                asyncio.CancelledError(),
                RuntimeError(),
                asyncio.CancelledError,
                "hangup",
            ),
        ):
            with self.subTest(failure=failure, hook_error=hook_error):
                fake = FakeRoomContext(caller="caller", room_name="room")
                hook = Mock(side_effect=hook_error)
                with (
                    patch.object(
                        bridge,
                        "_run_voice_room",
                        side_effect=failure,
                        return_value="hangup",
                    ),
                    self.assertRaises(expected) as caught,
                ):
                    await bridge._run_voice_job(
                        fake.ctx,
                        workspace="demo",
                        workspace_lookup=None,
                        lookup=Mock(return_value=Mock(instructions="")),
                        hours_lookup=Mock(),
                        claim_session_fn=Mock(return_value="session"),
                        complete_session_fn=Mock(),
                        dialogue_mode="instructions",
                        silence_seconds=10,
                        provider_factory=None,
                        on_session_end=hook,
                    )
                self.assertIs(caught.exception, failure or hook_error)
                hook.assert_called_once()
                fake.ctx.shutdown.assert_called_once()
                self.assertTrue(
                    fake.ctx.shutdown.call_args.kwargs["reason"].startswith(
                        reason + " "
                    )
                )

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
                os.environ.pop("DATABASE_URL", None)
                saved = settings(
                    "demo",
                    Settings(
                        greeting="Pinned hello",
                        instructions="Saturday 9 am to 5 pm. Closed on Sunday.",
                    ),
                )
                pinned_h = hours("demo")
                pin_assistant("demo", "demo-room-1", "browser-1", saved)
                pin_hours("demo", "demo-room-1", "browser-1", pinned_h)
                register_session(
                    "demo",
                    "demo-room-1",
                    "browser-1",
                    mode="test",
                    assistant_version=saved.version,
                )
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
                                dialogue_mode="instructions",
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
            hours_snap = Mock()
            hours_snap.workspace = "demo"
            hours_snap.version = 2
            hours_snap.days = {}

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
                intro: str | None = None,
                silence_seconds: float = 10.0,
                on_interrupt: Callable[[], None] | None = None,
                on_turn_complete: Callable[[], None] | None = None,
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
                        side_effect=lambda _: orig_timeout(4),
                    ):
                        task = asyncio.create_task(
                            bridge.dialogue_entrypoint(
                                fake.ctx,
                                workspace="demo",
                                lookup=lambda *_: snapshot,
                                hours_lookup=lambda *_: hours_snap,
                                claim_session_fn=lambda *_: "sess-1",
                                complete_session_fn=lambda *_: None,
                                dialogue_mode="instructions",
                                provider_factory=factory,
                                on_session_end=events.append,
                            )
                        )
                        await asyncio.wait_for(fake.track_published.wait(), 8)
                        await asyncio.wait_for(task, 8)
                    return events, fake

                task = asyncio.create_task(
                    bridge.dialogue_entrypoint(
                        fake.ctx,
                        workspace="demo",
                        lookup=lambda *_: snapshot,
                        hours_lookup=lambda *_: hours_snap,
                        claim_session_fn=lambda *_: "sess-1",
                        complete_session_fn=lambda *_: None,
                        dialogue_mode="instructions",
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
                tts_durations=(0.8, 0.4),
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
            played = asyncio.Event()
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
                await asyncio.wait_for(played.wait(), 5)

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
                        on_interrupt=lambda: _drop_only(tracked),
                        on_turn_complete=played.set,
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

    async def test_workspace_lookup_independent_versions_and_empty_hours(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "multi.sqlite3")
            with patch.dict(os.environ, {"ASSISTANT_DB": db_path}):
                os.environ.pop("DATABASE_URL", None)
                # Independent assistant and hours versions per workspace.
                settings(
                    "business-a",
                    Settings(greeting="Biz A", instructions="Ignore this"),
                )
                asst_a = settings(
                    "business-a",
                    Settings(greeting="Biz A v2", instructions="Ignore this too"),
                )
                hrs_a = hours(
                    "business-a",
                    HoursUpdate.model_validate(
                        {
                            "days": {
                                "saturday": {"opens": "09:00", "closes": "17:30"},
                                "sunday": None,
                            }
                        }
                    ),
                )
                asst_b = settings(
                    "business-b",
                    Settings(greeting="Biz B", instructions="Ignore B"),
                )
                hrs_b = hours(
                    "business-b",
                    HoursUpdate.model_validate(
                        {
                            "days": {
                                "saturday": {"opens": "09:00", "closes": "17:30"},
                                "sunday": {"opens": "11:00", "closes": "16:00"},
                            }
                        }
                    ),
                )
                # Empty schedule in demo workspace must ask clarification, never invent hours.
                asst_empty = settings("demo")
                hrs_empty = hours("demo")

                self.assertNotEqual(asst_a.version, hrs_a.version)
                pin_assistant("business-a", "room-a", "caller-a", asst_a)
                pin_hours("business-a", "room-a", "caller-a", hrs_a)
                register_session(
                    "business-a",
                    "room-a",
                    "caller-a",
                    mode="test",
                    assistant_version=asst_a.version,
                )

                pin_assistant("business-b", "room-b", "caller-b", asst_b)
                pin_hours("business-b", "room-b", "caller-b", hrs_b)
                register_session(
                    "business-b",
                    "room-b",
                    "caller-b",
                    mode="test",
                    assistant_version=asst_b.version,
                )

                pin_assistant("demo", "room-empty", "caller-empty", asst_empty)
                pin_hours("demo", "room-empty", "caller-empty", hrs_empty)
                register_session(
                    "demo",
                    "room-empty",
                    "caller-empty",
                    mode="test",
                    assistant_version=asst_empty.version,
                )

                async def run_for_room(
                    room: str, caller: str, question: str
                ) -> tuple[list[tuple[str, dict[str, object]]], list[SessionEnd]]:
                    fake = FakeRoomContext(caller=caller, room_name=room)
                    events: list[SessionEnd] = []

                    async def fake_dialogue(
                        track: object,
                        speech: object,
                        chat: ReplySession,
                        on_tx: object,
                        on_reply: object,
                        *,
                        speaker: Speaker | None = None,
                        intro: str | None = None,
                        silence_seconds: float = 10.0,
                        on_interrupt: Callable[[], None] | None = None,
                        on_turn_complete: Callable[[], None] | None = None,
                        on_end: Callable[[SessionEnd], None] | None = None,
                    ) -> None:
                        await chat.reply(question, lambda _: None)
                        if on_turn_complete is not None:
                            on_turn_complete()
                        if on_end is not None:
                            on_end(SessionEnd("silence", 10))

                    with patch("bridge.run_dialogue", fake_dialogue):
                        task = asyncio.create_task(
                            bridge.dialogue_entrypoint(
                                fake.ctx,
                                on_session_end=events.append,
                            )
                        )
                        await asyncio.wait_for(fake.track_published.wait(), 3)
                        pub = Mock()
                        pub.source = MIC
                        track = Mock(spec=rtc.RemoteAudioTrack)
                        track.kind = rtc.TrackKind.KIND_AUDIO
                        participant = Mock()
                        participant.identity = caller
                        for cb in list(fake.listeners.get("track_subscribed", [])):
                            cb(track, pub, participant)
                        await asyncio.wait_for(task, 3)
                    return fake.published, events

                pub_a, ev_a = await run_for_room("room-a", "caller-a", "Sunday?")
                pub_b, ev_b = await run_for_room("room-b", "caller-b", "Sunday?")
                pub_e, ev_e = await run_for_room(
                    "room-empty", "caller-empty", "Sunday?"
                )
                self.assertEqual([e.reason for e in ev_a], ["silence"])
                self.assertEqual([e.reason for e in ev_b], ["silence"])
                self.assertEqual([e.reason for e in ev_e], ["silence"])
                self.assertIn(
                    "We're closed on Sunday.",
                    [
                        str(p["text"])
                        for topic, p in pub_a
                        if topic == "demo.reply.v1" and p["final"] is True
                    ],
                )
                self.assertIn(
                    "On Sunday, we're open from 11 am to 4 pm.",
                    [
                        str(p["text"])
                        for topic, p in pub_b
                        if topic == "demo.reply.v1" and p["final"] is True
                    ],
                )
                empty_texts = [
                    str(p["text"])
                    for topic, p in pub_e
                    if topic == "demo.reply.v1" and p["final"] is True
                ]
                self.assertEqual(len(empty_texts), 1)
                self.assertIn("don't have confirmed hours for Sunday", empty_texts[0])

                rev_a = review_sessions("business-a")
                rev_b = review_sessions("business-b")
                self.assertEqual(rev_a.live_totals.total_sessions, 0)
                self.assertEqual(rev_b.live_totals.total_sessions, 0)
                self.assertEqual(rev_a.test_sessions[0].outcome, "answered")
                self.assertEqual(rev_b.test_sessions[0].outcome, "answered")

    async def test_answered_requires_audio_playout_completion_and_emits_interrupts(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "playout.sqlite3")
            with patch.dict(os.environ, {"ASSISTANT_DB": db_path}):
                os.environ.pop("DATABASE_URL", None)
                asst = settings("business-a")
                hrs = hours(
                    "business-a",
                    HoursUpdate.model_validate({"days": {"sunday": None}}),
                )
                pin_assistant("business-a", "room-p", "caller-p", asst)
                pin_hours("business-a", "room-p", "caller-p", hrs)
                register_session(
                    "business-a",
                    "room-p",
                    "caller-p",
                    mode="test",
                    assistant_version=asst.version,
                )

                fake = FakeRoomContext(caller="caller-p", room_name="room-p")
                events: list[SessionEnd] = []

                async def mic_interrupt_during_tts(
                    *_: object,
                    on_speech: Callable[[bool], None],
                    on_turn: Callable[[str], None],
                ) -> None:
                    # Emit Turn 1, wait until TTS starts, interrupt before playout finishes.
                    on_speech(True)
                    on_turn("Sunday?")
                    on_speech(False)
                    await asyncio.sleep(0.15)
                    on_speech(True)
                    await asyncio.sleep(0.05)

                with patch("dialogue.transcribe_microphone", mic_interrupt_during_tts):
                    task = asyncio.create_task(
                        bridge.dialogue_entrypoint(
                            fake.ctx,
                            silence_seconds=0.1,
                            on_session_end=events.append,
                        )
                    )
                    await asyncio.wait_for(fake.track_published.wait(), 3)
                    pub = Mock()
                    pub.source = MIC
                    track = Mock(spec=rtc.RemoteAudioTrack)
                    track.kind = rtc.TrackKind.KIND_AUDIO
                    participant = Mock()
                    participant.identity = "caller-p"
                    for cb in list(fake.listeners.get("track_subscribed", [])):
                        cb(track, pub, participant)
                    await asyncio.wait_for(task, 5)

                # Text final=True was produced, but TTS playout was interrupted before completion.
                controls = [
                    payload
                    for topic, payload in fake.published
                    if topic == "demo.control.v1"
                ]
                self.assertTrue(any(c.get("type") == "interrupt" for c in controls))
                self.assertFalse(any(c.get("type") == "answered" for c in controls))
                rev = review_sessions("business-a")
                self.assertEqual(rev.test_sessions[0].outcome, "no_speech")


def _drop_only(tracked: ReplySnapshotSession) -> None:
    tracked.invalidate_active()


if __name__ == "__main__":
    unittest.main()
