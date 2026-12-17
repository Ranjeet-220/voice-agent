"""Connect an authorized LiveKit room microphone to run_dialogue with workspace pinning."""

import asyncio
import importlib
import logging
import os
import sqlite3
import sys
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, aclosing
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from typing import Any, Literal, Protocol, cast

import aiohttp
from business_hours import ApprovedHours, AssistantVersion, HoursConversation, OpenHours
from captions import (
    ControlPublisher,
    ReplySnapshotSession,
    TopicSnapshots,
    TranscriptPublisher,
)
from dialogue import ReplySession, run_dialogue
from gemini_hours import GeminiHours, business_clock, gemini_key, open_gemini
from google.genai.client import AsyncClient
from livekit import agents, rtc
from livekit.plugins import deepgram
from mock_voice import MockTTS, MockVoiceSuite, open_mock_voice
from replies import ReplyError
from session_end import Reason, SessionEnd, session_end
from synthesis import RATE as SPEECH_RATE
from synthesis import Speaker, SpeechError
from transcription import recognizer, select_language
from worker import AGENT_NAME, MIC

DEFAULT_SILENCE_SECONDS = 10.0
TRUSTED_ASSISTANT_ID = "reception"
DialogueMode = Literal["hours", "instructions"]
SessionOutcome = Literal["answered", "no_speech", "failed"]


class AssistantSnapshot(Protocol):
    @property
    def version(self) -> int: ...

    @property
    def greeting(self) -> str: ...

    @property
    def instructions(self) -> str: ...


class DayHoursSnapshot(Protocol):
    @property
    def opens(self) -> str: ...

    @property
    def closes(self) -> str: ...


class HoursSnapshot(Protocol):
    @property
    def workspace(self) -> str: ...

    @property
    def version(self) -> int: ...

    @property
    def days(self) -> Mapping[str, DayHoursSnapshot | None]: ...


@dataclass(slots=True)
class HoursAudio:
    stt: deepgram.STT
    speaker: Speaker
    gemini: AsyncClient | None = None
    bilingual: bool = False


WorkspaceLookup = Callable[[str, str], str]
AssistantLookup = Callable[[str, str, str], AssistantSnapshot]
HoursLookup = Callable[[str, str, str], HoursSnapshot]
SessionClaim = Callable[[str, str, str], str]
SessionComplete = Callable[[str, str, str, Reason, SessionOutcome, int], object]
ProviderFactory = Callable[
    [AsyncExitStack, rtc.AudioSource, str], Awaitable[MockVoiceSuite | HoursAudio]
]


