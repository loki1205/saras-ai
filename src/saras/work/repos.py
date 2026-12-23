"""The list of repos Saras may read, kept in saras.toml under [github] repos = [...]."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from ..settings import ConfigError

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def normalise(repo: str) -> str:
    r = repo.strip().removeprefix("https://github.com/").removesuffix(".git").strip("/")
    if not REPO_RE.match(r):
        raise ValueError(f"{repo!r} is not a repo name; use owner/name.")
    return r


def _same(a: str, b: str) -> bool:
    return a.lower() == b.lower()


def read_repos(path: Path) -> list[str]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return [str(x) for x in (data.get("github") or {}).get("repos", [])]


def write_repos(path: Path, repos: list[str]) -> None:
    """Rewrite only the `repos` line (or add it), leaving the rest of saras.toml as it is."""
    text = path.read_text(encoding="utf-8")
    line = "repos = [" + ", ".join(f'"{r}"' for r in repos) + "]"
    lines = text.splitlines()
    in_github = False
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith("["):
            in_github = s.split("#")[0].strip() == "[github]"
        elif in_github and re.match(r"repos\s*=", s):
            # a multi-line array: drop its continuation lines
            j = i
            while "]" not in lines[j].split("#")[0] and j + 1 < len(lines):
                j += 1
            lines[i:j + 1] = [line]
            break
    else:
        if any(ln.strip().split("#")[0].strip() == "[github]" for ln in lines):
            k = next(i for i, ln in enumerate(lines) if ln.strip().split("#")[0].strip() == "[github]")
            lines.insert(k + 1, line)
        else:
            lines += ["", "[github]", line]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tomllib.loads(path.read_text(encoding="utf-8"))  # never leave an invalid file behind


def config_file(config: str | None, env: dict[str, str] | None = None) -> Path:
    import os

    path = Path(config or (env if env is not None else os.environ).get("SARAS_CONFIG") or "saras.toml")
    if not path.is_file():
        raise ConfigError(f"No config file at {path}. Copy saras.example.toml to saras.toml first.")
    return path


def add_repo(path: Path, repo: str) -> list[str]:
    repo = normalise(repo)
    repos = read_repos(path)
    if not any(_same(repo, r) for r in repos):
        repos.append(repo)
        write_repos(path, repos)
    return repos


def remove_repo(path: Path, repo: str) -> list[str]:
    repo = normalise(repo)
    repos = read_repos(path)
    kept = [r for r in repos if not _same(repo, r)]
    if len(kept) == len(repos):
        raise ValueError(f"{repo} is not on the list.")
    write_repos(path, kept)
    return kept
