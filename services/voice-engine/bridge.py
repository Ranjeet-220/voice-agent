"""Connect an authorized LiveKit room microphone to run_dialogue with mock providers."""

import asyncio
import importlib
import sys
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, aclosing
from pathlib import Path
from typing import Protocol, cast

from captions import ReplySnapshotSession, TopicSnapshots, TranscriptPublisher
from dialogue import run_dialogue
from livekit import agents, rtc
from mock_voice import MockVoiceSuite, open_mock_voice
from replies import ReplyError
from session_end import Reason, SessionEnd, session_end
from synthesis import RATE as SPEECH_RATE
from synthesis import SpeechError
from worker import AGENT_NAME, MIC

DEFAULT_SILENCE_SECONDS = 10.0


class AssistantSnapshot(Protocol):
    @property
    def version(self) -> int: ...

    @property
    def greeting(self) -> str: ...

    @property
    def instructions(self) -> str: ...


AssistantLookup = Callable[[str, str, str], AssistantSnapshot]
ProviderFactory = Callable[
    [AsyncExitStack, rtc.AudioSource, str], Awaitable[MockVoiceSuite]
]


def default_room_lookup(workspace: str, room: str, caller: str) -> AssistantSnapshot:
    """Import and invoke the server-side room_assistant lookup from services/api."""
    api_dir = str(Path(__file__).resolve().parents[1] / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    assistant_module = importlib.import_module("assistant")
    lookup = cast(AssistantLookup, assistant_module.room_assistant)
    return lookup(workspace, room, caller)


async def _default_providers(
    stack: AsyncExitStack, source: rtc.AudioSource, instructions: str
) -> MockVoiceSuite:
    return await open_mock_voice(stack, source, instructions=instructions)


async def dialogue_entrypoint(
    ctx: agents.JobContext,
    *,
    workspace: str = "demo",
    lookup: AssistantLookup | None = None,
    silence_seconds: float = DEFAULT_SILENCE_SECONDS,
    provider_factory: ProviderFactory | None = None,
    on_session_end: Callable[[SessionEnd], None] | None = None,
) -> None:
    try:
        await _run_voice_job(
            ctx,
            workspace=workspace,
            lookup=lookup,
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


async def _run_voice_job(
    ctx: agents.JobContext,
    *,
    workspace: str,
    lookup: AssistantLookup | None,
    silence_seconds: float,
    provider_factory: ProviderFactory | None,
    on_session_end: Callable[[SessionEnd], None] | None,
) -> None:
    def shutdown(event: SessionEnd) -> None:
        if on_session_end is not None:
            on_session_end(event)
        ctx.shutdown(reason=f"{event.reason} duration_ms={event.duration_ms}")

    async with session_end(shutdown) as finish:
        caller = ctx.job.metadata
        room_name = ctx.job.room.name or ctx.room.name
        if not caller or not room_name:
            finish("error")
            return
        resolve = lookup or default_room_lookup
        try:
            snapshot = resolve(workspace, room_name, caller)
        except PermissionError:
            finish("error")
            return
        deadline = asyncio.timeout(30)
        try:
            async with deadline:
                reason = await _run_voice_room(
                    ctx,
                    caller=caller,
                    instructions=snapshot.instructions,
                    silence_seconds=silence_seconds,
                    provider_factory=provider_factory or _default_providers,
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
    silence_seconds: float,
    provider_factory: ProviderFactory,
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
            transcript_sink = TranscriptPublisher(transcript_snapshots)
            tracked_chat = ReplySnapshotSession(suite.conversation, reply_snapshots)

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

                dialogue_outcomes: list[SessionEnd] = []
                transcript_writer = asyncio.create_task(transcript_snapshots.run())
                reply_writer = asyncio.create_task(reply_snapshots.run())
                dialogue_task = asyncio.create_task(
                    run_dialogue(
                        track,
                        suite.stt,
                        tracked_chat,
                        transcript_sink.emit,
                        lambda _: None,
                        speaker=suite.speaker,
                        silence_seconds=silence_seconds,
                        on_interrupt=tracked_chat.invalidate_active,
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
                    await asyncio.gather(
                        transcript_writer, reply_writer, return_exceptions=True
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


def create_dialogue_server(
    url: str,
    key: str,
    secret: str,
) -> agents.AgentServer:
    """Register the mock voice dialogue worker under local-tone (do not run with local_demo.py)."""
    server = agents.AgentServer(
        ws_url=url,
        api_key=key,
        api_secret=secret,
        host="127.0.0.1",
        port=0,
        num_idle_processes=1,
        load_fnc=lambda worker: min(1.0, len(worker.active_jobs) / 3),
        load_threshold=1.0,
    )
    server.rtc_session(agent_name=AGENT_NAME)(dialogue_job)
    return server