def _api_module(name: str) -> Any:
    api_dir = str(Path(__file__).resolve().parents[1] / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    return importlib.import_module(name)


def check_postgres_readiness() -> None:
    if "DATABASE_URL" in os.environ:
        _api_module("database").check_ready()


def default_workspace_lookup(room: str, caller: str) -> str:
    return cast(WorkspaceLookup, _api_module("assistant").room_workspace)(room, caller)


def default_room_lookup(workspace: str, room: str, caller: str) -> AssistantSnapshot:
    return cast(AssistantLookup, _api_module("assistant").room_assistant)(
        workspace, room, caller
    )


def default_hours_lookup(workspace: str, room: str, caller: str) -> HoursSnapshot:
    return cast(HoursLookup, _api_module("assistant").room_hours)(
        workspace, room, caller
    )


def default_session_claim(workspace: str, room: str, caller: str) -> str:
    return cast(SessionClaim, _api_module("sessions").claim_session)(
        workspace, room, caller
    )


def default_session_complete(
    workspace: str,
    room: str,
    caller: str,
    reason: Reason,
    outcome: SessionOutcome,
    duration_ms: int,
) -> object:
    complete = _api_module("sessions").complete_session
    try:
        return complete(
            workspace,
            room,
            caller,
            reason=reason,
            outcome=outcome,
            duration_ms=duration_ms,
        )
    except _api_module("database").DatabaseError:
        raise OSError("Could not persist voice session") from None


def _deepgram_key() -> str:
    key = os.environ.get("DEEPGRAM_API_KEY", "").strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError(
            "Live recognition requires a valid server-side DEEPGRAM_API_KEY"
        )
    return key


async def _deepgram_audio(
    stack: AsyncExitStack, source: rtc.AudioSource, _instructions: str
) -> HoursAudio:
    """Send speech only to the fixed recognition endpoint. Playback stays local."""
    key = _deepgram_key()
    session = await stack.enter_async_context(aiohttp.ClientSession())
    speech = recognizer(session, api_key=key)
    stack.push_async_callback(speech.aclose)
    return HoursAudio(speech, await MockTTS().open(stack, source))


async def _gemini_audio(
    stack: AsyncExitStack, source: rtc.AudioSource, instructions: str
) -> HoursAudio:
    audio = await _deepgram_audio(stack, source, instructions)
    audio.gemini = await open_gemini(stack)
    return audio


async def _india_audio(
    stack: AsyncExitStack, source: rtc.AudioSource, _instructions: str
) -> HoursAudio:
    key = _deepgram_key()
    session = await stack.enter_async_context(aiohttp.ClientSession())
    speech = recognizer(session, api_key=key, bilingual=True)
    stack.push_async_callback(speech.aclose)
    return HoursAudio(
        speech,
        Speaker(session, source, api_key=key, bilingual=True),
        await open_gemini(stack),
        bilingual=True,
    )


async def _default_providers(
    stack: AsyncExitStack, source: rtc.AudioSource, instructions: str
) -> MockVoiceSuite:
    return await open_mock_voice(stack, source, instructions=instructions)


def _build_hours_session(
    workspace: str,
    assistant_snap: AssistantSnapshot,
    hours_snap: HoursSnapshot,
) -> HoursConversation:
    if hours_snap.workspace != workspace:
        raise PermissionError("Hours snapshot workspace mismatch")
    # Assistant settings and business hours have independent version counters.
    version_tag = f"a{assistant_snap.version}-h{hours_snap.version}"
    scope = AssistantVersion(
        organization=workspace,
        assistant=TRUSTED_ASSISTANT_ID,
        version=version_tag,
    )
    days: dict[str, OpenHours | None] = {}
    for day, slot in hours_snap.days.items():
        if slot is None:
            days[day] = None
        else:
            days[day] = OpenHours(
                opens=time.fromisoformat(slot.opens),
                closes=time.fromisoformat(slot.closes),
            )
    return HoursConversation(scope, ApprovedHours(scope, days))


async def dialogue_entrypoint(
    ctx: agents.JobContext,
    *,
    workspace: str | None = None,
    workspace_lookup: WorkspaceLookup | None = None,
    lookup: AssistantLookup | None = None,
    hours_lookup: HoursLookup | None = None,
    claim_session_fn: SessionClaim | None = None,
    complete_session_fn: SessionComplete | None = None,
    dialogue_mode: DialogueMode | None = None,
    silence_seconds: float = DEFAULT_SILENCE_SECONDS,
    provider_factory: ProviderFactory | None = None,
    on_session_end: Callable[[SessionEnd], None] | None = None,
) -> None:
    try:
        await _run_voice_job(
            ctx,
            workspace=workspace,
            workspace_lookup=workspace_lookup,
            lookup=lookup,
            hours_lookup=hours_lookup,
            claim_session_fn=claim_session_fn,
            complete_session_fn=complete_session_fn,
            dialogue_mode=dialogue_mode,
            silence_seconds=silence_seconds,
            provider_factory=provider_factory,
            on_session_end=on_session_end,
        )
    except (
        ExceptionGroup,
        agents.APIError,
        ReplyError,
        SpeechError,
        OSError,
        RuntimeError,
        ValueError,
    ):
        raise RuntimeError("Voice job failed") from None


def _resolve_mode(dialogue_mode: DialogueMode | None) -> DialogueMode:
    if dialogue_mode is not None:
        return dialogue_mode
    raw = os.getenv("VOICE_MODE", "hours").strip().lower()
    if raw == "instructions":
        return "instructions"
    if raw == "hours":
        return "hours"
    raise ValueError("Unsupported VOICE_MODE")


async def _run_voice_job(
    ctx: agents.JobContext,
    *,
    workspace: str | None,
    workspace_lookup: WorkspaceLookup | None,
    lookup: AssistantLookup | None,
    hours_lookup: HoursLookup | None,
    claim_session_fn: SessionClaim | None,
    complete_session_fn: SessionComplete | None,
    dialogue_mode: DialogueMode | None,
    silence_seconds: float,
    provider_factory: ProviderFactory | None,
    on_session_end: Callable[[SessionEnd], None] | None,
) -> None:
    caller = ctx.job.metadata
    room_name = ctx.job.room.name or ctx.room.name
    resolved_workspace: str | None = workspace
    claimed = False
    answered = False

    def report_end(event: SessionEnd) -> None:
        if claimed and resolved_workspace is not None and caller and room_name:
            outcome: SessionOutcome = (
                "failed"
                if event.reason in ("provider_failure", "error")
                else "answered"
                if answered
                else "no_speech"
            )
            persist = complete_session_fn or default_session_complete
            try:
                persist(
                    resolved_workspace,
                    room_name,
                    caller,
                    event.reason,
                    outcome,
                    event.duration_ms,
                )
            except (OSError, sqlite3.Error):
                # Database errors may contain private paths or session details.
                logging.getLogger(__name__).warning(
                    "Could not save voice session result"
                )
        if on_session_end is not None:
            on_session_end(event)

    def shutdown(event: SessionEnd) -> None:
        try:
            report_end(event)
        finally:
            ctx.shutdown(reason=f"{event.reason} duration_ms={event.duration_ms}")

    async with session_end(shutdown) as finish:
        if not caller or not room_name:
            finish("error")
            return
        try:
            mode = _resolve_mode(dialogue_mode)
            if resolved_workspace is None:
                resolved_workspace = (workspace_lookup or default_workspace_lookup)(
                    room_name, caller
                )
            claim = claim_session_fn or default_session_claim
            claim(resolved_workspace, room_name, caller)
            claimed = True
            assistant_snap = (lookup or default_room_lookup)(
                resolved_workspace, room_name, caller
            )
            hours_snap = (hours_lookup or default_hours_lookup)(
                resolved_workspace, room_name, caller
            )
            hours_session = (
                _build_hours_session(resolved_workspace, assistant_snap, hours_snap)
                if mode == "hours"
                else None
            )
        except (PermissionError, ValueError):
            finish("error")
            return

        def mark_answered() -> None:
            nonlocal answered
            answered = True

        deadline = asyncio.timeout(120)
        try:
            async with deadline:
                reason = await _run_voice_room(
                    ctx,
                    caller=caller,
                    instructions=assistant_snap.instructions,
                    greeting=assistant_snap.greeting,
                    workspace=resolved_workspace,
                    hours_session=hours_session,
                    silence_seconds=silence_seconds,
                    provider_factory=provider_factory or _default_providers,
                    on_answered=mark_answered,
                )
                finish(reason)
        except TimeoutError:
            if not deadline.expired():
                raise
            finish("time_limit")


async def _run_voice_room(
    ctx: agents.JobContext,
    *,
    caller: str,
    instructions: str,
    greeting: str,
    workspace: str,
    hours_session: HoursConversation | None,
    silence_seconds: float,
    provider_factory: ProviderFactory,
    on_answered: Callable[[], None],
) -> Reason:
    room = ctx.room
    left = asyncio.Event()
    microphone: asyncio.Future[rtc.Track] = asyncio.get_running_loop().create_future()

    def on_track(
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ) -> None:
        if (
            participant.identity == caller
            and publication.source == MIC
            and track.kind == rtc.TrackKind.KIND_AUDIO
            and not microphone.done()
        ):
            microphone.set_result(track)

    def on_leave(participant: rtc.RemoteParticipant) -> None:
        if participant.identity == caller:
            left.set()

    def disconnected(*_: object) -> None:
        left.set()

    room.on("track_subscribed", on_track)
    room.on("participant_disconnected", on_leave)
    room.on("disconnected", disconnected)
    try:
        await ctx.connect(auto_subscribe=agents.AutoSubscribe.AUDIO_ONLY)
        async with AsyncExitStack() as stack:
            source = await stack.enter_async_context(
                aclosing(rtc.AudioSource(SPEECH_RATE, 1))
            )
            suite = await provider_factory(stack, source, instructions)
            reply_track = rtc.LocalAudioTrack.create_audio_track(
                "assistant-reply", source
            )
            publication = await room.local_participant.publish_track(
                reply_track, rtc.TrackPublishOptions(source=MIC)
            )
            stack.push_async_callback(
                lambda: _unpublish_if_connected(room, publication.sid)
            )

            transcript_snapshots = TopicSnapshots(room, caller, "demo.transcript.v1")
            reply_snapshots = TopicSnapshots(room, caller, "demo.reply.v1")
            control_pub = ControlPublisher(room, caller)
            transcript_sink = TranscriptPublisher(transcript_snapshots)
            inner_session: ReplySession
            if hours_session is not None:
                inner_session = hours_session
                if isinstance(suite, HoursAudio) and suite.gemini is not None:
                    inner_session = GeminiHours(
                        suite.gemini, hours_session, business_clock(workspace)
                    )
            elif isinstance(suite, MockVoiceSuite):
                inner_session = suite.conversation
            else:
                raise ValueError("Live recognition requires approved hours mode")
            tracked_chat = ReplySnapshotSession(inner_session, reply_snapshots)

            def handle_interrupt() -> None:
                segment = tracked_chat.invalidate_active()
                control_pub.send_interrupt(segment if segment >= 1 else None)

            def handle_turn_complete() -> None:
                on_answered()
                segment = tracked_chat.last_completed_segment
                control_pub.send_answered(segment if segment >= 1 else None)

            async def wait_for_mic() -> rtc.Track:
                return await microphone

            left_task = asyncio.create_task(left.wait())
            mic_task = asyncio.create_task(wait_for_mic())
            try:
                done, _ = await asyncio.wait(
                    {left_task, mic_task}, return_when=asyncio.FIRST_COMPLETED
                )
                if left_task in done and not mic_task.done():
                    mic_task.cancel()
                    return "hangup"
                track = await mic_task
                if not isinstance(track, (rtc.RemoteAudioTrack, rtc.LocalAudioTrack)):
                    return "error"
                intro = None
                if isinstance(suite, HoursAudio) and suite.bilingual:
                    select_language(suite.stt, track.name)
                    if greeting.strip():
                        intro = greeting
                        tracked_chat.reserve_intro_segment()

                dialogue_outcomes: list[SessionEnd] = []
                transcript_writer = asyncio.create_task(transcript_snapshots.run())
                reply_writer = asyncio.create_task(reply_snapshots.run())
                control_writer = asyncio.create_task(control_pub.run())
                dialogue_task = asyncio.create_task(
                    run_dialogue(
                        track,
                        suite.stt,
                        tracked_chat,
                        transcript_sink.emit,
                        lambda _: None,
                        speaker=suite.speaker,
                        intro=intro,
                        silence_seconds=silence_seconds,
                        on_interrupt=handle_interrupt,
                        on_turn_complete=handle_turn_complete,
                        on_end=dialogue_outcomes.append,
                    )
                )
                try:
                    finished, _ = await asyncio.wait(
                        {left_task, dialogue_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if dialogue_task in finished:
                        await dialogue_task
                        if (
                            dialogue_outcomes
                            and dialogue_outcomes[-1].reason == "silence"
                        ):
                            return "silence"
                        return "hangup"
                    dialogue_task.cancel()
                    try:
                        await dialogue_task
                    except asyncio.CancelledError:
                        current = asyncio.current_task()
                        if current is not None and current.cancelling():
                            raise
                    return "hangup"
                finally:
                    if not dialogue_task.done():
                        dialogue_task.cancel()
                        await asyncio.gather(dialogue_task, return_exceptions=True)
                    transcript_snapshots.close()
                    reply_snapshots.close()
                    control_pub.close()
                    await asyncio.gather(
                        transcript_writer,
                        reply_writer,
                        control_writer,
                        return_exceptions=True,
                    )
            finally:
                for pending in (left_task, mic_task):
                    if not pending.done():
                        pending.cancel()
                        await asyncio.gather(pending, return_exceptions=True)
    finally:
        room.off("track_subscribed", on_track)
        room.off("participant_disconnected", on_leave)
        room.off("disconnected", disconnected)
        microphone.cancel()


async def _unpublish_if_connected(room: rtc.Room, sid: str) -> None:
    if room.isconnected():
        await room.local_participant.unpublish_track(sid)


async def dialogue_job(ctx: agents.JobContext) -> None:
    await dialogue_entrypoint(ctx)


async def deepgram_job(ctx: agents.JobContext) -> None:
    await dialogue_entrypoint(
        ctx, dialogue_mode="hours", provider_factory=_deepgram_audio
    )


async def gemini_job(ctx: agents.JobContext) -> None:
    await dialogue_entrypoint(
        ctx, dialogue_mode="hours", provider_factory=_gemini_audio
    )


async def india_job(ctx: agents.JobContext) -> None:
    await dialogue_entrypoint(
        ctx, dialogue_mode="hours", provider_factory=_india_audio, silence_seconds=22.0
    )


def create_dialogue_server(
    url: str,
    key: str,
    secret: str,
    *,
    deepgram_stt: bool = False,
    gemini_hours: bool = False,
    bilingual: bool = False,
) -> agents.AgentServer:
    """Select one job entrypoint before LiveKit spawns its worker processes."""
    if bilingual and not gemini_hours:
        raise ValueError("--bilingual requires --gemini-hours and --deepgram-stt")
    if gemini_hours:
        if not deepgram_stt:
            raise ValueError("--gemini-hours requires --deepgram-stt")
        gemini_key()
        business_clock()
    if deepgram_stt:
        _deepgram_key()
        if _resolve_mode(None) != "hours":
            raise ValueError("Live recognition requires VOICE_MODE=hours")
    server = agents.AgentServer(
        ws_url=url,
        api_key=key,
        api_secret=secret,
        host="127.0.0.1",
        port=0,
        num_idle_processes=1,
        initialize_process_timeout=30.0,
        load_fnc=lambda worker: min(1.0, len(worker.active_jobs) / 3),
        load_threshold=1.0,
    )
    job = deepgram_job if deepgram_stt else dialogue_job
    if gemini_hours:
        job = india_job if bilingual else gemini_job
    server.rtc_session(agent_name=AGENT_NAME)(job)
    return server
