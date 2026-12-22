"""A recorded MeetingRecord for the briefing tests."""

from saras.brain.record import Deferred, MeetingRecord, Said
from saras.speech.types import Utterance


def sample_record(hindi: bool = False, empty: bool = False) -> MeetingRecord:
    r = MeetingRecord(url="https://meet.google.com/abc-defg-hij", title="Daily standup", owner="Ada Example",
                      started_at="2026-12-21T10:00:00+01:00")
    r.transcript = [
        Utterance("Bob", "Morning everyone, let's start.", "en", 1, 3),
        Utterance("Saras (Ada Example's AI assistant)", "Hi, I'm Saras, Ada Example's AI assistant.", "en", 4, 7),
        Utterance("Bob", "Ada, your update?", "en", 9, 10),
        Utterance("Carol", "Ada should review the rollout plan by Friday.", "en", 20, 24),
        Utterance("Bob", "Did the auth PR get merged?", "en", 30, 32),
        Utterance("Carol", "क्या आप शुक्रवार तक रिपोर्ट भेज सकते हैं?" if hindi else "Can Ada send the report?", "hi" if hindi else "en", 40, 44),
    ]
    r.said = [
        Said("Hi, I'm Saras, Ada Example's AI assistant.", "introduction", at=4),
        Said("Ada fixed the login bug and is on CI today.", "speak", reason="asked for the update", at=11),
        Said("Infra is blocking the deploy.", "chime_in", reason="the deploy came up and a note says to mention it", at=35),
    ]
    if not empty:
        r.deferred = [Deferred("Did the auth PR get merged?", "Bob", "question")]
        r.requests = [Deferred("Send the report by Friday", "Carol", "commitment_request")]
    r.finish("everyone left")
    r.ended_at = "2026-12-21T10:15:00+01:00"
    r.cost = {"requests": 7, "input_tokens": 9000, "output_tokens": 500, "usd": 0.0041, "cap_usd": 0.5}
    return r
