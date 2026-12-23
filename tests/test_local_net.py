import dataclasses

from saras.local.net import is_exposed, resolve_bind_host
from saras.settings import Settings, load_settings


def test_auto_is_localhost_off_linux():
    assert resolve_bind_host("auto", "win32") == "127.0.0.1"
    assert resolve_bind_host("auto", "darwin") == "127.0.0.1"


def test_auto_on_linux_uses_docker_bridge_or_localhost():
    assert resolve_bind_host("auto", "linux", bridge_ip=lambda: "172.17.0.1") == "172.17.0.1"
    assert resolve_bind_host("auto", "linux", bridge_ip=lambda: "") == "127.0.0.1"


def test_explicit_host_is_kept_and_exposure_is_detected():
    assert resolve_bind_host("10.1.2.3", "linux") == "10.1.2.3"
    assert is_exposed("0.0.0.0") and not is_exposed("127.0.0.1")


def test_default_setting_never_exposes_the_network(owner):
    assert not is_exposed(resolve_bind_host(Settings(owner=owner).realtime_host, "linux", bridge_ip=lambda: ""))


def test_host_setting_read_from_toml(tmp_path):
    p = tmp_path / "saras.toml"
    p.write_text('[owner]\nname = "A"\n[realtime]\nhost = "127.0.0.1"\n', encoding="utf-8")
    assert load_settings(p, env={}, env_file=tmp_path / "none").realtime_host == "127.0.0.1"
