"""Streaming replies for one authorized room, with no shared conversation state."""

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from typing import cast

import aiohttp
import httpx2
from google.genai import errors, types
from google.genai.client import AsyncClient

MODEL = "gemini-3.8-flash"
MAX_PAIRS = 8


class ReplyError(Exception):
    """A reply failed or ended without a complete answer."""


class Conversation:
    """Create once per authorized session. The caller owns the SDK client."""

    def __init__(self, client: AsyncClient, *, instructions: str) -> None:
        self._client = client
        self._config = types.GenerateContentConfig(
            system_instruction=(
                "You are a business receptionist. Use only the approved facts below. "
                "If information is missing, ask a short clarifying question. "
                "Reply briefly in plain conversational language.\n" + instructions
            ),
            max_output_tokens=512,
            candidate_count=1,
        )
        self._history: list[types.Content] = []
        self._lock = asyncio.Lock()

    async def reply(self, question: str, emit: Callable[[str], None]) -> None:
        """Stream visible text, committing a pair only on normal completion."""
        if not question.strip():
            raise ValueError("Expected a completed caller turn")
        async with self._lock:
            user = types.Content(role="user", parts=[types.Part(text=question.strip())])
            answer: list[types.Part] = []
            complete = False
            visible = False
            try:
                async with asyncio.timeout(20):
                    chunks = await self._client.models.generate_content_stream(
                        model=MODEL,
                        contents=[*self._history, user],
                        config=self._config,
                    )
                    async with aclosing(
                        cast(
                            AsyncGenerator[types.GenerateContentResponse, None], chunks
                        )
                    ):
                        async for chunk in chunks:
                            if not chunk.candidates:
                                if (
                                    chunk.prompt_feedback
                                    and chunk.prompt_feedback.block_reason
                                ):
                                    raise ReplyError("Blocked response")
                                continue
                            candidate = chunk.candidates[0]
                            if candidate.finish_reason:
                                if candidate.finish_reason != types.FinishReason.STOP:
                                    raise ReplyError("Incomplete response")
                                complete = True
                            for part in (
                                candidate.content.parts if candidate.content else None
                            ) or []:
                                if part.thought:
                                    continue
                                if part.text or part.thought_signature:
                                    answer.append(part)
                                if part.text:
                                    emit(part.text)
                                    visible = visible or bool(part.text.strip())
            except (
                errors.APIError,
                httpx2.HTTPError,
                aiohttp.ClientError,
                TimeoutError,
                ValueError,
            ):
                # SDK exception bodies can contain request or response content.
                raise ReplyError("Reply stream failed") from None
            if not complete or not visible:
                raise ReplyError("No complete reply")
            self._history.extend((user, types.Content(role="model", parts=answer)))
            self._history = self._history[-2 * MAX_PAIRS :]
