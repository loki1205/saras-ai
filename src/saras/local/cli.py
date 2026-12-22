"""The commands of Story 9: doctor, init, service, update, backup, restore. Called from saras.cli before settings are loaded,
because most of them must work when the settings are missing or half done."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from ..settings import ConfigError, load_settings
from .probes import Probes


def make_probes() -> Probes:  # tests replace this
    return Probes()


def config_path(args) -> Path:
    return Path(args.config or os.environ.get("SARAS_CONFIG") or "saras.toml")


def project_dir() -> Path:
    return Path.cwd()


def service_manager(args, probes: Probes):
    from .service import ServiceManager

    return ServiceManager(probes.os, project_dir(), config_path(args), probes.run)


def run_doctor_command(args) -> int:
    from .checks import FAIL, Ctx, Result
    from .doctor import exit_code, format_report, run_doctor

    probes = make_probes()
    try:
        settings = load_settings(args.config)
    except ConfigError as e:
        print(format_report([Result("Settings", FAIL, str(e), "Run `./setup.sh` (Linux, WSL) or `.\\setup.ps1` (Windows), then `saras init`.")]))
        return 1
    ctx = Ctx(settings, probes, config_path=config_path(args), project_dir=project_dir(), service_status=service_manager(args, probes).status)
    results = asyncio.run(run_doctor(ctx))
    print(format_report(results))
    return exit_code(results)


def run_local_command(args) -> int | None:
    """None when `args.command` is not one of ours."""
    c = args.command
    try:
        if c == "doctor":
            return run_doctor_command(args)
        if c == "init":
            from .wizard import run_init

            return run_init(args, make_probes(), config_path(args), project_dir())
        if c == "service":
            mgr = service_manager(args, make_probes())
            if args.service_command == "install":
                print(mgr.install())
            elif args.service_command == "uninstall":
                print(mgr.uninstall())
            else:
                st = mgr.status()
                print(f"Start on login: {'installed' if st.installed else 'not installed'}; {st.detail}")
            return 0
        if c == "migrate":
            from .maintenance import run_migrate

            print("Migrated: " + ", ".join(run_migrate(load_settings(args.config))))
            return 0
        if c == "update":
            from .maintenance import run_update

            return run_update(project_dir(), make_probes(), config_path(args))
        if c in ("backup", "restore"):
            from .maintenance import run_backup, run_restore

            settings = load_settings(args.config)
            if c == "backup":
                print(f"Backup written to {run_backup(settings, config_path(args), args.file)}")
            else:
                print(run_restore(settings, config_path(args), args.file, force=args.force))
            return 0
    except (ConfigError, ValueError, OSError) as e:
        print(f"saras: {e}", file=sys.stderr)
        return 1
    return None
