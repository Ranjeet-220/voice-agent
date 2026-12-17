"""Deliver demo transcript, reply, and control events to an authorized caller."""

import asyncio
import json
from collections import deque
from collections.abc import Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING

from demo_speech import DemoSpeech
from livekit import rtc
from transcription import Transcript, transcribe_microphone

if TYPE_CHECKING:
    from dialogue import ReplySession

MAX_CAPTION_BYTES = 15_000


@dataclass(frozen=True, slots=True)
class _SnapshotItem:
    turn_id: int
    segment: int
    text: str
    final: bool


class TopicSnapshots:
    """Publish ordered per-topic snapshots with independent monotonic revisions."""

    def __init__(self, room: rtc.Room, caller: str, topic: str) -> None:
        self._room = room
        self._caller = caller
        self._topic = topic
        self._pending: deque[_SnapshotItem] = deque()
        self._wakeup = asyncio.Event()
        self._closed = False
        self._revision = 0
        self._segment = 0
        self._active_turn = 0
        self._cancelled: set[int] = set()

    def begin_turn(self) -> tuple[int, int]:
        if self._active_turn:
            self.invalidate_turn(self._active_turn)
        self._active_turn += 1
        self._segment += 1
        return self._active_turn, self._segment

    def is_cancelled(self, turn_id: int) -> bool:
        return turn_id in self._cancelled

    def invalidate_turn(self, turn_id: int) -> None:
        self._cancelled.add(turn_id)
        if self._pending:
            self._pending = deque(
                item for item in self._pending if item.turn_id != turn_id
            )

    def invalidate_active(self) -> None:
        if self._active_turn:
            self.invalidate_turn(self._active_turn)

    def enqueue(self, turn_id: int, segment: int, text: str, *, final: bool) -> None:
        cleaned = text.strip()
        if not cleaned or self._closed or turn_id in self._cancelled:
            return
        if len(self._pending) >= 256:
            self._pending.popleft()
        self._pending.append(_SnapshotItem(turn_id, segment, cleaned, final))
        self._wakeup.set()

    def close(self) -> None:
        self._closed = True
        self._wakeup.set()

    async def run(self) -> None:
        while True:
            while self._pending:
                item = self._pending.popleft()
                if item.turn_id in self._cancelled or not self._room.isconnected():
                    continue
                self._revision += 1
                packet = json.dumps(
                    {
                        "segment": item.segment,
                        "revision": self._revision,
                        "text": item.text,
                        "final": item.final,
                    }
                )
                if len(packet.encode("utf-8")) > MAX_CAPTION_BYTES:
                    continue
                await self._room.local_participant.publish_data(
                    packet,
                    reliable=True,
                    destination_identities=[self._caller],
                    topic=self._topic,
                )
            if self._closed:
                return
            self._wakeup.clear()
            if not self._pending and not self._closed:
                await self._wakeup.wait()


class ControlPublisher:
    """Publish turn-scoped control events (`interrupt`, `answered`) on demo.control.v1."""

    def __init__(self, room: rtc.Room, caller: str) -> None:
        self._room = room
        self._caller = caller
        self._pending: deque[str] = deque()
        self._wakeup = asyncio.Event()
        self._closed = False

    def send_interrupt(self, segment: int | None = None) -> None:
        payload: dict[str, object] = {"type": "interrupt"}
        if segment is not None and segment >= 1:
            payload["segment"] = segment
        self._enqueue(payload)

    def send_answered(self, segment: int | None = None) -> None:
        payload: dict[str, object] = {"type": "answered"}
        if segment is not None and segment >= 1:
            payload["segment"] = segment
        self._enqueue(payload)

    def _enqueue(self, payload: dict[str, object]) -> None:
        if self._closed:
            return
        self._pending.append(json.dumps(payload))
        self._wakeup.set()

    def close(self) -> None:
        self._closed = True
        self._wakeup.set()

    async def run(self) -> None:
        while True:
            while self._pending:
                packet = self._pending.popleft()
                if not self._room.isconnected():
                    continue
                await self._room.local_participant.publish_data(
                    packet,
                    reliable=True,
                    destination_identities=[self._caller],
                    topic="demo.control.v1",
                )
            if self._closed:
                return
            self._wakeup.clear()
            if not self._pending and not self._closed:
                await self._wakeup.wait()


class TranscriptPublisher:
    """Forward STT updates to `demo.transcript.v1` using monotonic segments."""

    def __init__(self, snapshots: TopicSnapshots) -> None:
        self._snapshots = snapshots
        self._segment = 1

    def emit(self, item: Transcript) -> None:
        self._snapshots.enqueue(0, self._segment, item.text, final=item.final)
        if item.final:
            self._segment += 1


class ReplySnapshotSession:
    """Stream cumulative `demo.reply.v1` snapshots and drop cancelled turns."""

    def __init__(self, inner: "ReplySession", snapshots: TopicSnapshots) -> None:
        self._inner = inner
        self._snapshots = snapshots
        self.current_segment = 0
        self.last_completed_segment = 0

    def reserve_intro_segment(self) -> None:
        # The browser already shows the approved greeting from the grant.
        # Reserve its segment even without publishing a duplicate text reply.
        _, self.current_segment = self._snapshots.begin_turn()

    def invalidate_active(self) -> int:
        segment = self.current_segment
        self._snapshots.invalidate_active()
        return segment

    async def reply(self, question: str, emit: Callable[[str], None]) -> None:
        turn_id, segment = self._snapshots.begin_turn()
        self.current_segment = segment
        pieces: list[str] = []
        owner = asyncio.current_task()

        def active() -> None:
            if (
                owner is not None and owner.cancelling()
            ) or self._snapshots.is_cancelled(turn_id):
                raise asyncio.CancelledError

        def forward(piece: str) -> None:
            active()
            pieces.append(piece)
            self._snapshots.enqueue(turn_id, segment, "".join(pieces), final=False)
            emit(piece)

        try:
            await self._inner.reply(question, forward)
            active()
        except BaseException:
            self._snapshots.invalidate_turn(turn_id)
            raise
        self._snapshots.enqueue(turn_id, segment, "".join(pieces), final=True)
        self.last_completed_segment = segment


async def publish_captions(
    room: rtc.Room, caller: str, microphone: asyncio.Future[rtc.Track]
) -> None:
    track = await microphone
    if not isinstance(track, rtc.RemoteAudioTrack):
        return
    async with AsyncExitStack() as stack:
        provider = await DemoSpeech().open(stack)
        snapshots = TopicSnapshots(room, caller, "demo.transcript.v1")
        transcripts = TranscriptPublisher(snapshots)

        async def produce() -> None:
            try:
                await transcribe_microphone(track, provider, transcripts.emit)
            finally:
                snapshots.close()

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(produce())
            tasks.create_task(snapshots.run())
