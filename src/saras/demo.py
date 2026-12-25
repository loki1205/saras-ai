"""`saras demo`: a scripted standup for showing Saras off.

Pretend teammates join the call as extra Attendee bots and say their lines from a script; Saras joins as
usual and answers for real (quick answers, Gemini, your cloned voice). You can be in the call too.

The teammates' voices are made on this computer before anyone joins: macOS's built-in `say` (no install),
or Kokoro if it is installed (`pip install -e ".[local]"`). Script: demo/standup.toml (copy it to change it).
In the script `{owner}` becomes your name.
"""

from __future__ import annotations

import asyncio
import dataclasses
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .logs import log
from .settings import Settings
from .types import JoinMode, Status

DEFAULT_SCRIPT = Path("demo/standup.toml")


class DemoError(RuntimeError):
    pass


@dataclass(frozen=True)
class Actor:
    name: str
    say_voice: tuple[str, ...] = ()  # macOS voices to try in order, e.g. ("Veena", "Samantha"); none: the default
    kokoro_voice: str = "af_heart"


@dataclass(frozen=True)
class Line:
    who: str  # an actor's name, or "you"
    text: str
    wait_for_saras: bool = False  # after this line, wait until Saras has answered
    pause_s: float = 0.6


@dataclass
class Script:
    actors: list[Actor]
    lines: list[Line]
    title: str = "Saras demo standup"
    voices: dict[str, list[bytes]] = field(default_factory=dict)


def load_script(path: Path, owner_name: str) -> Script:
    if not path.is_file():
        raise DemoError(f"No demo script at {path}. Run this from the saras-ai folder, or pass --script.")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    def voices(v) -> tuple[str, ...]:
        return tuple([v] if isinstance(v, str) and v else (v or []))

    actors = [Actor(a["name"], voices(a.get("say_voice")), a.get("kokoro_voice", "af_heart")) for a in data.get("actor", [])]
    if not actors:
        raise DemoError(f"{path} has no [[actor]] entries.")
    names = {a.name for a in actors}
    lines = []
    for i, ln in enumerate(data.get("line", []), 1):
        who = ln.get("who", "")
        if who not in names and who != "you":
            raise DemoError(f"{path}, line {i}: unknown speaker {who!r} (actors: {', '.join(sorted(names))}, or \"you\")")
        lines.append(Line(who, ln["say"].replace("{owner}", owner_name), bool(ln.get("wait_for_saras", False)),
                          float(ln.get("pause_s", 0.6))))
    if not lines:
        raise DemoError(f"{path} has no [[line]] entries.")
    return Script(actors, lines, data.get("title", "Saras demo standup"))


# ---- voices for the teammates -------------------------------------------------------------------------------

def _say_voices() -> set[str]:
    try:
        out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return set()
    return {ln.split("  ")[0].strip() for ln in out.splitlines() if ln.strip()}


def pick_say_voice(wanted: tuple[str, ...], available: set[str]) -> str:
    return next((v for v in wanted if v in available), "")


def render_with_say(text: str, voice: str, available: set[str]) -> bytes:
    from .wav import read_wav_16k_mono

    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "line.wav"
        cmd = ["say", "-o", str(out), "--file-format=WAVE", "--data-format=LEI16@16000"]
        if voice and voice in available:
            cmd += ["-v", voice]
        cmd.append(text)
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        return read_wav_16k_mono(out)


async def render_voices(script: Script) -> None:
    """Make every teammate line's audio now, so nobody waits for it during the demo."""
    use_say = platform.system() == "Darwin" and shutil.which("say") is not None
    if use_say:
        available = _say_voices()
        chosen = {a.name: pick_say_voice(a.say_voice, available) for a in script.actors}
        for a in script.actors:
            if a.say_voice and chosen[a.name] != a.say_voice[0]:
                print(f"  ({a.name}: voice {a.say_voice[0]!r} is not installed, using {chosen[a.name] or 'the default voice'}. "
                      "Add it in System Settings > Accessibility > Spoken Content > System Voice > Manage Voices)")
    else:
        try:
            from .speech.local import LocalSpeechService
        except ImportError as e:  # pragma: no cover
            raise DemoError("Teammate voices need macOS, or Kokoro: pip install -e \".[local]\"") from e
        kokoro = LocalSpeechService()
    by_name = {a.name: a for a in script.actors}
    for i, ln in enumerate(script.lines):
        if ln.who == "you":
            continue
        a = by_name[ln.who]
        if use_say:
            pcm = await asyncio.to_thread(render_with_say, ln.text, chosen[a.name], available)
            script.voices[str(i)] = [pcm]
        else:  # pragma: no cover - needs Kokoro
            kokoro.voice = a.kokoro_voice
            script.voices[str(i)] = [c async for c in kokoro.speak(ln.text)]
        print(f"  voiced {ln.who}: {ln.text[:60]}{'...' if len(ln.text) > 60 else ''}")


