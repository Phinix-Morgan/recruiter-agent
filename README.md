# Recruitment Agent

Flask app that screens incoming resumes (via a Gmail inbox and/or a public
upload form) using Gemini, auto-classifies applicants as approved/rejected,
auto-sends rejection emails, and holds acceptance emails for one-click human
approval.

## How it works

1. Resumes arrive two ways:
   - Someone emails your recruiting Gmail inbox with a PDF/DOCX attached
   - Someone fills out `/apply` on this app and uploads their resume
2. Gemini reads the resume text against your job criteria (set in `.env`)
   and returns a 0–100 match score + reasoning.
3. Score >= `MIN_SCORE_TO_ADVANCE` → applicant goes to **Approved (pending)**.
   Nothing is emailed yet — it waits in the dashboard for you to click
   **Approve**, which sends the acceptance email.
4. Score below the threshold → **rejected**. By default this auto-sends a
   rejection email immediately. Set `AUTO_SEND_REJECTIONS=false` in `.env`
   if you want to approve rejections too — they'll show up in a separate
   queue on the dashboard.
5. `/approved-list` and `/rejected-list` are read-only reference views of
   everyone in each bucket, sent or not.

## Checklist: what you must replace before this runs

Everything below is a placeholder in the repo as delivered. Nothing will
work until these are real:

| # | What | Where | Replace with |
|---|------|-------|---------------|
| 1 | `.env` file | doesn't exist yet | `cp .env.example .env`, then edit it |
| 2 | `GEMINI_API_KEY` | `.env` | Real key from https://aistudio.google.com/apikey |
| 3 | `credentials.json` | `instance/` folder (you create this file) | OAuth client JSON downloaded from Google Cloud Console — see step 3 below |
| 4 | `RECRUITER_EMAIL` | `.env` | The actual Gmail address you're using to send/receive |
| 5 | `RECRUITER_NAME` | `.env` | Name shown as the email sender, e.g. "Acme Recruiting" |
| 6 | `JOB_TITLE`, `JOB_DESCRIPTION`, `REQUIRED_SKILLS` | `.env` | Your actual role details — this is literally what Gemini screens against |
| 7 | `MIN_SCORE_TO_ADVANCE` | `.env` | Optional to change now — default (65) is a reasonable starting cutoff |
| 8 | `SECRET_KEY` | `.env` | Any random string (used for Flask sessions/flash messages) |

Everything else (`app.py`, `models.py`, `services/*`, templates) is
functional code, not something you edit to "fill in" — you only touch those
if you want to change behavior (e.g. add auth, change email wording).

`token.json` is **not** something you create — it's generated automatically
the first time you authorize via the browser popup in step 3.

You'll know you're good to go once `uv run python app.py` starts without
errors and http://localhost:5000/ loads the dashboard.

## 1. Install dependencies with uv

This project ships a `pyproject.toml` and `uv.lock`, so setup is one command
(uv creates and manages the virtualenv for you — no manual `venv` step):

```bash
cd recruitment-agent
uv sync
```

Every subsequent command below is run through `uv run ...` so it uses that
managed environment automatically — you don't need to activate anything.

If you don't have `uv` yet: `curl -LsSf https://astral.sh/uv/install.sh | sh`
(or `pip install uv`).

## 2. Get a Gemini API key

1. Go to https://aistudio.google.com/apikey
2. Create an API key
3. Copy `.env.example` to `.env`: `cp .env.example .env`
4. Paste the key into `GEMINI_API_KEY` in `.env`

## 3. Set up Gmail access (for fetching + sending — no IMAP needed)

This app uses the **Gmail API**, not IMAP/SMTP. One OAuth setup covers both
reading incoming resumes and sending decision emails, which is why there's
no separate IMAP host/port/app-password to configure.

1. Go to https://console.cloud.google.com/ and create a project (or reuse one)
2. Enable the **Gmail API**: APIs & Services → Library → search "Gmail API" → Enable
3. Configure the OAuth consent screen (APIs & Services → OAuth consent screen)
   — choose "External," fill in the basic app info, and add your own Gmail
   address as a test user (this keeps it in testing mode, which is fine for
   personal/internal use)
4. Create credentials: APIs & Services → Credentials → Create Credentials →
   OAuth client ID → Application type: **Desktop app**
