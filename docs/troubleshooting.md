# Troubleshooting

Start with `saras doctor`. It checks everything below and prints the fix for each problem.

| Symptom | Likely cause and fix |
| --- | --- |
| `setup.sh` says something is MISSING | Install what it names, run it again |
| PowerShell will not run `setup.ps1` | `Set-ExecutionPolicy -Scope Process Bypass`, then run it again |
| doctor: Docker FAIL | Start Docker Desktop (Windows: it needs WSL2) or `sudo systemctl start docker` |
| doctor: Attendee FAIL, cannot reach | `saras attendee up`, then open http://localhost:8000 |
| doctor: Attendee FAIL, key refused | Create a new API key in Attendee (Settings, API Keys), `saras init --only attendee` |
| Bot joins but no audio | The bot cannot reach Saras's audio server. Check your firewall allows Docker to reach port 8765 on this computer (`realtime.port`). On Linux Saras listens on Docker's private bridge, not on your network |
| doctor: Gmail FAIL | Use an *app password* (2-Step Verification on), not the normal password |
| doctor: Gemini FAIL | New key at aistudio.google.com, `saras init --only gemini` |
| doctor: Modal FAIL | `modal token new`, `saras init --only modal`; `pip install -e ".[modal]"` if the package is missing |
| doctor: Saras's Google sign-in FAIL | `saras calendar connect`, signing in as **Saras's** account; check it is a test user on the OAuth consent screen |
| doctor: Staying awake WARN | `saras service install`, so Saras runs after login. A sleeping or powered-off computer misses meetings |
| Meeting missed | You get an email. Check `saras service status`; on a laptop, keep it plugged in and the lid open (or set the OS to not sleep on lid close) |
| Page does not open | `saras daemon` is not running, or `[ui] port` is taken (the daemon prints a warning) |
| `saras update` refuses | You changed a tracked file. Commit or stash it. `saras.toml`, `.env` and notes are never in the way |
| Something went wrong after an update | `saras restore ~/.saras/backups/before-update-<date>.zip --force` |

Where things live: settings in `saras.toml`, secrets in `.env` (both in the repo folder, git-ignored); notes, briefings and the schedule in `~/.saras/` (`SARAS_STATE_DIR`). `saras service` logs: Linux `journalctl --user -u saras`, macOS `~/.saras/daemon.log`, Windows the task's console window.

Uninstalling: `saras service uninstall`, `saras attendee down`, then delete the folder and `~/.saras`.