# ---- running it ----------------------------------------------------------------------------------------------

def actor_settings(settings: Settings, index: int) -> Settings:
    """Each teammate bot gets its own audio port (8766, 8767, ...)."""
    port = settings.realtime_port + 1 + index
    public = settings.realtime_public_url.rsplit(":", 1)[0] + f":{port}"
    return dataclasses.replace(settings, realtime_port=port, realtime_public_url=public)


async def wait_until(cond, timeout: float, step: float = 0.1) -> bool:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if cond():
            return True
        await asyncio.sleep(step)
    return cond()


class Director:
    """Plays the script: each teammate's line through its own bot, then (when asked) waits for Saras."""

    def __init__(self, script: Script, actors: dict, attend, owner_name: str, answer_timeout: float = 25.0,
                 you=None):
        self.script, self.actors, self.attend, self.owner_name = script, actors, attend, owner_name
        self.answer_timeout = answer_timeout
        self.you = you  # rehearsals: a coroutine function that says your line for you
        self.missed: list[str] = []  # questions Saras did not answer

    def _saras_busy(self) -> bool:
        a = self.attend.attendant
        return a._speaking or any(not t.done() for t in a._tasks)

    async def wait_for_saras(self, said_before: int) -> None:
        """Until Saras has started answering, then until it has finished (and a short beat after)."""
        rec = self.attend.record
        started = await wait_until(lambda: len(rec.said) > said_before, self.answer_timeout)
        if not started:
            log.info("demo: Saras did not answer, going on")
            self.missed.append(self._current)
            return
        await wait_until(lambda: not self._saras_busy(), 60)
        await asyncio.sleep(0.8)

    async def wait_for_you(self, heard_before: int, since: float) -> None:
        """Until you have spoken (Meet's captions show it first), then until Saras is quiet if it answered you."""
        rec = self.attend.record
        others = {a.name for a in self.script.actors}

        def is_you(name: str) -> bool:
            return name not in others and name != "Unknown" and not self.attend.attendant.is_self(name)

        def you_spoke() -> bool:
            caps = [c for c in list(self.attend._captions) if c.start >= since - 1.0]
            return any(is_you(c.speaker) for c in caps) or any(is_you(u.speaker) for u in rec.transcript[heard_before:])
        said_before = len(rec.said)
        if not await wait_until(you_spoke, 60):
            log.info("demo: did not hear you, going on")
        await asyncio.sleep(2.5)  # your last words, and a moment for Saras to decide whether to answer
        if len(rec.said) > said_before or self._saras_busy():
            await wait_until(lambda: not self._saras_busy(), 60)
            await asyncio.sleep(0.8)

    async def run(self) -> None:
        for i, ln in enumerate(self.script.lines):
            if self.attend.session.closed.is_set():
                print("Saras has left: stopping the script.")
                return
            said_before, heard_before = len(self.attend.record.said), len(self.attend.record.transcript)
            since = time.time()
            self._current = ln.text
            if ln.who == "you":
                print(f"\n>>> YOUR LINE, say it now: \"{ln.text}\"\n", flush=True)
                if self.you is not None:
                    asyncio.ensure_future(self.you(ln.text))
                await self.wait_for_you(heard_before, since)
            else:
                if self.attend.attendant._speaking:  # nobody talks over Saras, and a natural beat after it
                    await wait_until(lambda: not self.attend.attendant._speaking, 30)
                    await asyncio.sleep(0.8)
                print(f"  {ln.who}: {ln.text}", flush=True)
                handle = await self.actors[ln.who].speak(self.script.voices[str(i)])
                await handle.wait()
            if ln.wait_for_saras:
                await self.wait_for_saras(said_before)
            else:
                await asyncio.sleep(ln.pause_s)