5. Download the resulting JSON and save it as `credentials.json` inside the
   `instance/` folder (create that folder if it doesn't exist: `mkdir instance`)
6. Set `RECRUITER_EMAIL` in `.env` to the Gmail address you'll use to send/receive

The **first time** you click "Check inbox" or send an email, a browser
window opens asking you to log into that Gmail account and grant permission.
After that it caches a `token.json` in `instance/` and won't ask again
until the token is revoked.

> This relies on a local browser popping up (`run_local_server`), so it's
> built for running on your own machine. If you deploy this to a headless
> server later, that step needs to change — ask me when you get there.

## 4. Configure your job criteria

Edit these in `.env` — this is what Gemini scores every resume against:
- `JOB_TITLE`
- `JOB_DESCRIPTION`
- `REQUIRED_SKILLS`
- `MIN_SCORE_TO_ADVANCE` (0–100 cutoff — start around 60–70 and tune based on results)

## 5. Run it

```bash
uv run python app.py
```

- Dashboard: http://localhost:5000/
- Public apply form: http://localhost:5000/apply
- Approved list: http://localhost:5000/approved-list
- Rejected list: http://localhost:5000/rejected-list

Click **"Check inbox for new resumes"** on the dashboard any time to pull
new applications from Gmail. To automate that instead of clicking a button,
add APScheduler and poll every few minutes — ask me if you want that wired in.

## Notes / things worth knowing

- Applicant data lives in a local SQLite DB at `instance/recruitment.db`.
- Uploaded resume files are also saved to `instance/resumes/` for your own records.
- The Gmail inbox check only looks at **unread** emails carrying the `GMAIL_LABEL`
  label (default "Applications") with PDF/DOCX attachments, and marks them read
  once successfully processed — so nothing gets double-counted, and a failed
  item stays unread for automatic retry next check.
- If Gemini can't confidently extract a name/email from the resume text,
  it falls back to whatever was on the upload form or the email's "From"
  header.
- This is an MVP: no login/auth is on the dashboard routes. Since it can
  send emails on your behalf, don't deploy it publicly without adding
  authentication first (e.g. Flask-Login) — happy to add that next.

## Deploying to Render with Docker

The repo ships a `Dockerfile` and `render.yaml`. The one thing that's genuinely
different about a server deploy: **there's no browser on Render to complete
the Gmail OAuth popup.** So you authenticate once on your own machine, then
hand the server the resulting token instead of it logging in itself.

### 1. Generate your token locally first (if you haven't already)

```bash
uv run python app.py
```
Open the dashboard, click "Check inbox," complete the Google login in the
browser popup. This creates `instance/token.json` and you'll also have
`instance/credentials.json` from the earlier OAuth client setup.

### 2. Push this repo to GitHub

`credentials.json`, `token.json`, `.env`, and `instance/` are already
excluded via `.dockerignore` and should also be in your `.gitignore` —
**never commit these.** They go into Render as environment variables instead
(step 4).

### 3. Create the Render service

- Render dashboard → New → **Blueprint** → point it at your repo. Render
  will read `render.yaml` and set up the service, disk, and env var slots
  automatically.
- Alternatively: New → **Web Service** → Docker runtime → point at the repo
  (skip the blueprint and configure the pieces below manually).

### 4. Set environment variables (Render dashboard → Environment)

| Variable | Value |
|---|---|
| `GEMINI_API_KEY` | your real key |
| `JOB_TITLE`, `JOB_DESCRIPTION`, `REQUIRED_SKILLS` | your role details |
| `RECRUITER_NAME`, `RECRUITER_EMAIL` | your sender identity |
| `GMAIL_CREDENTIALS_JSON` | paste the **entire contents** of your local `instance/credentials.json` |
| `GMAIL_TOKEN_JSON` | paste the **entire contents** of your local `instance/token.json` |

`SECRET_KEY` is auto-generated by the blueprint. `GMAIL_MODEL`, `GMAIL_LABEL`,
`AUTO_SEND_REJECTIONS`, `MIN_SCORE_TO_ADVANCE` already have sensible defaults
in `render.yaml` — override any of them if you want.

On first boot, the app writes those two JSON env vars out to
`instance/credentials.json` / `instance/token.json` on the persistent disk
(see `_bootstrap_from_env` in `services/gmail_service.py`), and from then on
behaves exactly like the local version — including refreshing the token
automatically when it expires, writing the refreshed one back to that same
disk file so it survives restarts.

### 5. Attach a persistent disk

The blueprint already does this (`/app/instance`, 1GB). If you're setting
the service up manually instead, add a disk mounted at `/app/instance` —
without it, your SQLite database *and* the bootstrapped Gmail credentials
get wiped on every redeploy, since Render's container filesystem is
otherwise ephemeral.

### 6. Deploy and verify

Once it's live, hit `https://your-service.onrender.com/` — it should load
the dashboard. Click "Check inbox" to confirm Gmail auth is working without
needing any browser interaction on the server side.

> Reminder: there's still no login on the dashboard routes (see note above).
> A public Render URL that can send email on your behalf without auth is a
> real risk — say the word and I'll add basic auth or Flask-Login before
> you share the link with anyone.
