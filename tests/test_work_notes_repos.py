from datetime import UTC, datetime, timedelta

import pytest

from saras.settings import ConfigError, load_settings
from saras.work.notes import NotesStore
from saras.work.repos import add_repo, normalise, read_repos, remove_repo
from saras.work.window import update_window

T0 = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


def test_notes_add_list_and_window(tmp_path):
    s = NotesStore(tmp_path / "n.db")
    s.add("old note", now=T0 - timedelta(days=20))
    a = s.add("deploy is waiting on infra", now=T0 - timedelta(days=1))
    assert [n.text for n in s.recent(14, now=T0)] == ["deploy is waiting on infra"]
    assert s.get(a.id).created == a.created and not a.blocker
    with pytest.raises(ValueError):
        s.add("   ")


def test_notes_persist_between_runs(tmp_path):
    NotesStore(tmp_path / "n.db").add("kept", now=T0)
    assert [n.text for n in NotesStore(tmp_path / "n.db").recent(30, now=T0)] == ["kept"]


def test_blocker_stays_active_until_cleared_even_when_old(tmp_path):
    s = NotesStore(tmp_path / "n.db")
    b = s.add("blocked on API keys", blocker=True, now=T0 - timedelta(days=40))
    assert [x.id for x in s.active_blockers()] == [b.id]
    cleared = s.clear(b.id, now=T0)
    assert cleared.cleared is not None and s.active_blockers() == []
    with pytest.raises(ValueError):
        s.clear(b.id)
    plain = s.add("plain")
    with pytest.raises(ValueError):
        s.clear(plain.id)
    with pytest.raises(ValueError):
        s.clear(999)


TOML = '[owner]\nname = "Ada"\n\n[brain]\nmodel = "m"  # keep\n'


def test_repos_add_remove_list_keeps_rest_of_config(tmp_path):
    p = tmp_path / "saras.toml"
    p.write_text(TOML, encoding="utf-8")
    assert add_repo(p, "acme/api") == ["acme/api"]
    assert add_repo(p, "https://github.com/acme/web.git") == ["acme/api", "acme/web"]
    assert add_repo(p, "ACME/api") == ["acme/api", "acme/web"]  # no duplicates
    assert 'model = "m"  # keep' in p.read_text(encoding="utf-8")
    assert remove_repo(p, "acme/api") == ["acme/web"]
    assert read_repos(p) == ["acme/web"]
    with pytest.raises(ValueError):
        remove_repo(p, "acme/nope")
    with pytest.raises(ValueError):
        normalise("not a repo")


def test_repos_replace_existing_multiline_array(tmp_path):
    p = tmp_path / "saras.toml"
    p.write_text('[owner]\nname = "Ada"\n[github]\nrepos = [\n  "a/b", # x\n  "c/d",\n]\nuser = "ada"\n', encoding="utf-8")
    add_repo(p, "e/f")
    assert read_repos(p) == ["a/b", "c/d", "e/f"]
    assert 'user = "ada"' in p.read_text(encoding="utf-8")


def test_settings_load_work_options(tmp_path):
    p = tmp_path / "saras.toml"
    p.write_text(TOML + '[github]\nrepos = ["acme/api"]\nuser = "ada-e"\n[work]\nworking_days = ["mon", "tue", "thu"]\n', encoding="utf-8")
    s = load_settings(p, env={"SARAS_GITHUB_TOKEN": "ghp_secret"}, env_file=tmp_path / "none")
    assert s.github_repos == ("acme/api",) and s.github_user == "ada-e" and s.working_days == (0, 1, 3)
    assert "ghp_secret" in s.secrets and "ghp_secret" not in repr(s)
    p.write_text(TOML + '[work]\nworking_days = ["funday"]\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(p, env={}, env_file=tmp_path / "none")


def test_window_monday_covers_friday_to_sunday():
    mon = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
    start, end = update_window(mon)
    assert start == datetime(2026, 12, 18, 0, 0, tzinfo=UTC) and end == mon  # Friday 00:00


def test_window_midweek_and_custom_days():
    wed = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
    assert update_window(wed)[0].day == 22
    # Tue-Sat week: on Tuesday the last working day was Saturday
    tue = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    assert update_window(tue, (1, 2, 3, 4, 5))[0].day == 19
    # a Sunday looks back to Friday
    assert update_window(datetime(2026, 12, 20, 9, 0, tzinfo=UTC))[0].day == 18