async def _launch_in_turn(attend, bots: list, url: str) -> None:
    """Start each bot once the previous one is knocking (or in): never two browsers starting together."""
    prev = attend.session.adapter
    for ad in bots:
        await wait_until(lambda: prev.last_status in (Status.WAITING_TO_BE_ADMITTED, Status.JOINED, Status.FAILED, Status.ENDED)
                         or attend.session.closed.is_set(), 900, 0.5)
        if attend.session.closed.is_set():
            return
        await ad.join(url, JoinMode.GUEST)
        prev = ad


async def self_admit(attend, settings: Settings) -> None:
    """Wait until Saras is in (telling the user when to admit it)."""
    adapter = attend.session.adapter
    await wait_until(lambda: adapter.last_status in (Status.WAITING_TO_BE_ADMITTED, Status.JOINED)
                     or attend.session.joined.is_set() or attend.session.closed.is_set(), settings.join_timeout_seconds, 0.5)
    if not attend.session.joined.is_set() and not attend.session.closed.is_set():
        print("  >>> Admit Saras now (leave the teammates waiting)")
    await wait_until(lambda: attend.session.joined.is_set() or attend.session.closed.is_set(), settings.join_timeout_seconds, 0.5)
    if attend.session.closed.is_set():
        raise DemoError("Saras did not get into the meeting.")
    print("  Saras is in.")


# ---- checks before a live demo, and the rehearsal -----------------------------------------------------------

class Check:
    def __init__(self):
        self.problems: list[str] = []

    def ok(self, what: str) -> None:
        print(f"  ok    {what}", flush=True)

    def bad(self, what: str, fix: str) -> None:
        print(f"  FIX   {what}\n        -> {fix}", flush=True)
        self.problems.append(what)


async def preflight(settings: Settings, update_path: Path, live: bool = True) -> bool:
    """Everything a demo needs, checked before anyone joins. Starts the GPU itself if it is not running."""
    from .brain.llm import GeminiLLM, LLMError
    from .brain.quick import from_update
    from .work.update import spoken_update

    print("Checking everything before the demo:")
    c = Check()
    if settings.owner.name.strip() in ("", "Your Name"):
        c.bad("saras.toml is still the example", "put your own saras.toml in this folder (name, email, time zone)")
    else:
        c.ok(f"you are {settings.owner.name}")
    upd = spoken_update(update_path)
    q = from_update(upd)
    if not upd.strip():
        c.bad(f"no update in {update_path}", "write it: three lines starting Yesterday:, Today: and Blockers:")
    elif not (q.today and q.blockers):
        c.bad(f"{update_path} has no Today: / Blockers: lines", "start the lines with Yesterday:, Today: and Blockers:")
    else:
        c.ok(f"update ready ({update_path})")
    if not settings.languages:
        print("  note  [speech] languages is not set: add languages = [\"en\"] to saras.toml for better transcription")
    try:
        llm = GeminiLLM(settings.require_gemini_key(), settings.gemini_model, fallback_model=settings.gemini_fallback_model)
        try:
            await llm.complete("Reply with the single word: ok", "ok?", max_tokens=5)
            c.ok("Gemini key works")
        finally:
            await llm.close()
    except (LLMError, Exception) as e:  # noqa: BLE001 - any failure here means the brain cannot think
        c.bad(f"Gemini does not answer: {str(e)[:120]}", "check GEMINI_API_KEY (in .env, or the Codespaces secret)")
    if live:
        await _check_attendee(settings, c)
        await _check_speech(settings, c)
    if c.problems:
        print(f"\n{len(c.problems)} thing(s) to fix before the demo (above). Nothing has joined the meeting.")
        return False
    print("All good.\n")
    return True


async def _check_attendee(settings: Settings, c: Check) -> None:
    from .attendee_client import AttendeeClient, AttendeeError

    if not settings.attendee_api_key:
        c.bad("ATTENDEE_API_KEY is not set", "run `saras attendee up` (it makes the key)")
        return
    client = AttendeeClient(settings.attendee_base_url, settings.attendee_api_key)
    try:
        await client.get_bot("bot_saras_check")
        c.ok("Attendee is running")
    except AttendeeError as e:
        if getattr(e, "status", None) == 404 or "404" in str(e):
            c.ok("Attendee is running")
        elif "Cannot reach" in str(e):
            c.bad("Attendee is not running", "run `saras attendee up` (start Docker first on a Mac)")
        else:
            c.bad(f"Attendee refused Saras's key ({str(e)[:80]})", "remove ATTENDEE_API_KEY from .env and run `saras attendee up`")
    finally:
        await client.close()


