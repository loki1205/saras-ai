"""`saras eval`: run the scenario set and print a report against the previous run."""

from __future__ import annotations

from pathlib import Path

from ..settings import ConfigError, Owner, Settings, load_settings
from .report import previous_run, rows, write_report
from .scenario import ScenarioError, coverage_gaps, load_scenarios
from .suite import RunResult, run_suite

DEFAULT_SCENARIOS = Path("evals/scenarios")
DEFAULT_REPORTS = Path("evals/reports")


def settings_for_eval(config: str | None, needs_config: bool) -> Settings:
    """The fake run needs no config or keys (CI has none): fall back to a plain settings object."""
    try:
        return load_settings(config)
    except ConfigError:
        if needs_config:
            raise
        return Settings(owner=Owner(name="Eval"))


def summary(run: RunResult, paths: tuple[Path, Path, Path], prev: dict | None) -> str:
    lines = [f"Saras eval ({run.mode}): {'PASSED' if run.passed else 'FAILED'}"]
    for label, now, before, change in rows(run, prev):
        lines.append(f"  {label:<40} {now:>9}" + (f"   was {before:>9}  {change}" if prev else ""))
    if run.judge.get("judged"):
        lines.append(f"  Replies judged as answering the question: {run.judge['answered']}/{run.judge['judged']} (never fails a run)")
    lines += [f"  FAIL: {f}" for f in run.failures]
    bad = sum(len(r.failing_points()) for r in run.results)
    if bad:
        lines.append(f"  {bad} failing point(s) are listed in the report.")
    lines.append(f"Report: {paths[0]}  (also {paths[1].name})")
    return "\n".join(lines)


async def run_eval(args) -> int:
    from ..speech.budget import BudgetExceeded  # noqa: F401  (raised by the audio budget check; caught in cli.main)

    rest = list(args.rest or [])
    if rest[:1] == ["capture"]:
        from .capture import capture

        if len(rest) != 2:
            raise ValueError("Usage: saras eval capture <meeting>")
        path = capture(settings_for_eval(args.config, True), rest[1], Path(args.captured_dir))
        print(f"Wrote a draft scenario with every name replaced: {path}\nMark `expect:` on the points that matter, then move it to {DEFAULT_SCENARIOS}/.")
        return 0
    if rest:
        raise ValueError(f"Unknown eval command {rest[0]!r}. Use `saras eval [--fake] [--audio]` or `saras eval capture <meeting>`.")
    if args.fake and args.audio:
        raise ValueError("--fake and --audio cannot be combined: --fake is the free scripted run.")
    settings = settings_for_eval(args.config, not args.fake)
    try:
        scenarios = load_scenarios(args.scenarios, args.only)
    except ScenarioError as e:
        raise ValueError(str(e)) from e
    if not args.only and (gaps := coverage_gaps(scenarios)):
        raise ValueError(f"The scenario set does not cover: {', '.join(gaps)}")
    reports = Path(args.reports)
    if args.fake:
        run = await run_suite(scenarios, "fake")
    else:
        run = await _real(args, settings, scenarios)
    paths = write_report(run, reports)
    prev = previous_run(reports, run)
    print(summary(run, paths, prev))
    return 0 if run.passed else 1


async def _real(args, settings: Settings, scenarios) -> RunResult:
    from ..brain.llm import GeminiLLM

    llm = GeminiLLM(settings.require_gemini_key(), settings.gemini_model, fallback_model=settings.gemini_fallback_model)
    price = (settings.gemini_input_usd_per_mtok, settings.gemini_output_usd_per_mtok)
    try:
        if not args.audio:
            return await run_suite(scenarios, "text", llm, price=price, min_accuracy=args.min_accuracy)
        from ..cli import make_speech
        from ..speech import gpu
        from .audio import KokoroVoicer, check_audio_budget, run_audio

        if not args.local:
            minutes, usd = check_audio_budget(scenarios, settings)  # refuses before anything is started
            print(f"This audio run uses about {minutes:.0f} GPU minutes (~${usd:.2f}).")
            await gpu.warm(settings)
        speech = make_speech(settings, args.local)
        voicer = KokoroVoicer()
        try:
            run = await run_suite(scenarios, "audio", llm, min_accuracy=args.min_accuracy, price=price,
                                  run_one=lambda scn: run_audio(scn, settings, speech, llm, voicer, on_gpu=not args.local))
        finally:
            await speech.close()
            if not args.local:
                await gpu.cool(settings)
        if voicer.unsupported:
            print(f"Note: Kokoro has no voice for {', '.join(sorted(voicer.unsupported))}; those lines were read with an English voice.")
        return run
    finally:
        await llm.close()
