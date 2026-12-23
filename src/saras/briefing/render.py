"""The subject line, plain-text and HTML versions of a briefing."""

from __future__ import annotations

from html import escape

from .model import Briefing, mmss

KIND = {"introduction": "Introduced itself", "speak": "Answered", "chime_in": "Chimed in", "defer": "Deferred", "acknowledge": "Acknowledged"}


def subject(b: Briefing) -> str:
    n = len(b.needs_you)
    return f"Saras: {b.title} · " + (f"{n} need you" if n else "nothing needs you")


def _needs_line(n) -> str:
    out = f"{n.who}: {n.ask}"
    if n.quote:
        out += f' (said: "{n.quote}"' + (f" = {n.gloss}" if n.gloss else "") + ")"
    return out


def _said_line(s) -> str:
    text = f"[{mmss(s.at)}] {KIND.get(s.kind, s.kind)}: {s.text}"
    if s.reason:
        text += f" (why: {s.reason})"
    return text + (" (interrupted)" if s.interrupted else "")


def _footer_line(b: Briefing) -> str:
    f = b.footer
    return (f"{f.title} | {f.date} | {f.duration} | with {', '.join(f.participants) or 'no one else'} | "
            f"GPU {f.gpu_minutes:g} min (~${f.gpu_usd:.2f}), Gemini ~${f.gemini_usd:.4f}")


def to_text(b: Briefing) -> str:
    out = [f"{b.title}", "", "NEEDS YOU"]
    out += [f"- {_needs_line(n)}" for n in b.needs_you] or ["Nothing needs you."]
    for note in b.notes:
        out += ["", f"Note: {note}"]
    if b.summary:
        out += ["", "SUMMARY"] + [f"- {x}" for x in b.summary]
    if b.said:
        out += ["", "WHAT SARAS SAID"] + [f"- {_said_line(s)}" for s in b.said]
    if b.action_items:
        out += ["", "OTHERS' ACTION ITEMS"] + [f"- {a.who}: {a.item}" for a in b.action_items]
    out += ["", "--", _footer_line(b), "The full transcript is attached. Lines marked >> SARAS were spoken by the assistant."]
    return "\n".join(out) + "\n"


def _ul(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"


def to_html(b: Briefing) -> str:
    e = escape
    needs = _ul([
        f"<b>{e(n.who)}</b>: {e(n.ask)}" + (f'<br><i>"{e(n.quote)}"</i>' + (f" &mdash; {e(n.gloss)}" if n.gloss else "") if n.quote else "")
        for n in b.needs_you]) if b.needs_you else "<p>Nothing needs you.</p>"
    parts = [f"<h2>Needs you</h2>{needs}"]
    parts += [f"<p><i>{e(n)}</i></p>" for n in b.notes]
    if b.summary:
        parts.append("<h2>Summary</h2>" + _ul([e(x) for x in b.summary]))
    if b.said:
        parts.append("<h2>What Saras said</h2>" + _ul([e(_said_line(s)) for s in b.said]))
    if b.action_items:
        parts.append("<h2>Others' action items</h2>" + _ul([f"<b>{e(a.who)}</b>: {e(a.item)}" for a in b.action_items]))
    parts.append(f'<hr><p style="color:#666;font-size:12px">{e(_footer_line(b))}<br>The full transcript is attached. '
                 "Lines marked &gt;&gt; SARAS were spoken by the assistant.</p>")
    return ('<html><body style="font-family:Arial,sans-serif;max-width:640px;line-height:1.4">'
            f"<h1 style=\"font-size:20px\">{e(b.title)}</h1>" + "".join(parts) + "</body></html>")