async def _check_speech(settings: Settings, c: Check) -> None:
    from .speech import gpu

    url = gpu.saved_url(settings)
    if url:
        try:
            await gpu.check_health(settings, url, timeout=8)
            c.ok("speech server (GPU) is warm")
            return
        except Exception:  # noqa: BLE001 - not running or an old version: warm it
            pass
    print("  ...   starting the speech server on the GPU (1-3 minutes)", flush=True)
    try:
        await gpu.warm(settings, gpu.run_modal_cli)
        c.ok("speech server (GPU) is warm")
    except Exception as e:  # noqa: BLE001
        c.bad(f"the speech server did not start: {str(e)[:160]}", "check the Modal tokens and SARAS_SPEECH_SECRET")


async def rehearse(settings: Settings, script_path: Path, update_path: Path) -> int:
    """The whole script in a simulated meeting (late captions, drifting audio clock, echo), with the real
    Gemini brain and your real update.md. No Meet, no GPU, no bots: about two minutes, costs a fraction of a cent."""
    from .brain.attend import Attend
    from .brain.llm import GeminiLLM
    from .sim import Lines, SimActor, SimMeeting, SimSpeech
    from .work.update import spoken_update

    if not await preflight(settings, update_path, live=False):
        return 1
    script = load_script(script_path, settings.owner.name)
    for i, ln in enumerate(script.lines):
        script.voices[str(i)] = [ln.text.encode()]
    lines = Lines()
    meeting = SimMeeting(settings.owner.bot_display_name, settings.owner.name, [a.name for a in script.actors], lines,
                         caption_delay=2.0, audio_drift_s=-20.0, audio_delay_s=0.3)
    first = settings.owner.name.split()[0]
    speech = SimSpeech(lines, mishear={"Saras": "Sarah's", first: first[:3] + "ch" + first[4:] if len(first) > 4 else first})
    speech.on_speak = lambda text: print(f"      Saras: {text}", flush=True)
    llm = GeminiLLM(settings.require_gemini_key(), settings.gemini_model, fallback_model=settings.gemini_fallback_model)
    attend = Attend(meeting, speech, llm, settings, update=spoken_update(update_path),
                    meetings_dir=Path(tempfile.mkdtemp(prefix="saras-rehearsal-")), speak_anyway=True)
    print("Rehearsal: a simulated meeting with the real brain. Saras's lines are shown as it says them.\n")
    run = asyncio.create_task(attend.run("https://meet.google.com/rehearsal", JoinMode.GUEST))
    try:
        await asyncio.wait_for(attend.session.joined.wait(), 10)
        await wait_until(lambda: attend.attendant._intro_spoken and not attend.attendant._speaking, 30)
        if attend._prefetch_task is not None:
            await wait_until(lambda: attend._prefetch_task.done(), 60)
        actors = {a.name: SimActor(meeting, a.name) for a in script.actors}
        director = Director(script, actors, attend, settings.owner.name, answer_timeout=15,
                            you=lambda text: meeting.say_line(settings.owner.name, text))
        await director.run()
        await asyncio.sleep(2)
    finally:
        if not attend.session.closed.is_set():
            await attend.session.close("rehearsal over")
        await run
        await llm.close()
    if director.missed:
        print(f"\nREHEARSAL FAILED: Saras did not answer {len(director.missed)} question(s):")
        for m in director.missed:
            print(f"  - {m}")
        return 1
    print("\nREHEARSAL PASSED: every question was answered. Ready for the live demo.")
    return 0


