"""One-shot simulated agent for an isolated, empty loopback LiveKit server."""

import asyncio
import math
import os
import struct
from contextlib import aclosing
from datetime import timedelta

from livekit import api, rtc

URL = "ws://127.0.0.1:7880"


async def new_room() -> str:
    async with api.LiveKitAPI(URL) as client:
        request = api.ListRoomsRequest()
        if (await client.room.list_rooms(request)).rooms:
            raise RuntimeError("Use an empty, dedicated local LiveKit server")
        print("Waiting for the browser", flush=True)
        while True:
            rooms = (await client.room.list_rooms(request)).rooms
            if rooms:
                if len(rooms) != 1 or not rooms[0].name.startswith("demo-"):
                    raise RuntimeError("Expected one fresh demo room")
                return rooms[0].name
            await asyncio.sleep(0.1)


async def main() -> None:
    name = await new_room()
    token = (
        api.AccessToken(os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"])
        .with_identity("synthetic-agent")
        .with_kind("agent")
        .with_ttl(timedelta(seconds=30))
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=name,
                agent=True,
                can_subscribe=False,
                can_publish_data=False,
            )
        )
        .to_jwt()
    )
    room = rtc.Room()
    try:
        await room.connect(URL, token, options=rtc.RoomOptions(auto_subscribe=False))
        async with aclosing(rtc.AudioSource(48000, 1)) as source:
            track = rtc.LocalAudioTrack.create_audio_track("two-tones", source)
            publication = await room.local_participant.publish_track(track)
            for frequency, frames in [(0, 65), (600, 55), (0, 60), (1000, 55), (0, 60)]:
                samples = (
                    round(6000 * math.sin(math.tau * frequency * i / 48000))
                    for i in range(960)
                )
                frame = rtc.AudioFrame(struct.pack("<960h", *samples), 48000, 1, 960)
                for _ in range(frames):
                    await source.capture_frame(frame)
            await source.wait_for_playout()
            await room.local_participant.unpublish_track(publication.sid)
    finally:
        await room.disconnect()
        # Give native LiveKit callbacks time to finish before Python exits.
        await asyncio.sleep(0.5)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), timeout=90))
