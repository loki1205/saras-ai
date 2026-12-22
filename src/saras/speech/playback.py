"""Play a WAV on this computer with whatever player is installed."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def play_wav(path: Path) -> bool:
    for cmd in (["afplay"], ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"], ["aplay", "-q"]):
        if shutil.which(cmd[0]):
            subprocess.run([*cmd, str(path)], check=False)
            return True
    return False