async def run_demo(settings: Settings, url: str, script_path: Path, update_path: Path, guest: bool = True,
                   skip_checks: bool = False) -> int:
    from .cli import attend_url
    from .meet import GoogleMeetAdapter

    script = load_script(script_path, settings.owner.name)
    if not skip_checks and not await preflight(settings, update_path):
        return 1
    print(f"Preparing the teammates' voices ({len(script.actors)} teammates, {len(script.lines)} lines)...")
    await render_voices(script)

    actors: dict[str, GoogleMeetAdapter] = {}
    for i, a in enumerate(script.actors):
        ad = GoogleMeetAdapter(actor_settings(settings, i))
        ad.bot_name = a.name
        ad.lightweight = True
        actors[a.name] = ad

    started: asyncio.Future = asyncio.get_running_loop().create_future()

    def on_start(att) -> None:
        if not started.done():
            started.set_result(att)

    mode = JoinMode.GUEST if guest else JoinMode.SIGNED_IN
    saras = asyncio.create_task(attend_url(settings, url, mode, update_path, False, title=script.title,
                                           on_start=on_start, speak_anyway=True))
    attend = await started
    launcher: asyncio.Task | None = None
    try:
        # A laptop cannot start several bots at once (each starts a browser in Docker): starting all three
        # together made even Saras fail. So each teammate starts only once the one before it is knocking or in,
        # and they are admitted one at a time.
        order = " -> ".join(["Saras", *actors])
        print(f"Bots start one after another (about 2 minutes each to knock).\n"
              f"Admit them ONE AT A TIME, in this order, when this window says so: {order}")
        launcher = asyncio.create_task(_launch_in_turn(attend, list(actors.values()), url))
        await self_admit(attend, settings)
        for i, name in enumerate(list(actors)):
            for attempt in (1, 2):
                ad = actors[name]
                if attempt == 1:
                    await wait_until(lambda: ad.bot_id is not None or attend.session.closed.is_set(), 900, 0.5)
                if attempt == 2:
                    ad = GoogleMeetAdapter(actor_settings(settings, i + len(actors)))  # a fresh bot on a new audio port
                    ad.bot_name, ad.lightweight = name, True
                    actors[name] = ad
                    await ad.join(url, JoinMode.GUEST)
                    print(f"  {name} is starting again (about 2 minutes)...")
                await wait_until(lambda: ad.last_status in (Status.WAITING_TO_BE_ADMITTED, Status.JOINED, Status.FAILED,
                                                            Status.ENDED) or attend.session.closed.is_set(), 300, 0.5)
                if ad.last_status is Status.WAITING_TO_BE_ADMITTED:
                    print(f"  >>> Admit {name} now")
                await wait_until(lambda: ad.last_status in (Status.JOINED, Status.FAILED, Status.ENDED)
                                 or attend.session.closed.is_set(), 300, 0.5)
                if attend.session.closed.is_set():
                    raise DemoError("Saras has left the meeting.")
                if ad.last_status is Status.JOINED:
                    print(f"  {name} is in.")
                    await asyncio.sleep(2.0)  # let it settle before the next one
                    break
                print(f"  {name} could not join ({ad.last_reason or ad.last_status.value}).")
                try:
                    await ad.leave()
                except Exception:
                    pass
                await ad.client.close()
            else:
                raise DemoError(f"{name} could not join twice. Often Docker needs more memory (docs/demo.md).")
        print("Everyone is in. Waiting for Saras to introduce itself and voice its answers...")
        await wait_until(lambda: attend.attendant._intro_spoken and not attend.attendant._speaking, 60)
        if attend._prefetch_task is not None:
            await wait_until(lambda: attend._prefetch_task.done(), 90)
        await asyncio.sleep(1.0)
        print("Starting the standup.\n")
        await Director(script, actors, attend, settings.owner.name).run()
        print("\nScript finished. Teammates are leaving; Saras leaves and sends the briefing.")
    finally:
        if launcher is not None:
            launcher.cancel()
        for ad in actors.values():
            try:
                await ad.leave()
            except Exception as e:  # never stop Saras from leaving
                log.warning("demo: a teammate could not leave: %s", e)
            await ad.client.close()
        if not attend.session.closed.is_set():
            await attend.session.close("demo over")
        await saras  # Saras leaves and sends the briefing, however the demo ended
    return 0


def main_demo(settings: Settings, args) -> int:
    from .attendee_client import AttendeeError

    try:
        if getattr(args, "rehearse", False):
            return asyncio.run(rehearse(settings, args.script, args.update))
        if not args.url:
            print("saras demo: give the Meet link, or --rehearse to practise without a meeting.", file=sys.stderr)
            return 2
        return asyncio.run(run_demo(settings, args.url, args.script, args.update, guest=args.guest,
                                    skip_checks=getattr(args, "skip_checks", False)))
    except DemoError as e:
        print(f"saras demo: {e}", file=sys.stderr)
        return 1
    except AttendeeError as e:
        if "Cannot reach Attendee" in str(e):
            print("saras demo: Attendee is not running. Start Docker Desktop, run `saras attendee up`, then try again.",
                  file=sys.stderr)
        else:
            print(f"saras demo: {e}", file=sys.stderr)
        return 1
