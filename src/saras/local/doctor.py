"""`saras doctor`: run every check, print what is fine and how to fix what is not."""

from __future__ import annotations

import asyncio

from .checks import ALL, FAIL, OK, SKIP, WARN, Ctx, Result

MARK = {OK: "[ ok ]", WARN: "[warn]", FAIL: "[FAIL]", SKIP: "[skip]"}


async def run_doctor(ctx: Ctx, checks=None) -> list[Result]:
    async def one(fn):
        try:
            return await fn(ctx)
        except Exception as e:  # a broken check must not hide the others
            return Result(fn.__name__.removeprefix("check_"), FAIL, f"the check itself failed: {type(e).__name__}: {e}", "Run `saras doctor` again; if it repeats, file an issue.")

    return list(await asyncio.gather(*(one(f) for f in (checks or ALL))))


def format_report(results: list[Result]) -> str:
    lines = []
    for r in results:
        lines.append(f"{MARK[r.status]} {r.name}" + (f": {r.detail}" if r.detail else ""))
        if r.status in (FAIL, WARN, SKIP) and r.fix:
            lines.append(f"         fix: {r.fix}")
    bad = sum(r.status == FAIL for r in results)
    warn = sum(r.status == WARN for r in results)
    lines.append("")
    lines.append("Everything is green." if not bad and not warn else
                 f"{bad} problem(s) and {warn} warning(s)." + (" Fix the problems above, then run `saras doctor` again." if bad else ""))
    return "\n".join(lines)


def exit_code(results: list[Result]) -> int:
    return 1 if any(r.status == FAIL for r in results) else 0
