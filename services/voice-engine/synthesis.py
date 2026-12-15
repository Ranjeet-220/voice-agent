"""Stream one completed reply into a session-owned LiveKit audio source."""

import asyncio
import re

import aiohttp
from livekit import rtc

ENDPOINT = "https://api.deepgram.com/v1/speak"
FLUX_ENDPOINT = "https://api.deepgram.com/v2/speak"
RATE = 16000
BLOCK = RATE // 100 * 2  # 10 ms of signed 16-bit mono PCM


class SpeechError(Exception):
    """The provider did not deliver a usable reply."""


class Speaker:
    """Use one speaker per authorized dialogue. The caller owns both resources."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        source: rtc.AudioSource,
        *,
        api_key: str,
        endpoint: str | None = None,
        bilingual: bool = False,
    ) -> None:
        if (
            not api_key.strip()
            or source.sample_rate != RATE
            or source.num_channels != 1
            or (endpoint is not None and not endpoint.strip())
        ):
            raise ValueError("Expected a speech credential and 16 kHz mono source")
        self._session = session
        self._source = source
        self._key = api_key
        self._endpoint = endpoint
        self._bilingual = bilingual
        self._lock = asyncio.Lock()

    async def speak(self, text: str) -> None:
        if not text.strip():
            raise ValueError("Expected a completed reply")
        async with self._lock:
            try:
                async with asyncio.timeout(45):
                    await self._stream(text)
                    await self._source.wait_for_playout()
            except asyncio.CancelledError:
                self._source.clear_queue()
                raise
            except (aiohttp.ClientError, TimeoutError, SpeechError, ValueError):
                self._source.clear_queue()
                # Never expose provider error bodies, headers or input text.
                raise SpeechError("Speech stream failed") from None

    async def _stream(self, text: str) -> None:
        endpoint = self._endpoint or (FLUX_ENDPOINT if self._bilingual else ENDPOINT)
        model = "aura-2-thalia-en"
        if self._bilingual:
            model = "flux-anjali-hi" if re.search("[अ-ह]", text) else "flux-priya-en"
        async with self._session.post(
            endpoint,
            headers={"Authorization": f"Token {self._key}"},
            params={
                "model": model,
                "encoding": "linear16",
                "container": "none",
                "sample_rate": str(RATE),
                "mip_opt_out": "true",
            },
            json={"text": text},
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(sock_connect=5, sock_read=10),
        ) as response:
            media = response.headers.get("Content-Type", "").lower().replace(" ", "")
            if response.status != 200 or media != f"audio/l16;rate={RATE}":
                raise SpeechError()
            # Network chunks may split a sample. Buffer at most 100 ms here.
            started = False
            while True:
                try:
                    data = await response.content.readexactly(10 * BLOCK)
                except asyncio.IncompleteReadError as end:
                    data = end.partial
                    if len(data) % 2 or (not data and not started):
                        raise SpeechError() from None
                    if data:
                        await self._capture(data + bytes(-len(data) % BLOCK))
                    return
                await self._capture(data)
                started = True

    async def _capture(self, data: bytes) -> None:
        # A transport can still yield buffered data during cancellation.
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise asyncio.CancelledError
        await self._source.capture_frame(rtc.AudioFrame(data, RATE, 1, len(data) // 2))
