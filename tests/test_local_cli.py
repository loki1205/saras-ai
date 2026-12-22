import pytest

from saras import cli
from saras.local import cli as local_cli
from tests.fake_probes import FakeProbes, good_http


@pytest.fixture
def probes(monkeypatch):
    p = good_http(FakeProbes())
    monkeypatch.setattr(local_cli, "make_probes", lambda: p)
    return p


def test_doctor_without_settings_explains_what_to_do(tmp_path, probes, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SARAS_CONFIG", raising=False)
    assert cli.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "No config file" in out and "setup.sh" in out


def test_doctor_runs_with_settings_and_fails_on_missing_keys(tmp_path, probes, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname = "Ada"\nemail = "ada@example.com"\n')
    monkeypatch.setenv("SARAS_STATE_DIR", str(tmp_path / "state"))
    for k in ("GEMINI_API_KEY", "ATTENDEE_API_KEY", "SARAS_GITHUB_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    assert cli.main(["--config", str(cfg), "doctor"]) == 1
    out = capsys.readouterr().out
    assert "[FAIL] Gemini" in out and "fix:" in out
