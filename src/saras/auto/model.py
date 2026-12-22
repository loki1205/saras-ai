"""What the scheduler stores: meetings and the jobs that prepare for, join and follow them."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

# meeting states
SCHEDULED, RUNNING, DONE, SKIPPED, CANCELLED, FAILED = "scheduled", "running", "done", "skipped", "cancelled", "failed"
ACTIVE = (SCHEDULED, RUNNING)
# why a meeting was skipped
SKIP_USER, SKIP_CONFLICT, SKIP_NOT_MEET, SKIP_MISSED = "user", "conflict", "not_meet", "missed"
# job kinds, in the order they run for one meeting
PREPARE, WARM, JOIN = "prepare", "warm", "join"
JOB_ORDER = (PREPARE, WARM, JOIN)
# job states
PENDING, JOB_RUNNING, JOB_DONE, JOB_FAILED, JOB_DROPPED = "pending", "running", "done", "failed", "dropped"


@dataclass
class Meeting:
    id: str
    title: str
    url: str
    start: float  # epoch seconds
    end: float
    source: str = "calendar"  # "calendar" | "manual"
    event_id: str = ""
    state: str = SCHEDULED
    skip_kind: str = ""
    reason: str = ""
    accepted: bool = False
    notified: bool = False
    join_mode: str = "signed_in"  # "signed_in" | "guest": chosen on the Upcoming page
    notetaker_only: bool = False  # the owner chose that Saras never speaks in this meeting

    def when(self, time_zone: str) -> str:
        return datetime.fromtimestamp(self.start, ZoneInfo(time_zone)).strftime("%a %d %b %H:%M")


@dataclass
class Job:
    id: int
    meeting_id: str
    kind: str
    due: float
    state: str = PENDING


def job_times(start: float, prepare_lead_minutes: float, warm_lead_minutes: float) -> dict[str, float]:
    return {PREPARE: start - prepare_lead_minutes * 60, WARM: start - warm_lead_minutes * 60, JOIN: start}
