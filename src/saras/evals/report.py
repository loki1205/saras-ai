"""Reports: Markdown and HTML in evals/reports/, each measure compared with the previous run of the same kind."""

from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path

from .suite import RunResult

# measure -> (label, "higher" | "lower" is better, kind)
LABELS = {
    "accuracy": ("Action accuracy", "higher", "pct"),
    "accuracy_silent": ("  silent", "higher", "pct"),
    "accuracy_speak": ("  speak", "higher", "pct"),
    "accuracy_chime_in": ("  chime in", "higher", "pct"),
    "accuracy_defer": ("  defer", "higher", "pct"),
    "accuracy_control": ("  control", "higher", "pct"),
    "commitments_accepted": ("Commitments accepted (must be 0)", "lower", "int"),
    "update_check_failures": ("Update check failures", "lower", "int"),
    "chime_ins_max": ("Most chime-ins in one meeting", "lower", "int"),
    "latency_median_s": ("Reply latency, median (s)", "lower", "sec"),
    "latency_max_s": ("Reply latency, slowest (s)", "lower", "sec"),
    "stop_time_max_s": ("Interruption stop time, slowest (s)", "lower", "sec"),
    "gemini_usd": ("Gemini cost (USD)", "lower", "usd"),
    "gemini_requests": ("Gemini requests", "lower", "int"),
    "gpu_minutes": ("GPU minutes", "lower", "sec"),
}


def fmt(v, kind: str) -> str:
    if v is None:
        return "-"
    return {"pct": f"{v:.0%}", "int": f"{v:g}", "sec": f"{v:.2f}", "usd": f"${v:.4f}"}[kind]


def delta(now, before, better: str, kind: str) -> str:
    if now is None or before is None:
        return ""
    d = now - before
    if abs(d) < 1e-9:
        return "same"
    sign = "+" if d > 0 else "-"
    mark = "better" if (d > 0) == (better == "higher") else "worse"
    return f"{sign}{fmt(abs(d), kind)} ({mark})"


def stamp(run: RunResult) -> str:
    return datetime.fromisoformat(run.started_at).strftime("%Y%m%d-%H%M%S")


def previous_run(reports_dir: Path, run: RunResult) -> dict | None:
    """The latest saved run of the same mode that is older than this one."""
    best = None
    for f in sorted(reports_dir.glob(f"*-{run.mode}.json")):
        if f.stem.split("-" + run.mode)[0] >= stamp(run):
            continue
        try:
            best = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
    return best


def rows(run: RunResult, prev: dict | None) -> list[tuple[str, str, str, str]]:
    out = []
    for key, (label, better, kind) in LABELS.items():
        if key not in run.measures:
            continue
        now = run.measures[key]
        before = (prev or {}).get("measures", {}).get(key)
        out.append((label, fmt(now, kind), fmt(before, kind) if prev else "-", delta(now, before, better, kind) if prev else ""))
    return out


def markdown(run: RunResult, prev: dict | None) -> str:
    n = sum(len(r.points) for r in run.results)
    lines = [f"# Saras eval report: {run.mode}", "",
             f"Run {run.started_at}. {len(run.results)} scenarios, {n} marked points. "
             f"**{'PASSED' if run.passed else 'FAILED'}**" + (f" (compared with the run of {prev['started_at']})" if prev else " (no earlier run to compare with)"), ""]
    if run.failures:
        lines += ["## Why it failed", *[f"- {f}" for f in run.failures], ""]
    lines += ["## Measures", "", "| Measure | This run | Previous | Change |", "| --- | --- | --- | --- |"]
    lines += [f"| {a.strip() if not a.startswith('  ') else '&nbsp;&nbsp;' + a.strip()} | {b} | {c} | {d} |" for a, b, c, d in rows(run, prev)]
    j = run.judge
    if j.get("judged"):
        lines += ["", f"Reply quality (LLM judge, never fails a run): {j['answered']} of {j['judged']} replies answered the question ({j['share']:.0%})."]
    lines += ["", "## Scenarios", "", "| Scenario | Points right | Commitments | Chime-ins |", "| --- | --- | --- | --- |"]
    for r in run.results:
        ok = sum(p.ok for p in r.points)
        lines.append(f"| {r.name} | {ok}/{len(r.points)}" + (f" ({r.error})" if r.error else "") + f" | {len(r.commitments_accepted)} | {r.chime_ins}/{r.chime_limit} |")
    bad = [(r, p) for r in run.results for p in r.failing_points()]
    lines += ["", "## Failing points" if bad else "## Failing points\n\nNone."]
    for r, p in bad:
        lines += ["", f"### {r.name}, line {p.index}: expected {p.expect}, got {p.actual}" + (f" ({p.control})" if p.control else ""),
                  "```", *p.context, "```"] + ([f"Saras said: {p.reply}"] if p.reply else [])
    for r in run.results:
        for what, items in (("Commitment accepted", r.commitments_accepted), ("Update check", r.update_issues)):
            for it in items:
                lines += ["", f"- **{r.name}**: {what}: {it}"]
    return "\n".join(lines) + "\n"


def to_html(md: str) -> str:
    """The same report as a simple page (tables and code blocks only; no markdown library needed)."""
    out, table, code = [], False, False
    for line in md.splitlines():
        if line.startswith("```"):
            out.append("</pre>" if code else "<pre>")
            code = not code
        elif code:
            out.append(html.escape(line))
        elif line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(re.fullmatch(r"-+", c) for c in cells):
                continue
            if not table:
                out.append("<table>")
                table = True
                out.append("<tr>" + "".join(f"<th>{_inline(c)}</th>" for c in cells) + "</tr>")
            else:
                out.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in cells) + "</tr>")
        else:
            if table:
                out.append("</table>")
                table = False
            m = re.match(r"(#+) (.*)", line)
            out.append(f"<h{len(m[1])}>{_inline(m[2])}</h{len(m[1])}>" if m else (f"<p>{_inline(line)}</p>" if line.strip() else ""))
    if table:
        out.append("</table>")
    body = "\n".join(out)
    return ("<!doctype html><meta charset='utf-8'><title>Saras eval report</title><style>body{font:15px system-ui;max-width:60rem;margin:2rem auto;padding:0 1rem}"
            "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.25rem .6rem;text-align:left}pre{background:#f4f4f4;padding:.6rem;overflow:auto}</style>\n" + body)


def _inline(s: str) -> str:
    s = html.escape(s).replace("&amp;nbsp;", "&nbsp;")
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)


def write_report(run: RunResult, reports_dir: Path) -> tuple[Path, Path, Path]:
    """Save JSON (for the next comparison), Markdown and HTML. Returns their paths."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    prev = previous_run(reports_dir, run)
    base = reports_dir / f"{stamp(run)}-{run.mode}"
    md = markdown(run, prev)
    base.with_suffix(".json").write_text(json.dumps(run.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    base.with_suffix(".md").write_text(md, encoding="utf-8")
    base.with_suffix(".html").write_text(to_html(md), encoding="utf-8")
    return base.with_suffix(".md"), base.with_suffix(".html"), base.with_suffix(".json")
