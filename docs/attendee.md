# Attendee setup

Saras joins meetings through [Attendee](https://github.com/attendee-labs/attendee), an open-source meeting-bot server that runs in Docker on your own computer. This page takes you from nothing to a Saras that can join a Google Meet call.

Pinned version: **Attendee v1.115.3** (`docker-compose.attendee.yml`). Saras was written against that version's API docs (`docs/realtime_audio.md`, `docs/signed_in_bots.md`, `docs/openapi.yml` in the Attendee repo). Do not bump the tag without re-running `pytest` and the live test.

> **Status of these instructions.** The compose file and steps below follow Attendee's published docs for that tag but have **not been run end to end** by the automated build (it has no Docker or Google account). The first person to follow them should fix anything that differs and record it here.

## 1. Prerequisites

- Docker Desktop (or Docker Engine with the compose plugin)
- Python 3.12 and `pip install -e ".[dev]"` in this repo
- Saras's own Google account (for signed-in joins, see step 5)

## 2. Create the Attendee secrets

Attendee needs two generated keys. `saras attendee up` creates them by itself the first time (it also builds Attendee and sets up its database), so usually there is nothing to do here. To do it by hand, from the repo root:

```bash
docker compose -f docker-compose.attendee.yml build          # fetches and builds Attendee v1.115.3 (a few minutes)
docker compose -f docker-compose.attendee.yml run --rm --no-deps app python init_env.py > .env.attendee
```

`.env.attendee` holds `CREDENTIALS_ENCRYPTION_KEY` and `DJANGO_SECRET_KEY`. It is git-ignored; never commit it. Back it up: if you lose `CREDENTIALS_ENCRYPTION_KEY`, the saved Google login in step 5 cannot be decrypted.

## 3. First start

```bash
docker compose -f docker-compose.attendee.yml up -d postgres redis
docker compose -f docker-compose.attendee.yml run --rm app python manage.py migrate
saras attendee up          # same as: docker compose -f docker-compose.attendee.yml up -d
```

Open <http://localhost:8000>, sign up, and sign in. **No email is sent** on your own computer: Attendee writes the confirmation link to its log. Get it with `docker compose -f docker-compose.attendee.yml logs app | grep confirm-email` and open the `http://localhost:8000/accounts/confirm-email/...` link it prints. `saras attendee down` stops everything (data stays in Docker volumes).

## 4. Create the API key

In the Attendee dashboard: **Settings → API Keys → Create API Key**. Copy it once (it is shown only once) and put it in `.env`:

```bash
cp .env.example .env
# edit .env:  ATTENDEE_API_KEY=<the key>
```

Then create your owner config:

```bash
cp saras.example.toml saras.toml   # fill in your name, email, time zone
```

The bot appears in meetings as `Saras (<your name>'s AI assistant)`.

## 5. Signed-in joins (Saras's Google account)

Signed-in mode makes Saras join as a real Google user, so nobody has to admit it. Attendee does this with **SAML SSO through a Google Workspace account**, not a plain password. This differs from "a free Google account": per Attendee's `signed_in_bots.md`, the account must be a **non-admin user in a Google Workspace on a paid plan, on a domain you own** (a subdomain of your own domain is fine). A free @gmail.com account cannot be used for signed-in mode.

Follow Attendee's steps for v1.115.3 (summarised; the upstream page is authoritative):

1. Create the Workspace and a non-admin user named after the bot (e.g. "Saras, <your name>'s assistant"). Sign in as that user once, finish the welcome flow, and set the language to English (United States) at <https://myaccount.google.com/personal-info>.
2. Generate a certificate and key: `openssl req -x509 -newkey rsa:2048 -keyout key.pem -out cert.pem -sha256 -days 3650 -nodes`
3. Admin Console → **Security → Set up single sign-on (SSO) with a third party IdP** → **Add SAML Profile** → **Legacy SSO profile**. Enable it, set the sign-in URL to `http://<your Attendee host>/bot_sso/google_meet_sign_in` and the sign-out URL to `.../bot_sso/google_meet_sign_out`, "Use a domain-specific issuer": yes, upload `cert.pem`. Google may require a public https hostname for the IdP URLs, so a purely local `localhost:8000` Attendee may not work for this step. This is the most likely place to need adjusting; record what worked below.
4. Assign the SSO profile to the bot user's organisational unit (Manage SSO profile assignments).
5. Attendee dashboard → **Settings → Bot Logins → Google Meet → Create Group → Add Login**: enter the bot user's email and upload `key.pem` and `cert.pem`.

Saras requests `google_meet_settings: {"use_login": true, "login_mode": "always"}` for signed-in joins.

**If you skip this step**, or the sign-in is refused, Saras falls back to guest mode automatically (logging why): it joins by name and waits in the lobby until someone clicks Admit. Use `--guest` to choose that on purpose.

## 6. Try it

```bash
saras join https://meet.google.com/abc-defg-hij            # streams captions; Ctrl-C or `saras leave` to leave
saras say hello.wav                                         # in another terminal, while joined
saras test-call https://meet.google.com/abc-defg-hij       # join, record 30 s, play a beep, leave
saras test-call <url> --guest --seconds 10 --wav hello.wav
```

`saras test-call` writes the recording to `recordings/test-call.wav` (git-ignored).

How Attendee reaches Saras: Saras runs a websocket server on port 8765 (`[realtime]` in `saras.toml`). The bot is told to connect to `ws://host.docker.internal:8765/audio/<random token>`; the compose file maps `host.docker.internal` so this works on Linux too. Allow Docker through your firewall for that port if you have one. Nothing here uses your microphone or speakers.

## 7. Live test

```bash
ATTENDEE_API_KEY=... SARAS_TEST_MEET_URL=https://meet.google.com/abc-defg-hij pytest -m live -s
```

Use a Meet link you control, and have a second person (or your own browser) in the call so there is audio and captions. The test is skipped when either variable is missing.

## Troubleshooting

- **`Cannot reach Attendee`**: run `saras attendee up` and check <http://localhost:8000>.
- **Bot joins but no audio arrives**: the bot cannot reach port 8765 on your computer. Check `[realtime] public_url` and your firewall.
- **Signed-in join falls back to guest**: the log line says why (`login_attempt_failed`, etc.). Check step 5.
- **Work meetings that bar outside accounts**: Saras falls back to guest and a colleague has to admit it.

## What worked (fill in on first real run)

_Nothing recorded yet. Add the exact steps and any deviations from the above after the first successful signed-in join._
