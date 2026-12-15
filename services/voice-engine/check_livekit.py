"""Run a synthetic microphone through a dedicated local LiveKit server."""

import asyncio
import itertools
import os
from contextlib import aclosing
from datetime import timedelta
from uuid import uuid4

from livekit import api, rtc
from livekit.protocol.agent_dispatch import RoomAgentDispatch
from livekit.protocol.room import ListParticipantsRequest, RoomConfiguration
from worker import AGENT_NAME, MIC, RATE, create_server, tone_frame

URL = "ws://127.0.0.1:7880"


def caller_token(key: str, secret: str, room: str) -> str:
    caller = "synthetic-caller"
    dispatch = RoomAgentDispatch(agent_name=AGENT_NAME, metadata=caller)
    return (
        api.AccessToken(key, secret)
        .with_identity(caller)
        .with_ttl(timedelta(minutes=1))
        .with_grants(api.VideoGrants(room_join=True, room=room, can_publish_data=False))
        .with_room_config(RoomConfiguration(agents=[dispatch]))
        .to_jwt()
    )


async def check_audio(token: str) -> None:
    room = rtc.Room()
    joined = asyncio.Event()
    room.on("participant_connected", lambda *_: joined.set())
    try:
        await room.connect(URL, token)
        if not room.remote_participants:
            await joined.wait()
        worker = next(iter(room.remote_participants.values()))
        async with (
            aclosing(
                rtc.AudioStream.from_participant(
                    participant=worker,
                    track_source=MIC,
                    sample_rate=RATE,
                    frame_size_ms=20,
                )
            ) as stream,
            aclosing(rtc.AudioSource(RATE, 1)) as source,
        ):
            track = rtc.LocalAudioTrack.create_audio_track("synthetic", source)
            await room.local_participant.publish_track(
                track, rtc.TrackPublishOptions(source=MIC)
            )
            for _ in range(40):
                await source.capture_frame(tone_frame(400))
            await source.wait_for_playout()
            matches = 0
            async for event in stream:
                samples = event.frame.data
                crossings = sum(a <= 0 < b for a, b in itertools.pairwise(samples))
                if max(samples) > 500 and 19 <= crossings <= 21:
                    matches += 1
                    if matches == 5:
                        return
            raise RuntimeError("Stream ended before the 1 kHz response")
    finally:
        await room.disconnect()


async def main() -> None:
    key, secret = os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"]
    server = create_server(URL, key, secret)
    ready = asyncio.Event()
    server.on("worker_registered", lambda *_: ready.set())
    task = asyncio.create_task(server.run(devmode=True))
    try:
        async with asyncio.timeout(45):
            await ready.wait()
            print("Worker registered", flush=True)
            name = f"d1-{uuid4().hex}"
            await check_audio(caller_token(key, secret, name))
            print("Received 1 kHz tone and disconnected caller", flush=True)
            while server.active_jobs:
                await asyncio.sleep(0.1)
            async with api.LiveKitAPI(URL, key, secret) as client:
                result = await client.room.list_participants(
                    ListParticipantsRequest(room=name)
                )
                if result.participants:
                    raise RuntimeError("Participant remained after hangup")
            print("Worker job released and room empty")
    finally:
        await server.aclose()
        await task


if __name__ == "__main__":
    asyncio.run(main())
