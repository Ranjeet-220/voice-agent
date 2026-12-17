"""Serve the FastAPI demo and voice dialogue worker together on loopback.

Do not run this simultaneously with local_demo.py against the same LiveKit server,
because both workers register under the local-tone agent name.
"""

import argparse
import asyncio
import os
import sys
from pathlib import Path

import uvicorn
from bridge import check_postgres_readiness, create_dialogue_server


async def main(
    server: uvicorn.Server | None,
    *,
    deepgram_stt: bool = False,
    gemini_hours: bool = False,
    bilingual: bool = False,
) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
    check_postgres_readiness()
    worker = create_dialogue_server(
        os.environ["LIVEKIT_URL"] if server is None else "ws://127.0.0.1:7880",
        os.environ["LIVEKIT_API_KEY"],
        os.environ["LIVEKIT_API_SECRET"],
        deepgram_stt=deepgram_stt,
        gemini_hours=gemini_hours,
        bilingual=bilingual,
    )
    if server is None:
        worker.on(
            "worker_registered",
            lambda *_: print("Voice dialogue worker registered", flush=True),
        )
        try:
            await worker.run(devmode=False)
        finally:
            await worker.aclose()
        return
    ready = asyncio.Event()
    worker.on("worker_registered", lambda *_: ready.set())
    task = asyncio.create_task(worker.run(devmode=True))
    try:
        await asyncio.wait_for(ready.wait(), timeout=30)
        print("Voice dialogue worker registered", flush=True)
        await server.serve()
    finally:
        await worker.aclose()
        await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument(
        "--deepgram-stt",
        action="store_true",
        help="Send detected caller speech to Deepgram Nova-3 (billable). Replies use saved hours and local tones.",
    )
    parser.add_argument(
        "--gemini-hours",
        action="store_true",
        help="Send caller text to Gemini Flash to interpret hours questions. Requires --deepgram-stt.",
    )
    parser.add_argument(
        "--bilingual",
        action="store_true",
        help="Hindi and English recognition and paid spoken replies. Requires --gemini-hours and --deepgram-stt.",
    )
    parser.add_argument("--worker-only", action="store_true")
    args = parser.parse_args()
    if args.worker_only and not os.environ.get("LIVEKIT_URL"):
        parser.error("--worker-only requires LIVEKIT_URL")
    if args.bilingual:
        if not args.gemini_hours:
            parser.error("--bilingual requires --gemini-hours")
        print(
            "LIVE Hindi and English speech. Answer text goes to Deepgram Flux TTS. Charges apply.",
            flush=True,
        )
    if args.gemini_hours:
        if not args.deepgram_stt:
            parser.error("--gemini-hours requires --deepgram-stt")
        print(
            "LIVE intent recognition: caller text goes to Gemini. Charges may apply.",
            flush=True,
        )
    if args.deepgram_stt:
        print(
            "LIVE recognition: detected speech goes to Deepgram and may incur charges.",
            flush=True,
        )
    else:
        print("Mock recognition: scripted transcripts, local tones.", flush=True)
    asyncio.run(
        main(
            None
            if args.worker_only
            else uvicorn.Server(
                uvicorn.Config(
                    "main:app", host="127.0.0.1", port=8000, access_log=False
                )
            ),
            deepgram_stt=args.deepgram_stt,
            gemini_hours=args.gemini_hours,
            bilingual=args.bilingual,
        )
    )
