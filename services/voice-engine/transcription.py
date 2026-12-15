"""Per-microphone turn detection and streaming transcription."""

import asyncio
from collections.abc import AsyncIterable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field

import aiohttp
from livekit import rtc
from livekit.agents import APIConnectOptions, stt, vad
from livekit.plugins import deepgram, silero


@dataclass(frozen=True)
class Transcript:
    turn: int
    text: str = field(repr=False)
    final: bool


def recognizer(
    session: aiohttp.ClientSession,
    *,
    api_key: str,
    bilingual: bool = False,
    endpoint: str = "https://api.deepgram.com/v1/listen",
) -> deepgram.STT:
    """Construct only for an explicitly configured provider or local test double."""
    return deepgram.STT(
        api_key=api_key,
        http_session=session,
        base_url=endpoint,
        model="nova-3",
        language="multi" if bilingual else "en-US",
        language_hint=["hi", "en"] if bilingual else [],
        # This worker already ends the stream after 750 ms of silence. Avoid
        # finalizing fragments at the SDK's default 25 ms mid-word pause.
        endpointing_ms=400 if bilingual else 25,
        filler_words=not bilingual,
        interim_results=True,
        sample_rate=16000,
        mip_opt_out=True,
    )


def select_language(speech: deepgram.STT, track_name: str) -> None:
    """Apply only a supported preference before the first recognition stream."""
    language = {"voice-hi": "hi", "voice-en-IN": "en-IN"}.get(track_name)
    if language:
        speech.update_options(language=language, language_hint=[])


async def _read_results(
    stream: stt.RecognizeStream, turn: int, emit: Callable[[Transcript], None]
) -> None:
    async for result in stream:
        if (
            result.type
            not in (
                stt.SpeechEventType.INTERIM_TRANSCRIPT,
                stt.SpeechEventType.FINAL_TRANSCRIPT,
            )
            or not result.alternatives
        ):
            continue
        text = result.alternatives[0].text.strip()
        if text:
            emit(
                Transcript(
                    turn, text, result.type == stt.SpeechEventType.FINAL_TRANSCRIPT
                )
            )


async def transcribe(
    frames: AsyncIterable[rtc.AudioFrame],
    provider: deepgram.STT,
    emit: Callable[[Transcript], None],
    *,
    on_turn: Callable[[str], None] | None = None,
    on_speech: Callable[[bool], None] | None = None,
) -> None:
    """Consume mono 16 kHz frames. Finish each provider stream before the next turn."""
    detector = await asyncio.to_thread(silero.VAD.load, min_silence_duration=0.75)
    async with aclosing(detector.stream()) as activity:

        async def feed() -> None:
            async for frame in frames:
                if frame.sample_rate != 16000 or frame.num_channels != 1:
                    raise ValueError("Expected 16 kHz mono PCM")
                activity.push_frame(frame)
            activity.end_input()

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(feed())
            turn = 0
            segments: list[str] = []

            def receive(item: Transcript) -> None:
                emit(item)
                if on_turn and item.final:
                    segments.append(item.text)

            async for start in activity:
                if start.type != vad.VADEventType.START_OF_SPEECH:
                    continue
                turn += 1
                if on_speech:
                    on_speech(True)
                options = APIConnectOptions(max_retry=0)
                async with (
                    aclosing(provider.stream(conn_options=options)) as stream,
                    asyncio.TaskGroup() as readers,
                ):
                    reader = readers.create_task(_read_results(stream, turn, receive))
                    # The start event already contains the trigger frame and pre-roll.
                    for frame in start.frames:
                        stream.push_frame(frame)
                    async for event in activity:
                        if event.type == vad.VADEventType.END_OF_SPEECH:
                            break
                        if event.type == vad.VADEventType.INFERENCE_DONE:
                            for frame in event.frames:
                                stream.push_frame(frame)
                    stream.end_input()
                    async with asyncio.timeout(8):
                        await reader
                if segments and on_turn:
                    on_turn(" ".join(segments))
                    segments.clear()
                if on_speech:
                    on_speech(False)


async def transcribe_microphone(
    track: rtc.RemoteAudioTrack | rtc.LocalAudioTrack,
    provider: deepgram.STT,
    emit: Callable[[Transcript], None],
    *,
    on_turn: Callable[[str], None] | None = None,
    on_speech: Callable[[bool], None] | None = None,
) -> None:
    """Called with the authorized participant's microphone track by a room job."""
    async with aclosing(
        rtc.AudioStream(track, sample_rate=16000, num_channels=1)
    ) as audio:
        await transcribe(
            (event.frame async for event in audio),
            provider,
            emit,
            on_turn=on_turn,
            on_speech=on_speech,
        )
