"""Change one variable in .env, keeping every other line (and comment) as it is. The file is made readable by the owner only."""

from __future__ import annotations

import os
from pathlib import Path


def set_env(path: Path, key: str, value: str) -> None:
    if "\n" in value or "\r" in value:
        raise ValueError(f"{key} must be a single line.")
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    new = f"{key}={value}"
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s and not s.startswith("#") and s.partition("=")[0].strip() == key:
            lines[i] = new
            break
    else:
        # a commented example (`# KEY=...`) is left alone; the real line goes at the end
        lines.append(new)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:  # Windows
        pass
