"""`saras chat`: talk to Saras's brain by typing, with no meeting, no GPU and no voice.

Each line you type is something said in a pretend standup. Saras answers exactly as it would in a call:
quick answers first, then the brain (Gemini) with all the same rules (deferring, never promising, staying
silent when it is not its turn). Timings are printed so you can see where the time goes.

Type `Name: words` to speak as someone (default: the last name used, starting with "Teammate").
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable

from ..settings import Settings
from ..speech.types import Utterance
from .brain import Brain
from .cost import CostTracker, MeteredLLM
from .engine import Attendant
from .guards import ChimeGuard, CommitmentChecker
from .llm import LLM
from .quick import Router, from_update
from .record import MeetingRecord

_SPEAKER = re.compile(r"^\s*([A-Za-z][\w .'-]{0,40}?)\s*:\s*(.+)$")
HELP = ("Type what someone says in the standup, e.g. `Divya: Saras, what's the update?`. "
        "Without a name the last speaker is used. Commands: /help, /quit.")


class _Done:
    stopped = False

    def stop(self) -> None:
        self.stopped = True

    async def wait(self) -> None:
        return None


async def run_chat(settings: Settings, llm: LLM, update: str, context: str,
                   read_line: Callable[[], Awaitable[str | None]], write: Callable[[str], None]) -> MeetingRecord:
    from ..work.update import CANCELLED_UPDATE

    cost = CostTracker(settings.meeting_cost_cap_usd, settings.gemini_input_usd_per_mtok, settings.gemini_output_usd_per_mtok)
    metered = MeteredLLM(llm, cost)
    record = MeetingRecord(owner=settings.owner.name, title="saras chat")
    loop = asyncio.get_running_loop()
    clock = [0.0]

    async def say(text: str, on_first_audio):
        on_first_audio()
        write(f"Saras: {text}")
        return _Done()

    attendant = Attendant(Brain(metered, settings.owner, update, "", context=context), CommitmentChecker(metered), record,
                          settings.owner, say, cost, ChimeGuard(settings.max_chime_ins),
                          self_names={settings.owner.bot_display_name}, update=update, clock=lambda: clock[0],
                          gap_s=0.0, pause_s=0.0)
    attendant.introduced = attendant._intro_spoken = True  # nobody needs the introduction here
    answers = from_update(update, CANCELLED_UPDATE)
    attendant.quick_answers = answers
    router = Router(settings.owner, answers, settings.quick_acknowledge) if settings.quick_answers else None

    write(f"Pretend standup with Saras, standing in for {settings.owner.name}. {HELP}")
    speaker = "Teammate"
    while True:
        line = await read_line()
        if line is None:
            break
        line = line.strip()
        if not line:
            continue
        if line in ("/quit", "/exit", "/q"):
            break
        if line == "/help":
            write(HELP)
            continue
        if m := _SPEAKER.match(line):
            speaker, line = m.group(1).strip(), m.group(2).strip()
        clock[0] += 1.0
        u = Utterance(speaker, line, "en", clock[0], clock[0] + 1.0)
        start = loop.time()
        before = len(record.said)
        answered = acked = False
        if router is not None and (kind := router.route(line)):
            answered = attendant.quick(kind, line, speaker, start)
            acked = kind == "acknowledge"
        task = attendant.on_utterance(u, ended_at=start, listen_only=answered, acknowledged=acked)
        if task is not None:
            await task
        await attendant.idle()
        took = loop.time() - start
        new = record.said[before:]
        if not new:
            write(f"  (Saras stays silent: {took:.2f}s)")
        for s in new:
            how = "quick, no Gemini" if s.reason.startswith("quick:") or s.kind == "acknowledge" or (answered and s.kind == "defer") else "Gemini"
            write(f"  ({s.kind}, {how}, {s.latency_s if s.latency_s is not None else took:.2f}s)")
    write(f"Done. {len(record.said)} replies, {len(record.deferred)} deferred. Gemini cost ~${cost.summary().get('usd', 0):.4f}.")
    return record
