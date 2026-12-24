"""Google Meet adapter built on Attendee."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator

from .adapter import MeetingAdapter, PcmSource, SilencedSpeech, SpeechHandle
from .attendee_client import AttendeeClient, AttendeeError
from .audio_server import RealtimeAudioServer
from .logs import log
from .local.net import resolve_bind_host
from .settings import Settings
from .types import (
    AudioFrame,
    Caption,
    ChatMessage,
    EventBus,
    JoinMode,
    Participant,
    ParticipantEvent,
    Status,
    StatusEvent,
)

MEET_URL = re.compile(r"^https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}(\?.*)?$")
# A failure with one of these reasons will not be cured by joining as a guest.
NO_FALLBACK_REASONS = ("meeting_not_found", "meeting_ended", "invalid_meeting_url")


def attendee_status(state: str) -> Status | None:
    """Map an Attendee bot state to ours (None: no change worth reporting)."""
    if state in ("joining", "ready", "staged", "scheduled"):
        return Status.JOINING
    if state == "waiting_room":
        return Status.WAITING_TO_BE_ADMITTED
    if state.startswith("joined"):
        return Status.JOINED
    if state in ("leaving", "post_processing", "ended"):
        return Status.ENDED
    if state in ("fatal_error", "data_deleted"):
        return Status.FAILED
    return None


def failure_reason(bot: dict) -> str:
    for ev in reversed(bot.get("events") or []):
        kind, sub = ev.get("type") or ev.get("event_type"), ev.get("sub_type") or ev.get("event_sub_type")
        if kind in ("could_not_join", "fatal_error") or sub:
            return f"{kind}:{sub}" if sub else str(kind)
    return "unknown"


class GoogleMeetAdapter(MeetingAdapter):
    def __init__(
        self,
        settings: Settings,
        client: AttendeeClient | None = None,
        audio: RealtimeAudioServer | None = None,
    ):
        self.settings = settings
        self.bot_name: str | None = None  # the name shown in the meeting; default "Saras (<owner>'s AI assistant)"
        self.last_reason = ""
        # Demo teammates only speak: no captions (enabling them clicks through Meet's menus, which is where
        # bots fail with ui_element_not_found on a busy computer) and no recording (saves CPU).
        self.lightweight = False
        self.client = client or AttendeeClient(settings.attendee_base_url, settings.require_api_key())
        self.audio = audio or RealtimeAudioServer(resolve_bind_host(settings.realtime_host), settings.realtime_port)
        self._status: EventBus[StatusEvent] = EventBus()
        self._captions: EventBus[Caption] = EventBus()
        self._pevents: EventBus[ParticipantEvent] = EventBus()
        self._chat: EventBus[ChatMessage] = EventBus()
        self._seen_chats: set = set()
        self._participants: dict[str, Participant] = {}
        self.bot_id: str | None = None
        self.mode: JoinMode | None = None
        self.url = ""
        self._monitor: asyncio.Task | None = None
        self._leaving = False
        self._finished = asyncio.Event()
        self.last_status: Status | None = None

    # ---- interface -------------------------------------------------------------
    def audio_frames(self) -> AsyncIterator[AudioFrame]:
        return self.audio.audio_frames()

    def captions(self) -> AsyncIterator[Caption]:
        return self._captions.subscribe()

    def participant_events(self) -> AsyncIterator[ParticipantEvent]:
        return self._pevents.subscribe()

    def chat_messages(self) -> AsyncIterator[ChatMessage]:
        return self._chat.subscribe()

    def status_events(self) -> AsyncIterator[StatusEvent]:
        return self._status.subscribe()

    def participants(self) -> list[Participant]:
        return list(self._participants.values())

    async def speak(self, pcm_stream: PcmSource) -> SpeechHandle:
        if self.muted:  # the hard block: in notetaker mode nothing reaches the call
            log.info("speech blocked: Saras is only taking notes")
            return SilencedSpeech()
        return await self.audio.speak(pcm_stream)

    async def send_chat(self, text: str) -> None:
        if not self.bot_id:
            raise AttendeeError("Not in a meeting")
        await self.client.send_chat_message(self.bot_id, text)
        log.info("[bot %s] chat sent: %s", self.bot_id, text)

    async def join(self, url: str, mode: JoinMode = JoinMode.SIGNED_IN) -> None:
        if not MEET_URL.match(url.strip()):
            raise ValueError(f"Not a Google Meet link: {url!r} (expected https://meet.google.com/abc-defg-hij)")
        self.url = url.strip()
        if self.audio._runner is None:
            await self.audio.start()
        await self._create_bot(mode)
        self._monitor = asyncio.create_task(self._run())

    async def leave(self) -> None:
        if self._leaving:
            await self._finished.wait()
            return
        self._leaving = True
        if self.bot_id and self.last_status not in (Status.ENDED, Status.FAILED):
            try:
                await self.client.leave(self.bot_id)
            except AttendeeError as e:
                log.warning("[bot %s] leave request failed: %s", self.bot_id, e)
                self._emit(Status.ENDED, "left (leave request failed)")
        elif self.last_status is None:
            self._emit(Status.ENDED, "left before joining")
        if self._monitor:
            try:
                await asyncio.wait_for(self._finished.wait(), 15)
            except TimeoutError:
                self._emit(Status.ENDED, "left (no confirmation from Attendee)")
            self._monitor.cancel()
        await self.audio.stop()
        self._captions.close()
        self._chat.close()
        self._pevents.close()
        self._status.close()

    async def wait_finished(self) -> None:
        await self._finished.wait()

    # ---- internals -------------------------------------------------------------
    def _emit(self, status: Status, reason: str = "") -> None:
        if status == self.last_status and not reason:
            return
        self.last_status = status
        self.last_reason = reason
        log.info("[meeting %s bot %s%s] status %s %s", self.url, self.bot_id,
                 f" {self.bot_name}" if self.bot_name else "", status.value, reason)
        self._status.publish(StatusEvent(status, reason))
        if status in (Status.ENDED, Status.FAILED):
            self._finished.set()

    async def _create_bot(self, mode: JoinMode) -> None:
        self.mode = mode
        s = self.settings
        ws_url = f"{s.realtime_public_url}{self.audio.path}"
        payload = {
            "meeting_url": self.url,
            "bot_name": self.bot_name or s.owner.bot_display_name,
            "websocket_settings": {"audio": {"url": ws_url, "sample_rate": 16000}},
            "transcription_settings": {"meeting_closed_captions": {"google_meet_language": s.caption_language}},
            "google_meet_settings": {
                "use_login": mode is JoinMode.SIGNED_IN,
                **({"login_mode": "always"} if mode is JoinMode.SIGNED_IN else {}),
            },
        }
        if self.lightweight:
            payload["transcription_settings"] = {"enabled": False}
            payload["recording_settings"] = {"format": "none"}
        bot = await self.client.create_bot(payload)
        self.bot_id = bot["id"]
        self.audio.bot_id = self.bot_id
        self._participants.clear()
        self._seen_captions: dict[tuple, str] = {}
        self._seen_pevents: set = set()
        self._joined = False
        log.info("[meeting %s bot %s] created bot, mode=%s", self.url, self.bot_id, mode.value)
        self._emit(Status.JOINING, f"mode={mode.value}")

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings.join_timeout_seconds
        waiting_seen = False
        try:
            while True:
                await asyncio.sleep(self.settings.poll_interval_seconds)
                try:
                    bot = await self.client.get_bot(self.bot_id)  # type: ignore[arg-type]
                except AttendeeError as e:
                    log.warning("[bot %s] poll failed: %s", self.bot_id, e)
                    continue
                status = attendee_status(bot.get("state", ""))
                if status is Status.WAITING_TO_BE_ADMITTED:
                    waiting_seen = True
                    self._emit(status)
                elif status is Status.JOINED:
                    if not self._joined:
                        self._joined = True
                        if waiting_seen:
                            self._emit(Status.ADMITTED)
                        self._emit(Status.JOINED)
                    await self._poll_details()
                elif status is Status.ENDED:
                    if self._joined:
                        await self._poll_details()
                    self._emit(Status.ENDED, "meeting ended" if not self._leaving else "left")
                    return
                elif status is Status.FAILED:
                    reason = failure_reason(bot)
                    if (
                        self.mode is JoinMode.SIGNED_IN
                        and not self._joined
                        and not self._leaving
                        and not any(r in reason for r in NO_FALLBACK_REASONS)
                    ):
                        msg = f"signed-in join refused ({reason}); falling back to guest"
                        log.warning("[meeting %s bot %s] %s", self.url, self.bot_id, msg)
                        await self._create_bot(JoinMode.GUEST)
                        self._emit(Status.JOINING, msg)
                        waiting_seen = False
                        deadline = loop.time() + self.settings.join_timeout_seconds
                        continue
                    self._emit(Status.FAILED, reason)
                    return
                elif status is Status.JOINING:
                    self._emit(status)
                if not self._joined and loop.time() > deadline and not self._leaving:
                    self._emit(Status.FAILED, "timed out waiting to join or be admitted")
                    try:
                        await self.client.leave(self.bot_id)  # type: ignore[arg-type]
                    except AttendeeError:
                        pass
                    return
        except asyncio.CancelledError:
            raise
        except Exception as e:  # never die silently
            log.exception("monitor crashed")
            self._emit(Status.FAILED, f"internal error: {e}")

    async def _poll_details(self) -> None:
        bot_id = self.bot_id
        try:
            for utt in await self.client.transcript(bot_id):  # type: ignore[arg-type]
                self._on_caption(utt)
            for ev in await self.client.participant_events(bot_id):  # type: ignore[arg-type]
                self._on_participant_event(ev)
        except AttendeeError as e:
            log.warning("[bot %s] detail poll failed: %s", bot_id, e)
        try:
            for msg in await self.client.chat_messages(bot_id):  # type: ignore[arg-type]
                self._on_chat(msg)
        except AttendeeError as e:
            log.warning("[bot %s] chat poll failed: %s", bot_id, e)

    def _on_caption(self, utt: dict) -> None:
        text = utt.get("transcription")
        if isinstance(text, dict):
            text = text.get("transcript")
        text = (text or "").strip()
        speaker = utt.get("speaker_name") or "Unknown"
        start = (utt.get("timestamp_ms") or 0) / 1000
        key = (speaker, utt.get("timestamp_ms"))
        if not text or self._seen_captions.get(key) == text:
            return
        self._seen_captions[key] = text
        cap = Caption(speaker, text, start, start + (utt.get("duration_ms") or 0) / 1000)
        log.info("[meeting %s bot %s] caption %.1fs %s: %s", self.url, self.bot_id, start, speaker, text)
        self._captions.publish(cap)

    def _on_chat(self, msg: dict) -> None:
        text = (msg.get("text") or "").strip()
        sender = msg.get("sender_name") or "Unknown"
        key = msg.get("id") or (sender, msg.get("timestamp"), text)
        if not text or key in self._seen_chats:
            return
        self._seen_chats.add(key)
        if sender == self.settings.owner.bot_display_name:
            return  # Saras's own lines
        self._chat.publish(ChatMessage(sender, text))

    def _on_participant_event(self, ev: dict) -> None:
        if ev.get("event_type") not in ("join", "leave"):
            return  # speech and screenshare events are not presence changes
        key = ev.get("id") or (ev.get("participant_uuid"), ev.get("event_type"), ev.get("timestamp_ms"))
        if key in self._seen_pevents:
            return
        self._seen_pevents.add(key)
        pid = ev.get("participant_uuid") or ev.get("participant_name", "")
        name = ev.get("participant_name", "")
        p = Participant(pid, name, is_self=name == self.settings.owner.bot_display_name)
        kind = ev["event_type"]
        if kind == "join":
            self._participants[pid] = p
        else:
            self._participants.pop(pid, None)
        log.info("[meeting %s bot %s] participant %s: %s", self.url, self.bot_id, kind, name)
        self._pevents.publish(ParticipantEvent(kind, p, ev.get("timestamp_ms") or 0))
