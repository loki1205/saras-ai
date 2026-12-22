"""The platform-neutral meeting interface. Zoom and Teams adapters can implement it later."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterable, AsyncIterator, Iterable

from .types import AudioFrame, Caption, ChatMessage, JoinMode, Participant, ParticipantEvent, StatusEvent

PcmSource = AsyncIterable[bytes] | Iterable[bytes] | bytes


class SpeechHandle(ABC):
    """Returned by speak(). stop() silences Saras within about 200 ms."""

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    async def wait(self) -> None:
        """Returns when the audio has been fully sent or was stopped."""

    @property
    @abstractmethod
    def stopped(self) -> bool: ...


class SilencedSpeech(SpeechHandle):
    """What speak() returns while the adapter is muted: nothing is sent, and the handle is already finished."""

    def stop(self) -> None:
        pass

    async def wait(self) -> None:
        return None

    @property
    def stopped(self) -> bool:
        return True


class MeetingAdapter(ABC):
    muted: bool = False  # notetaker mode: speak() must send no audio at all

    @abstractmethod
    async def join(self, url: str, mode: JoinMode = JoinMode.SIGNED_IN) -> None: ...

    @abstractmethod
    async def leave(self) -> None: ...

    @abstractmethod
    def audio_frames(self) -> AsyncIterator[AudioFrame]: ...

    @abstractmethod
    def captions(self) -> AsyncIterator[Caption]: ...

    @abstractmethod
    def participants(self) -> list[Participant]:
        """Who is in the meeting right now (including Saras)."""

    @abstractmethod
    def participant_events(self) -> AsyncIterator[ParticipantEvent]: ...

    @abstractmethod
    def status_events(self) -> AsyncIterator[StatusEvent]: ...

    @abstractmethod
    async def speak(self, pcm_stream: PcmSource) -> SpeechHandle:
        """Send 16 kHz mono 16-bit PCM into the call, paced at real time."""

    @abstractmethod
    async def send_chat(self, text: str) -> None: ...

    def chat_messages(self) -> AsyncIterator[ChatMessage]:
        """What other people type into the meeting chat. Platforms that cannot read the chat give nothing."""

        async def nothing() -> AsyncIterator[ChatMessage]:
            return
            yield  # pragma: no cover

        return nothing()
