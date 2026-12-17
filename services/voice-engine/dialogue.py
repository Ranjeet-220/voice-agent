"""Bridge one authorized microphone to its own reply session."""

import asyncio
import logging
from collections.abc import Callable
from typing import Protocol

from livekit import rtc
from livekit.plugins import deepgram
from session_end import SessionEnd, session_end
from synthesis import Speaker, SpeechError
from transcription import Transcript, transcribe_microphone


class ReplySession(Protocol):
    async def reply(self, question: str, emit: Callable[[str], None]) -> None: ...


async def answer_turn(
    question: str,
    conversation: ReplySession,
    on_reply: Callable[[str], None],
    speaker: Speaker | None = None,
) -> None:
    """Display text immediately, but speak only a successfully completed reply."""
    pieces: list[str] = []
    owner = asyncio.current_task()

    def check_active() -> None:
        if owner is not None and owner.cancelling():
            raise asyncio.CancelledError

    def emit(piece: str) -> None:
        check_active()
        on_reply(piece)
        if speaker is not None:
            pieces.append(piece)

    await conversation.reply(question, emit)
    check_active()
    if speaker is not None:
        await speaker.speak("".join(pieces))


async def run_dialogue(
    track: rtc.RemoteAudioTrack | rtc.LocalAudioTrack,
    speech: deepgram.STT,
    conversation: ReplySession,
    on_transcript: Callable[[Transcript], None],
    on_reply: Callable[[str], None],
    *,
    speaker: Speaker | None = None,
    silence_seconds: float = 30.0,
    intro: str | None = None,
    on_interrupt: Callable[[], None] | None = None,
    on_turn_complete: Callable[[], None] | None = None,
    on_end: Callable[[SessionEnd], None] | None = None,
) -> None:
    """Interrupt at speech onset. Count silence only while waiting for a caller."""
    if silence_seconds <= 0:
        raise ValueError("Silence timeout must be positive")
    loop = asyncio.get_running_loop()
    ended = asyncio.Event()
    idle: asyncio.TimerHandle | None = None
    response: asyncio.Task[None] | None = None
    speaking = False

    def update_idle() -> None:
        nonlocal idle
        if idle is not None:
            idle.cancel()
            idle = None
        if not speaking and response is None and not ended.is_set():
            idle = loop.call_later(silence_seconds, ended.set)

    def interrupt_response(*, notify: bool = True) -> None:
        if response is None or response.done() or response.cancelling():
            return
        response.cancel()
        if notify and on_interrupt is not None:
            on_interrupt()

    def activity(active: bool) -> None:
        nonlocal speaking
        speaking = active
        if active:
            interrupt_response()
        update_idle()

    def finished(task: asyncio.Task[None], *, answered: bool = True) -> None:
        nonlocal response
        if response is task:
            response = None
            update_idle()
        if (
            answered
            and not task.cancelled()
            and task.exception() is None
            and on_turn_complete is not None
        ):
            on_turn_complete()

    async with session_end(on_end) as finish, asyncio.TaskGroup() as tasks:

        def answer(question: str) -> None:
            nonlocal response
            if ended.is_set():
                return
            interrupt_response()
            response = tasks.create_task(
                answer_turn(question, conversation, on_reply, speaker)
            )
            response.add_done_callback(finished)
            update_idle()

        listener = tasks.create_task(
            transcribe_microphone(
                track,
                speech,
                on_transcript,
                on_turn=answer,
                on_speech=activity,
            )
        )
        listener.add_done_callback(lambda _: ended.set())
        if intro is not None and speaker is not None:

            async def greet(text: str, voice: Speaker) -> None:
                try:
                    await voice.speak(text)
                except SpeechError:
                    # A missed greeting must not prevent the caller asking a question.
                    logging.getLogger(__name__).warning(
                        "Could not play assistant greeting"
                    )

            response = tasks.create_task(greet(intro, speaker))
            response.add_done_callback(lambda task: finished(task, answered=False))
        update_idle()
        try:
            await ended.wait()
            if not listener.done():
                finish("silence")
        finally:
            ended.set()
            update_idle()
            listener.cancel()
            interrupt_response(notify=False)
