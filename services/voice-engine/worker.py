"""One explicitly dispatched test worker per isolated local room."""

import asyncio
import math
import struct
from contextlib import aclosing

from captions import publish_captions
from livekit import agents, rtc

AGENT_NAME = "local-tone"
MIC = rtc.TrackSource.SOURCE_MICROPHONE
RATE = 48000
SAMPLES = RATE // 50


def tone_frame(hz: int) -> rtc.AudioFrame:
    samples = (round(6000 * math.sin(math.tau * hz * i / RATE)) for i in range(SAMPLES))
    return rtc.AudioFrame(struct.pack(f"<{SAMPLES}h", *samples), RATE, 1, SAMPLES)


async def respond(room: rtc.Room, microphone: asyncio.Future[rtc.Track]) -> None:
    async with aclosing(rtc.AudioStream(await microphone, capacity=1)) as stream:
        async for event in stream:
            if event.frame.samples_per_channel:
                break
        else:
            return

    async with aclosing(rtc.AudioSource(RATE, 1)) as source:
        track = rtc.LocalAudioTrack.create_audio_track("test-tone", source)
        publication = await room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=MIC)
        )
        try:
            frame = tone_frame(1000)
            for _ in range(50):
                await source.capture_frame(frame)
            await source.wait_for_playout()
        finally:
            if room.isconnected():
                await room.local_participant.unpublish_track(publication.sid)


async def entrypoint(ctx: agents.JobContext, *, captions: bool = False) -> None:
    room = ctx.room
    left = asyncio.Event()
    microphone: asyncio.Future[rtc.Track] = asyncio.get_running_loop().create_future()

    def on_track(
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ) -> None:
        if (
            participant.identity == ctx.job.metadata
            and publication.source == MIC
            and track.kind == rtc.TrackKind.KIND_AUDIO
            and not microphone.done()
        ):
            microphone.set_result(track)

    def on_leave(participant: rtc.RemoteParticipant) -> None:
        if participant.identity == ctx.job.metadata:
            left.set()

    room.on("track_subscribed", on_track)
    room.on("participant_disconnected", on_leave)
    room.on("disconnected", lambda *_: left.set())
    try:
        if not ctx.job.metadata:
            return
        await ctx.connect(auto_subscribe=agents.AutoSubscribe.AUDIO_ONLY)
        async with asyncio.timeout(30):
            async with asyncio.TaskGroup() as tasks:
                response = tasks.create_task(respond(room, microphone))
                if captions:
                    delivery = tasks.create_task(
                        publish_captions(room, ctx.job.metadata, microphone)
                    )
                await left.wait()
                response.cancel()
                if captions:
                    delivery.cancel()
    finally:
        # LiveKit disconnects the job room as part of shutdown.
        ctx.shutdown()


async def demo_entrypoint(ctx: agents.JobContext) -> None:
    await entrypoint(ctx, captions=True)


def create_server(
    url: str, key: str, secret: str, *, captions: bool = False
) -> agents.AgentServer:
    server = agents.AgentServer(
        ws_url=url,
        api_key=key,
        api_secret=secret,
        host="127.0.0.1",
        port=0,
        num_idle_processes=1,
        # Windows CPU spikes during local browser builds need not block a second room.
        load_fnc=lambda worker: min(1.0, len(worker.active_jobs) / 3),
        load_threshold=1.0,
    )
    server.rtc_session(agent_name=AGENT_NAME)(
        demo_entrypoint if captions else entrypoint
    )
    return server
