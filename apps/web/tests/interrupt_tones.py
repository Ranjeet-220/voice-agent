"""Two-session simulated agent for interruption, stale-audio suppression, and reconnect."""

import asyncio
import json
import math
import os
import struct
from contextlib import aclosing
from datetime import timedelta

from livekit import api, rtc

URL = "ws://127.0.0.1:7880"


async def next_room(seen: set[str]) -> str:
    async with api.LiveKitAPI(URL) as client:
        request = api.ListRoomsRequest()
        if not seen and (await client.room.list_rooms(request)).rooms:
            raise RuntimeError("Use an empty, dedicated local LiveKit server")
        print("Waiting for the browser", flush=True)
        while True:
            rooms = (await client.room.list_rooms(request)).rooms
            fresh = [
                room.name
                for room in rooms
                if room.name.startswith("demo-") and room.name not in seen
            ]
            if fresh:
                seen.add(fresh[0])
                return fresh[0]
            await asyncio.sleep(0.1)


async def send_tone(source: rtc.AudioSource, frequency: int, frames: int) -> None:
    samples = (
        round(6000 * math.sin(math.tau * frequency * i / 48000)) for i in range(960)
    )
    frame = rtc.AudioFrame(struct.pack("<960h", *samples), 48000, 1, 960)
    for _ in range(frames):
        await source.capture_frame(frame)


async def send_json(room: rtc.Room, topic: str, payload: dict[str, object]) -> None:
    await room.local_participant.publish_data(
        json.dumps(payload),
        reliable=True,
        topic=topic,
    )


async def connect_agent(room_name: str) -> rtc.Room:
    token = (
        api.AccessToken(os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"])
        .with_identity("synthetic-agent")
        .with_kind("agent")
        .with_ttl(timedelta(seconds=45))
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room_name,
                agent=True,
                can_subscribe=False,
                can_publish_data=True,
            )
        )
        .to_jwt()
    )
    room = rtc.Room()
    joined = asyncio.Event()
    room.on("participant_connected", lambda *_: joined.set())
    await room.connect(URL, token, options=rtc.RoomOptions(auto_subscribe=False))
    if not room.remote_participants:
        await joined.wait()
    return room


async def wait_for_browser_exit(room: rtc.Room) -> None:
    # Keep the agent connected until Reset or Stop ends the browser session.
    left = asyncio.Event()
    room.on("participant_disconnected", lambda *_: left.set())
    if room.remote_participants:
        await asyncio.wait_for(left.wait(), timeout=15)


async def run_first_session(room_name: str) -> None:
    room = await connect_agent(room_name)
    try:
        async with aclosing(rtc.AudioSource(48000, 1)) as source:
            track = rtc.LocalAudioTrack.create_audio_track("reply-audio", source)
            publication = await room.local_participant.publish_track(track)
            await send_tone(source, 0, 100)
            await send_json(
                room,
                "demo.reply.v1",
                {
                    "segment": 1,
                    "revision": 1,
                    "text": "We open at nine on Saturday.",
                    "final": False,
                },
            )
            await send_tone(source, 600, 75)
            await source.wait_for_playout()
            await send_json(room, "demo.control.v1", {"type": "interrupt"})
            # Delayed packets from the cancelled segment with higher revisions or stale resume must be ignored.
            await send_json(
                room,
                "demo.reply.v1",
                {
                    "segment": 1,
                    "revision": 99,
                    "text": "Stale Saturday retry.",
                    "final": True,
                },
            )
            await send_json(room, "demo.control.v1", {"type": "resume", "segment": 1})
            # Stale frames sent after interruption must remain silenced in the browser.
            await send_tone(source, 600, 45)
            await send_tone(source, 0, 60)
            await source.wait_for_playout()
            await send_json(
                room,
                "demo.reply.v1",
                {
                    "segment": 2,
                    "revision": 100,
                    "text": "We open at eleven",
                    "final": False,
                },
            )
            # A delayed duplicate for turn 1 must leave the new draft and audio intact.
            await send_json(
                room, "demo.control.v1", {"type": "interrupt", "segment": 1}
            )
            await send_json(
                room,
                "demo.reply.v1",
                {
                    "segment": 2,
                    "revision": 101,
                    "text": "We open at eleven on Sunday.",
                    "final": True,
                },
            )
            await asyncio.sleep(0.2)
            await send_tone(source, 1000, 120)
            await send_tone(source, 0, 50)
            await source.wait_for_playout()
            await wait_for_browser_exit(room)
            await room.local_participant.unpublish_track(publication.sid)
    finally:
        await room.disconnect()


async def run_second_session(room_name: str) -> None:
    room = await connect_agent(room_name)
    try:
        async with aclosing(rtc.AudioSource(48000, 1)) as source:
            track = rtc.LocalAudioTrack.create_audio_track("reply-audio", source)
            publication = await room.local_participant.publish_track(track)
            await send_tone(source, 0, 100)
            # Interruption before the first reply packet must suppress late segment-1 text and stale resume.
            await send_json(
                room, "demo.control.v1", {"type": "interrupt", "segment": 1}
            )
            await send_json(
                room,
                "demo.reply.v1",
                {
                    "segment": 1,
                    "revision": 50,
                    "text": "Pre-reply cancelled text.",
                    "final": True,
                },
            )
            await send_json(room, "demo.control.v1", {"type": "resume", "segment": 1})
            await send_json(
                room,
                "demo.reply.v1",
                {
                    "segment": 2,
                    "revision": 51,
                    "text": "Second cancelled draft.",
                    "final": False,
                },
            )
            await send_json(
                room, "demo.control.v1", {"type": "interrupt", "segment": 2}
            )
            await send_json(
                room, "demo.control.v1", {"type": "interrupt", "segment": 2}
            )
            await send_json(
                room,
                "demo.reply.v1",
                {
                    "segment": 2,
                    "revision": 52,
                    "text": "Second cancelled reply.",
                    "final": True,
                },
            )
            await send_json(
                room,
                "demo.reply.v1",
                {
                    "segment": 3,
                    "revision": 53,
                    "text": "Fresh session ready.",
                    "final": True,
                },
            )
            await asyncio.sleep(0.8)
            await send_tone(source, 800, 90)
            await send_tone(source, 0, 40)
            await source.wait_for_playout()
            await wait_for_browser_exit(room)
            await room.local_participant.unpublish_track(publication.sid)
    finally:
        await room.disconnect()


async def main() -> None:
    seen: set[str] = set()
    await run_first_session(await next_room(seen))
    await run_second_session(await next_room(seen))
    # Give native LiveKit callbacks time to finish before Python exits.
    await asyncio.sleep(0.5)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), timeout=120))
