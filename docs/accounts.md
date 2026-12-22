# Account setup guides

Saras uses your own accounts. Nothing is shared with anyone else. `saras init` asks for each of these in turn and checks it; this page says how to create them. All of them are free or capped as described.

## Saras's Google account

A separate, free Google account for Saras (for example "Saras, Ada's assistant"). It does three things: people **invite it** to meetings (so it appears on its own calendar), it **sends your briefings** (Gmail), and it can join Meet.

1. Create the account at https://accounts.google.com/signup. Google may ask for a phone number.
2. Calendar: create an OAuth client so Saras can read that calendar.
   1. https://console.cloud.google.com, create a project (free).
   2. APIs and services, Library: enable the **Google Calendar API**.
   3. OAuth consent screen: choose *External* and add **Saras's account as a test user**. (An app in testing mode only lets listed test users sign in.)
   4. Credentials, Create credentials, **OAuth client ID**, type **Desktop app**. Download the JSON file.
3. In `saras init` (step `google`) give the path of that file. A browser opens; sign in as **Saras's** account, not yours, and allow calendar access. Saras stores only a refresh token, readable by you alone, in `~/.saras/`.

## Gmail app password

Briefings are sent from Saras's Gmail with an *app password*, never the normal password.

1. Sign in as Saras's account at https://myaccount.google.com/security and turn on **2-Step Verification**.
2. Open https://myaccount.google.com/apppasswords, create one named "Saras" (16 characters).
3. `saras init` (step `gmail`): Saras's address and that password.

## Gemini (paid tier, with a budget alert)

1. https://aistudio.google.com/apikey: **Create API key**.
2. Turn on **billing** for that key's Google Cloud project. The paid tier is the one where your meeting content is not used to train models. Cost is a few cents per meeting.
3. In Google Cloud, Billing, **Budgets and alerts**: create a budget of about **$5** with email alerts. (Saras also stops talking at `brain.cost_cap_usd` per meeting.)
4. `saras init` (step `gemini`) with the key.

## Modal (with a spending limit)

Speech (listening and your cloned voice) runs on a GPU in **your** Modal account.

1. Sign up at https://modal.com (Starter plan).
2. **Add a card.** This raises the free monthly credit from $5 to $30. It is not charged while you stay inside the credit.
3. Settings, Usage and billing: **set a workspace spending limit**, so nothing beyond the free credit can ever be charged. Saras also refuses to start the GPU once its own estimate for the month reaches `speech.monthly_limit_usd` ($25 by default).
4. Create a token: `modal token new` (or Settings, API tokens). Give the token id and secret to `saras init` (step `modal`). It also makes the shared secret between Saras and your Modal app for you.

No GPU or Modal account? `saras attend ... --local` (`pip install -e ".[local]"`) runs speech on your laptop with a generic voice.

## GitHub token (read-only)

1. https://github.com/settings/personal-access-tokens/new, a **fine-grained** token.
2. Repository access: **only select repositories**: the ones Saras may read.
3. Permissions, all **Read-only**: Contents, Pull requests, Issues, Metadata.
4. Organisation repositories may need the organisation to approve the token.
5. `saras init` (step `github`): the token, then the repos as `owner/name`.

## Your voice sample

10 to 30 seconds of you talking normally, in a quiet room (WAV or MP3). `saras init` (step `voice`) uploads it to a private volume in your Modal account, or use the Voice page of your review page (it can record in the browser).
