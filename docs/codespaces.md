# Run Saras in GitHub Codespaces (free Intel machine)

Attendee's bots run a Chrome built for Intel (amd64) processors. On an Apple Silicon Mac, Docker translates it
on the fly, so each bot takes about two minutes to start, fails in Meet's menus (`ui_element_not_found`) and drops
audio, which wrecks transcription. A Codespace is an Intel Linux machine in the cloud where the bots run natively.
Personal GitHub accounts get about 120 core-hours a month free: roughly 30 hours on this 4-core machine.

## Once: add your secrets

GitHub → your profile picture → **Settings → Codespaces → Secrets → New secret**. Add each value from your `.env`
and give it access to the `saras-ai` repository:

- `GEMINI_API_KEY`, `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`, `SARAS_SPEECH_SECRET` (needed)
- `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `SARAS_GITHUB_TOKEN` (optional)
- `SARAS_TOML`: paste the whole text of your `saras.toml` (optional, but saves a step)

Your cloned voice is already stored in Modal, so it needs nothing here. `ATTENDEE_API_KEY` is made for you.

## Start it

1. On the repository page: **Code → Codespaces → Create codespace on main** (or reopen the one you have).
   The first time, setup runs by itself (about 5 minutes) and ends with "Saras is installed."
2. In the Codespace's terminal:

```bash
git pull
saras attendee up      # first time about 10 minutes; makes the Attendee API key by itself
```

3. Write `update.md` (Yesterday: / Today: / Blockers: lines), then follow the runbook in [docs/demo.md](demo.md):
   `saras demo --rehearse`, then `saras demo <meet-link>`.

If the rehearsal says the Gemini key does not work: a wrong `GEMINI_API_KEY` secret is set. Personal Codespaces
secrets (github.com/settings/codespaces) win over the repository's; delete the wrong one there, then stop and
start the Codespace.

## Stop it

Codespaces stop by themselves after 30 minutes idle. To stop at once: **Code → Codespaces → ⋯ → Stop codespace**.
Stopped Codespaces keep their files; delete it when you are done to free the storage.
