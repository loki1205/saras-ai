"""Data types shared by every meeting platform adapter."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from enum import Enum

SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2


class JoinMode(str, Enum):
    SIGNED_IN = "signed_in"  # Saras's own Google account: no one has to admit it
    GUEST = "guest"  # joins by name and waits to be admitted


class Status(str, Enum):
    JOINING = "joining"
    WAITING_TO_BE_ADMITTED = "waiting_to_be_admitted"
    ADMITTED = "admitted"
    JOINED = "joined"
    ENDED = "ended"
    FAILED = "failed"


@dataclass(frozen=True)
class StatusEvent:
    status: Status
    reason: str = ""


@dataclass(frozen=True)
class AudioFrame:
    """Mixed meeting audio: 16 kHz, mono, 16-bit PCM. timestamp_ms is relative to the recording start."""

    pcm: bytes
    timestamp_ms: int
    sample_rate: int = SAMPLE_RATE

    @property
    def duration_ms(self) -> float:
        return len(self.pcm) / BYTES_PER_SAMPLE / self.sample_rate * 1000


@dataclass(frozen=True)
class Caption:
    """Who said what and when. Words are only a hint; names and timing are what we rely on."""

    speaker: str
    text: str
    start: float  # seconds from recording start
    end: float


@dataclass(frozen=True)
class Participant:
    id: str
    name: str
    is_self: bool = False


@dataclass(frozen=True)
class ParticipantEvent:
    kind: str  # "join" | "leave"
    participant: Participant
    timestamp_ms: int = 0


@dataclass(frozen=True)
class ChatMessage:
    """A line typed into the meeting chat by someone else."""

    sender: str
    text: str


class EventBus[T]:
    """Fan-out: every subscriber sees every event published after it subscribed."""

    def __init__(self, maxsize: int = 0, drop_oldest: bool = False):
        self._queues: list[asyncio.Queue] = []
        self._maxsize = maxsize
        self._drop_oldest = drop_oldest
        self._closed = False

    def publish(self, item: T) -> None:
        for q in self._queues:
            if q.full() and self._drop_oldest:
                q.get_nowait()
            if not q.full():
                q.put_nowait(item)

    def close(self) -> None:
        self._closed = True
        for q in self._queues:
            # The end marker must always get through, even when a slow reader has let the queue fill up:
            # make room by dropping the oldest item (otherwise close() raised QueueFull and the reader waited forever).
            if q.full():
                q.get_nowait()
            q.put_nowait(None)

    def subscribe(self) -> AsyncIterator[T]:
        q: asyncio.Queue = asyncio.Queue(self._maxsize)
        if self._closed:
            q.put_nowait(None)
        self._queues.append(q)

        async def gen() -> AsyncIterator[T]:
            try:
                while True:
                    item = await q.get()
                    if item is None:
                        return
                    yield item
            finally:
                if q in self._queues:
                    self._queues.remove(q)

        return gen()
