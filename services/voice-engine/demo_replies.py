"""Exercise the Google SDK in memory, without a key or network access."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack

import httpx2
from google import genai
from google.genai import types
from google.genai.client import AsyncClient
from replies import MODEL


class ResponseStream(httpx2.AsyncByteStream):
    def __init__(self, answer: str, gate: asyncio.Event, finish: str | None) -> None:
        self.answer = answer
        self.gate = gate
        self.finish = finish

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for i, text in enumerate(("private", "We ", self.answer)):
            if i == 2:
                await self.gate.wait()
            part = {"text": text, "thought": i == 0}
            candidate: dict[str, object] = {
                "content": {"role": "model", "parts": [part]}
            }
            if i == 2 and self.finish:
                candidate["finishReason"] = self.finish
            payload = json.dumps({"candidates": [candidate]})
            yield f"data: {payload}\n\n".encode()


class DemoReplies:
    """A session-local simulator for testing the SDK without a remote endpoint."""

    def __init__(self) -> None:
        self.gate = asyncio.Event()
        self.gate.set()
        self.finish: str | None = "STOP"
        self.histories: list[list[str]] = []
        self.fail_request = False

    async def open(self, stack: AsyncExitStack) -> AsyncClient:
        transport = httpx2.MockTransport(self.respond)
        http = await stack.enter_async_context(httpx2.AsyncClient(transport=transport))
        sdk = genai.Client(
            api_key="offline",
            enterprise=False,
            http_options=types.HttpOptions(
                base_url="https://gemini.invalid",
                httpx_async_client=http,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        stack.callback(sdk.close)
        return await stack.enter_async_context(sdk.aio)

    async def respond(self, request: httpx2.Request) -> httpx2.Response:
        if not request.url.path.endswith(f"/{MODEL}:streamGenerateContent"):
            return httpx2.Response(404)
        if self.fail_request:
            return httpx2.Response(
                403, json={"error": {"message": "private provider detail"}}
            )
        body = json.loads(request.content)
        contents = body["contents"]
        history = [
            "".join(p.get("text", "") for p in item["parts"]) for item in contents
        ]
        self.histories.append(history)
        answer = "need a day and a question."
        if history[-1] == "When do you open on Sunday?":
            answer = "open at eleven."
        if history[-1] == "When do you open Saturday?":
            answer = "open at nine."
        if history[-3:] == [
            "When do you open Saturday?",
            "We open at nine.",
            "And Sunday?",
        ]:
            answer = "open at eleven."
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=ResponseStream(answer, self.gate, self.finish),
        )
