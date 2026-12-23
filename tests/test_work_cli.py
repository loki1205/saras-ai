import dataclasses

from saras.cli import build_parser, main
from saras.work.notes import NotesStore


def setup(tmp_path, monkeypatch, extra=""):
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname = "Ada Example"\ntime_zone = "Europe/Oslo"\n' + extra, encoding="utf-8")
    monkeypatch.setenv("SARAS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SARAS_GITHUB_TOKEN", "")
    monkeypatch.chdir(tmp_path)
    return ["--config", str(cfg)]


def test_parser_has_story_4_commands():
    p = build_parser()
    assert p.parse_args(["prepare", "--for", "10:00"]).for_time == "10:00"
    assert p.parse_args(["note", "--blocker", "x"]).blocker
    assert p.parse_args(["note", "--clear", "3"]).clear == 3
    assert p.parse_args(["notes", "--days", "3"]).days == 3
    assert p.parse_args(["repos", "add", "a/b"]).repo == "a/b"
    assert p.parse_args(["context"]).command == "context"


def test_note_blocker_clear_and_list(tmp_path, monkeypatch, capsys):
    c = setup(tmp_path, monkeypatch)
    assert main(c + ["note", "deploy is waiting on infra"]) == 0
    assert main(c + ["note", "--blocker", "blocked on API keys"]) == 0
    assert main(c + ["notes"]) == 0
    out = capsys.readouterr().out
    assert "deploy is waiting on infra" in out and "[blocker, active]" in out
    assert main(c + ["note", "--clear", "2"]) == 0
    assert main(c + ["notes", "--days", "1"]) == 0
    assert "[blocker, cleared]" in capsys.readouterr().out
    assert main(c + ["note", "--clear", "1"]) == 1  # not a blocker
    assert main(c + ["note"]) == 1  # no text


def test_repos_commands(tmp_path, monkeypatch, capsys):
    c = setup(tmp_path, monkeypatch)
    assert main(c + ["repos", "list"]) == 0 and "No repos chosen" in capsys.readouterr().out
    assert main(c + ["repos", "add", "acme/api"]) == 0
    assert main(c + ["repos", "add", "acme/web"]) == 0
    assert capsys.readouterr().out.strip().splitlines()[-2:] == ["acme/api", "acme/web"]
    assert main(c + ["repos", "remove", "acme/api"]) == 0
    assert main(c + ["repos", "remove", "acme/zzz"]) == 1


def test_context_prints_notes_without_github(tmp_path, monkeypatch, capsys):
    c = setup(tmp_path, monkeypatch)
    main(c + ["note", "--blocker", "waiting on the signing certificate"])
    capsys.readouterr()
    assert main(c + ["context"]) == 0
    out = capsys.readouterr().out
    assert "waiting on the signing certificate" in out and "Active blockers" in out


def test_prepare_command_with_scripted_llm(tmp_path, monkeypatch, capsys):
    import saras.brain.llm as llm

    c = setup(tmp_path, monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    fake = llm.ScriptedLLM(default={"yesterday": "Ada Example fixed the login bug.", "today": "Ada Example is writing docs.", "blockers": "No blockers"})
    monkeypatch.setattr(llm, "GeminiLLM", lambda *a, **k: fake)
    assert main(c + ["prepare"]) == 0
    text = (tmp_path / "update.md").read_text(encoding="utf-8")
    assert "Yesterday: Ada Example fixed the login bug." in text and "Prepared by Saras" in text
    assert main(c + ["prepare"]) == 0  # second run: untouched file is just rewritten
    (tmp_path / "update.md").write_text(text + "\nmy edit", encoding="utf-8")
    assert main(c + ["prepare"]) == 0 and "has your edits" in capsys.readouterr().out
    assert main(c + ["prepare", "--for", "bad"]) == 1
