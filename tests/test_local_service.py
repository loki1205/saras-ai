import os
import plistlib
import xml.etree.ElementTree as ET

import pytest

from saras import cli
from saras.local import cli as local_cli
from saras.local.service import ServiceManager
from saras.settings import ConfigError
from tests.fake_probes import FakeProbes


class Runner:
    def __init__(self, results=None):
        self.calls, self.results = [], results or {}

    def __call__(self, args):
        self.calls.append(args)
        for k, v in self.results.items():
            if k in " ".join(args):
                return v
        return 0, ""


@pytest.fixture
def proj(tmp_path):
    d = tmp_path / "my saras"
    d.mkdir()
    (d / "saras.toml").write_text('[owner]\nname = "Ada"\n', encoding="utf-8")
    return d


def mgr(os_name, proj, tmp_path, run=None):
    return ServiceManager(os_name, proj, proj / "saras.toml", run or Runner(), home=tmp_path / "home", python="/venv/bin/python", uid=1000)


@pytest.mark.skipif(os.name != "posix", reason="a systemd unit holds a Linux path; quoting a Windows path is not meaningful")
def test_linux_unit_install_status_uninstall(proj, tmp_path):
    run = Runner({"is-active": (0, "active\n")})
    m = mgr("linux", proj, tmp_path, run)
    assert not m.status().installed
    m.install()
    text = m.unit_path.read_text(encoding="utf-8")
    assert f'WorkingDirectory="{proj.resolve()}"' in text and "saras.cli" in text and "daemon" in text
    assert "WantedBy=default.target" in text and "Restart=on-failure" in text
    assert ["systemctl", "--user", "enable", "--now", "saras.service"] in run.calls
    st = m.status()
    assert st.installed and st.running
    m.uninstall()
    assert not m.unit_path.exists()
    assert ["systemctl", "--user", "disable", "--now", "saras.service"] in run.calls


def test_linux_installed_but_stopped(proj, tmp_path):
    m = mgr("linux", proj, tmp_path, Runner({"is-active": (3, "inactive\n")}))
    m.install()
    st = m.status()
    assert st.installed and not st.running


def test_mac_plist(proj, tmp_path):
    run = Runner()
    m = mgr("mac", proj, tmp_path, run)
    m.install()
    plist = plistlib.loads(m.plist_path.read_bytes())
    assert plist["RunAtLoad"] and plist["ProgramArguments"][-1] == "daemon" and plist["WorkingDirectory"] == str(proj.resolve())
    assert ["launchctl", "bootstrap", "gui/1000", str(m.plist_path)] in run.calls
    assert m.status().running
    m.uninstall()
    assert not m.plist_path.exists() and ["launchctl", "bootout", "gui/1000/dev.saras.daemon"] in run.calls


def test_windows_task_xml_and_commands(proj, tmp_path):
    run = Runner()
    m = mgr("windows", proj, tmp_path, run)
    root = ET.fromstring(m.task_xml().replace('encoding="UTF-16"', ""))
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    assert root.find(".//t:LogonTrigger", ns) is not None
    assert root.find(".//t:Exec/t:WorkingDirectory", ns).text == str(proj.resolve())
    assert "daemon" in root.find(".//t:Exec/t:Arguments", ns).text
    assert root.find(".//t:RunLevel", ns).text == "LeastPrivilege"  # no administrator rights
    m.install()
    assert run.calls[0][:4] == ["schtasks", "/Create", "/TN", "Saras"]
    m.uninstall()
    assert ["schtasks", "/End", "/TN", "Saras"] in run.calls and ["schtasks", "/Delete", "/TN", "Saras", "/F"] in run.calls


def test_windows_status(proj, tmp_path):
    assert not mgr("windows", proj, tmp_path, Runner({"/Query": (1, "ERROR")})).status().installed
    st = mgr("windows", proj, tmp_path, Runner({"/Query": (0, "Status: Running")})).status()
    assert st.installed and st.running


def test_install_failure_is_explained(proj, tmp_path):
    m = mgr("linux", proj, tmp_path, Runner({"daemon-reload": (1, "Failed to connect to bus")}))
    with pytest.raises(ConfigError, match="Failed to connect"):
        m.install()


def test_install_needs_a_config(tmp_path):
    m = ServiceManager("linux", tmp_path, tmp_path / "nope.toml", Runner(), home=tmp_path)
    with pytest.raises(ConfigError, match="saras init"):
        m.install()


def test_cli_service_commands(proj, tmp_path, monkeypatch, capsys):
    run = Runner({"is-active": (0, "active")})
    p = FakeProbes()
    p.run = run
    monkeypatch.setattr(local_cli, "make_probes", lambda: p)
    monkeypatch.setattr(local_cli, "project_dir", lambda: proj)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    cfg = str(proj / "saras.toml")
    assert cli.main(["--config", cfg, "service", "install"]) == 0
    assert cli.main(["--config", cfg, "service", "status"]) == 0
    assert "installed" in capsys.readouterr().out
    assert cli.main(["--config", cfg, "service", "uninstall"]) == 0
