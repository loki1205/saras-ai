import pytest

from saras.logs import RedactFilter
from saras.settings import ConfigError, load_settings

TOML = """
[owner]
name = "Grace Hopper"
email = "grace@example.com"
time_zone = "America/New_York"
display_names = ["Grace", "Amazing Grace"]
[meetings]
max_minutes = 45
"""


def test_loads_owner_and_secret(tmp_path):
    cfg = tmp_path / "saras.toml"
    cfg.write_text(TOML, encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("ATTENDEE_API_KEY=from-file\n", encoding="utf-8")
    s = load_settings(cfg, env={}, env_file=env)
    assert s.owner.name == "Grace Hopper"
    assert s.owner.display_names == ("Grace", "Amazing Grace")
    assert s.max_meeting_minutes == 45
    assert s.attendee_api_key == "from-file"
    assert s.owner.bot_display_name == "Saras (Grace Hopper's AI assistant)"
    assert "Grace Hopper's AI assistant" in s.owner.announcement
    assert "from-file" not in repr(s)


def test_environment_beats_env_file(tmp_path):
    cfg = tmp_path / "saras.toml"
    cfg.write_text(TOML, encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("ATTENDEE_API_KEY=file\n", encoding="utf-8")
    assert load_settings(cfg, env={"ATTENDEE_API_KEY": "real"}, env_file=env).attendee_api_key == "real"


def test_missing_config_and_owner(tmp_path):
    with pytest.raises(ConfigError, match="saras.example.toml"):
        load_settings(tmp_path / "nope.toml", env={}, env_file=tmp_path / ".env")
    cfg = tmp_path / "saras.toml"
    cfg.write_text("[meetings]\nmax_minutes = 5\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="owner"):
        load_settings(cfg, env={}, env_file=tmp_path / ".env")


def test_api_key_required_only_when_asked(tmp_path):
    cfg = tmp_path / "saras.toml"
    cfg.write_text(TOML, encoding="utf-8")
    s = load_settings(cfg, env={}, env_file=tmp_path / ".env")
    with pytest.raises(ConfigError, match="ATTENDEE_API_KEY"):
        s.require_api_key()


def test_redact_filter():
    import logging

    rec = logging.LogRecord("x", logging.INFO, "", 0, "key is %s", ("sekret",), None)
    RedactFilter(["sekret"]).filter(rec)
    assert "sekret" not in rec.getMessage()


def test_eval_capture_is_off_by_default_and_read_from_config(tmp_path):
    from saras.settings import load_settings
    cfg = tmp_path / "saras.toml"
    cfg.write_text('[owner]\nname="Ada"\n', encoding="utf-8")
    assert load_settings(cfg, env={}, env_file=tmp_path / "none").eval_capture is False
    cfg.write_text('eval_capture = true\n[owner]\nname="Ada"\n', encoding="utf-8")
    assert load_settings(cfg, env={}, env_file=tmp_path / "none").eval_capture is True
