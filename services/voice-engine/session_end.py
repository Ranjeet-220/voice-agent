"""Report a single, content-free result to the owner of a voice session."""

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from typing import Literal

import aiohttp
from livekit.agents import APIError
from replies import ReplyError
from synthesis import SpeechError

Reason = Literal["hangup", "silence", "time_limit", "provider_failure", "error"]


@dataclass(frozen=True, slots=True)
class SessionEnd:
    reason: Reason
    duration_ms: int


def _provider_failure(error: BaseException) -> bool:
    if isinstance(error, BaseExceptionGroup):
        return any(_provider_failure(child) for child in error.exceptions)
    return isinstance(
        error, (APIError, ReplyError, SpeechError, aiohttp.ClientError, TimeoutError)
    )


@asynccontextmanager
async def session_end(
    emit: Callable[[SessionEnd], None] | None,
) -> AsyncIterator[Callable[[Reason], None]]:
    """Wrap the owned task group so that its cleanup precedes the notification."""
    started = time.monotonic_ns()
    reason: Reason = "hangup"

    def finish(value: Reason) -> None:
        nonlocal reason
        reason = value

    failed = False
    try:
        yield finish
    except asyncio.CancelledError:
        failed = True
        reason = "hangup"
        raise
    except BaseException as exc:
        failed = True
        reason = "provider_failure" if _provider_failure(exc) else "error"
        raise
    finally:
        if emit is not None:
            event = SessionEnd(reason, (time.monotonic_ns() - started) // 1_000_000)
            if failed:
                # Never allow a failing session-end hook to mask an active error or cancellation.
                with suppress(Exception, asyncio.CancelledError):
                    emit(event)
            else:
                emit(event)
