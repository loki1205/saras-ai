"""Change one setting in saras.toml, leaving the rest of the file (comments included) as it is."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path


def literal(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(literal(v) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)  # a JSON string is a valid TOML basic string


def _header(line: str) -> str | None:
    s = line.split("#")[0].strip()
    return s if s.startswith("[") and s.endswith("]") else None


def set_value(path: Path, section: str | None, key: str, value) -> None:
    """`section` is the table name (`brain`) or None for a top-level key. Never leaves an invalid file behind."""
    original = path.read_text(encoding="utf-8")
    lines = original.splitlines()
    new = f"{key} = {literal(value)}"
    here: str | None = None
    first_table = next((i for i, ln in enumerate(lines) if _header(ln)), len(lines))
    for i, ln in enumerate(lines):
        if (h := _header(ln)) is not None:
            here = h.strip("[]").strip()
        elif here == section and re.match(rf"{re.escape(key)}\s*=", ln.strip()):
            j = i
            while ("[" in ln.split("=", 1)[1].split("#")[0] and not _closed(lines[i:j + 1])) and j + 1 < len(lines):
                j += 1
            lines[i:j + 1] = [new]
            break
    else:
        if section is None:
            lines.insert(first_table, new)
            if first_table < len(lines) - 1:
                lines.insert(first_table + 1, "")
        else:
            at = next((i for i, ln in enumerate(lines) if _header(ln) == f"[{section}]"), None)
            if at is None:
                lines += ["", f"[{section}]", new]
            else:
                lines.insert(at + 1, new)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError:
        path.write_text(original, encoding="utf-8")
        raise ValueError(f"{key} could not be written to {path.name}") from None


def _closed(chunk: list[str]) -> bool:
    text = " ".join(c.split("#")[0] for c in chunk)
    return text.count("[") <= text.count("]")
