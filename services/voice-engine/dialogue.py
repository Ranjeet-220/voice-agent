"""Bridge one authorized microphone to its own reply session."""

import asyncio
from collections.abc import Callable

from livekit import rtc
from livekit.plugins import deepgram
from replies import Conversation
from transcription import Transcript, transcribe_microphone


async def run_dialogue(
    track: rtc.RemoteAudioTrack | rtc.LocalAudioTrack,
    speech: deepgram.STT,
    conversation: Conversation,
    on_transcript: Callable[[Transcript], None],
    on_reply: Callable[[str], None],
) -> None:
    """Keep listening during generation. Cancel both tasks together on hangup."""
    turns: asyncio.Queue[str | None] = asyncio.Queue(maxsize=8)

    async def listen() -> None:
        await transcribe_microphone(
            track, speech, on_transcript, on_turn=turns.put_nowait
        )
        await turns.put(None)

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(listen())
        while (question := await turns.get()) is not None:
            await conversation.reply(question, on_reply)
