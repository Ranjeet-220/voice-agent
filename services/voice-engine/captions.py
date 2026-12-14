"""Deliver a demo transcript to the authorized microphone owner."""

import asyncio
import json
from contextlib import AsyncExitStack

from demo_speech import DemoSpeech
from livekit import rtc
from transcription import Transcript, transcribe_microphone


async def publish_captions(
    room: rtc.Room, caller: str, microphone: asyncio.Future[rtc.Track]
) -> None:
    track = await microphone
    if not isinstance(track, rtc.RemoteAudioTrack):
        return
    async with AsyncExitStack() as stack:
        provider = await DemoSpeech().open(stack)
        queue: asyncio.Queue[Transcript | None] = asyncio.Queue(maxsize=32)

        async def produce() -> None:
            await transcribe_microphone(track, provider, queue.put_nowait)
            await queue.put(None)

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(produce())
            segment = 1
            revision = 0
            while (item := await queue.get()) is not None:
                revision += 1
                packet = json.dumps(
                    {
                        "segment": segment,
                        "revision": revision,
                        "text": item.text,
                        "final": item.final,
                    }
                )
                await room.local_participant.publish_data(
                    packet,
                    reliable=True,
                    destination_identities=[caller],
                    topic="demo.transcript.v1",
                )
                if item.final:
                    segment += 1
