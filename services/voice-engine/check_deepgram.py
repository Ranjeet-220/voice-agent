"""Optional billable smoke check. Feed only the synthetic Sunday clip on stdin."""

import argparse
import asyncio
import base64
import logging
import sys
from contextlib import AsyncExitStack, aclosing

from bridge import _deepgram_audio
from business_hours import ApprovedHours, AssistantVersion, HoursConversation
from livekit import rtc
from livekit.agents import APIConnectionError, APIConnectOptions, APIStatusError
from synthesis import RATE
from transcription import Transcript, _read_results


async def check(pcm: bytes) -> None:
    if not pcm or len(pcm) % 2 or len(pcm) > 5 * RATE * 2:
        raise ValueError("Expected up to five seconds of mono 16 kHz PCM")
    results: list[Transcript] = []
    async with asyncio.timeout(20), AsyncExitStack() as stack:
        source = await stack.enter_async_context(aclosing(rtc.AudioSource(RATE, 1)))
        audio = await _deepgram_audio(stack, source, "")
        # A single stream with no retries, independent of how Silero splits speech.
        stream = audio.stt.stream(conn_options=APIConnectOptions(max_retry=0))
        async with aclosing(stream):
            # Queue the bounded clip before yielding. The SDK chunks it for the
            # socket. Reading immediately preserves errors from an early rejection.
            stream.push_frame(rtc.AudioFrame(pcm, RATE, 1, len(pcm) // 2))
            stream.end_input()
            await _read_results(stream, 1, results.append)
    question = " ".join(item.text for item in results if item.final)
    scope = AssistantVersion("synthetic", "reception", "1")
    hours = HoursConversation(scope, ApprovedHours(scope, {"sunday": None}))
    answer: list[str] = []
    await hours.reply(question, answer.append)
    if "sunday" not in question.casefold() or answer != ["We're closed on Sunday."]:
        raise ValueError("Unexpected recognition result")


def failure_summary(error: Exception) -> str:
    """Only report allowlisted diagnostics. Provider messages can contain private data."""
    if isinstance(error, APIStatusError):
        hint = {
            400: "Check the recognition parameters.",
            401: "Authentication failed. Check the replacement key.",
            402: "Check project billing and available credits.",
            403: "Check the project's access and permissions.",
            429: "The service reported a rate or concurrency limit.",
        }.get(error.status_code, "The service rejected the connection.")
        return f"HTTP {error.status_code}. {hint}"
    if isinstance(error, TimeoutError):
        return "Recognition timed out."
    if isinstance(error, APIConnectionError):
        return "The speech connection failed or closed unexpectedly."
    if isinstance(error, ValueError):
        return "Check the key format, synthetic clip and expected Sunday result."
    return type(error).__name__


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument(
        "--live",
        required=True,
        action="store_true",
        help="Send one synthetic clip to Deepgram. Charges may apply.",
    )
    parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(
            check(base64.b64decode(sys.stdin.buffer.read().strip(), validate=True))
        )
    except Exception as error:  # noqa: BLE001 - never print SDK details or transcripts
        sys.exit(f"Deepgram check failed: {failure_summary(error)} No automatic retry.")
    print(
        "Deepgram recognized the synthetic Sunday question and the hours check passed."
    )
