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
  once every attachment is successfully processed — so nothing gets
  double-counted, and a failed attachment stays unread for automatic retry.
- Each Gmail attachment is tracked independently. An email with several resume
  attachments creates one applicant per attachment, and an already-processed
  attachment is skipped without rerunning evaluation or sending another email.
- If Gemini can't confidently extract a name/email from the resume text,
  it falls back to whatever was on the upload form or the email's "From"
  header.
- Only top-level MIME attachments are inspected. Resumes nested inside another
  multipart part are not supported and will stay unread for manual review.
- This is an MVP: no login/auth is on the dashboard routes. Since it can
  send emails on your behalf, don't deploy it publicly without adding
  authentication first (e.g. Flask-Login) — happy to add that next.

## Gmail role routing

Set `GMAIL_ROLE_MAP_JSON` to route incoming Gmail applications to a role. The
value is a JSON object with optional `recipients` and `labels` sections. Every
value must be a valid role slug from `services/roles.py` or `ROLES_FILE`.

```dotenv
GMAIL_ROLE_MAP_JSON={"recipients":{"backend-jobs@example.com":"backend-developer"},"labels":{"Applications/Backend":"backend-developer","Applications/Frontend":"frontend-developer","Applications/Product":"product-manager"}}
```

Behavior:

- Recipient addresses are matched first, using `To`, `Cc`, `Delivered-To`, and
  `X-Original-To` (not `From`). Matching is exact after trimming/lowercasing;
  plus-addresses and aliases are not expanded. Labels are used only when no
  recipient matches.
- An exact single-role match creates a normal evaluation. Multiple distinct
  roles from the same source are **ambiguous**: no role is guessed, label
  fallback is not used after an ambiguous recipient match, and the applicant is
  stored as `needs_review` with an explanation.
- No match also stores `needs_review`; it never falls back to the legacy
  single-job screening flow.
- Configured label names are added to the Gmail search query. Without extra
  labels the existing `GMAIL_LABEL` query is unchanged.
- Invalid JSON, unknown role slugs, and duplicate keys after normalization
  prevent the app from starting instead of silently disabling routing.
- If Gmail does not provide an attachment ID, a deterministic fallback is used:
  `fallback:<message_id>:<top-level-part-index>:<sha256>`. Identical files in
  different parts remain distinct. If message content or part order changes,
  the same attachment may be processed as a new record rather than merged.
- An email's role mapping applies to all of its attachments.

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
| `GMAIL_ROLE_MAP_JSON` | optional recipient/label-to-role mapping (see above) |
| `GMAIL_CREDENTIALS_JSON` | paste the **entire contents** of your local `instance/credentials.json` |
| `GMAIL_TOKEN_JSON` | paste the **entire contents** of your local `instance/token.json` |

`SECRET_KEY` is auto-generated by the blueprint. `GEMINI_MODEL`, `GMAIL_LABEL`,
`AUTO_SEND_REJECTIONS`, `MIN_SCORE_TO_ADVANCE` already have sensible defaults
in `render.yaml` — override any of them if you want. `GMAIL_ROLE_MAP_JSON` is
blank by default, so set it if you want automatic Gmail role assignment.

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



<div align="center">

# 🤖 Recruiter Agent

### AI-Powered Recruitment Automation Platform

Automatically screen resumes with Gemini, manage applicants, integrate with Gmail, and keep humans in control of hiring decisions.

<br>

![Python](https://img.shields.io/badge/Python-3.10+-181717?style=for-the-badge&logo=python)
![Flask](https://img.shields.io/badge/Flask-3.0-181717?style=for-the-badge&logo=flask)
![Gemini](https://img.shields.io/badge/Gemini-AI-181717?style=for-the-badge&logo=google)
![SQLite](https://img.shields.io/badge/SQLite-181717?style=for-the-badge&logo=sqlite)
![Docker](https://img.shields.io/badge/Docker-181717?style=for-the-badge&logo=docker)
![Render](https://img.shields.io/badge/Render-181717?style=for-the-badge&logo=render)
![License](https://img.shields.io/badge/MIT-181717?style=for-the-badge)

</div>

---

# Overview

Recruiter Agent is an AI-powered hiring automation platform that processes resumes from both Gmail and a public application portal.

The system extracts resume content, evaluates candidates using Google's Gemini model against configurable job requirements, assigns a match score, and routes applicants through a human-in-the-loop approval workflow before acceptance emails are sent.

---

# Features

## AI

- Gemini Resume Screening
- AI Match Scoring
- Structured JSON Responses
- Prompt Engineering
- Human-in-the-Loop Decisions

---

## Recruitment

- Resume Upload Portal
- Gmail Inbox Processing
- PDF Resume Parsing
- DOCX Resume Parsing
- Automatic Applicant Classification
- Approval Queue
- Rejection Queue

---

## Automation

- Automatic Resume Extraction
- Automatic Gmail Processing
- Email Notifications
- Duplicate Email Detection
- Applicant Tracking
- Retry Handling
- Persistent Storage

---

## Backend

- Flask
- SQLAlchemy
- SQLite
- Gmail API
- Google OAuth
- REST Endpoints

---

## Deployment

- Docker
- Render
- uv
- Environment Configuration

---

# Architecture

```text
                    Applicants
                   /          \
                  /            \
         Upload Portal      Gmail Inbox
                  \            /
                   \          /
                Resume Parser
                       │
                       ▼
              PDF / DOCX Extraction
                       │
                       ▼
                Gemini AI Screening
                       │
              Match Score + Reasoning
                       │
          ┌────────────┴─────────────┐
          ▼                          ▼
 Approved (Pending)           Rejected
          │                          │
 Human Approval               Auto Reject
          │                          │
          ▼                          ▼
 Acceptance Email           Rejection Email
```

---

# Workflow

1. Applicant submits a resume.
2. Resume text is extracted.
3. Gemini evaluates the resume.
4. AI generates:
   - Match score
   - Candidate information
   - Reasoning
5. Applicant is stored in SQLite.
6. Approved applicants wait for recruiter approval.
7. Acceptance email is sent after manual approval.
8. Rejected candidates can be automatically notified.

---

# Tech Stack

| Category | Technologies |
|-----------|--------------|
| Language | Python |
| Framework | Flask |
| AI | Gemini |
| Database | SQLite |
| ORM | SQLAlchemy |
| Email | Gmail API |
| Resume Parsing | PyPDF, python-docx |
| Deployment | Docker, Render |
| Package Manager | uv |

---

# Folder Structure

```text
recruiter-agent/

├── services/
│   ├── pipeline.py
│   ├── gmail_service.py
│   ├── gemini_service.py
│   ├── resume_parser.py
│   └── email_templates.py
│
├── templates/
│
├── instance/
│
├── app.py
├── config.py
├── models.py
├── Dockerfile
├── render.yaml
└── pyproject.toml
```

---

# Key Components

### Resume Parser

- PDF Support
- DOCX Support

### Gemini AI

- Resume Analysis
- Candidate Scoring
- Skill Matching
- Structured Output

### Gmail Integration

- Read Applications
- Send Emails
- OAuth Authentication

### Dashboard

- Applicant Statistics
- Approval Queue
- Rejection Queue
- Applicant Lists

---

# Local Setup

```bash
git clone https://github.com/Phinix-Morgan/recruiter-agent.git

cd recruiter-agent

uv sync

cp .env.example .env

uv run python app.py
```

---

# Docker

```bash
docker build -t recruiter-agent .

docker run -p 5000:5000 recruiter-agent
```

---

# Deployment

Supports deployment on:

- Render
- Docker
- Any Linux VPS

---

# Screenshots

| Dashboard | Applicant Upload |
|------------|------------------|
| Image Here | Image Here |

| Gmail Integration | Approval Queue |
|-------------------|----------------|
| Image Here | Image Here |

---

# Future Improvements

- Multi-role hiring
- Calendar scheduling
- Interview management
- Authentication
- Admin roles
- Analytics dashboard
- Resume embeddings
- RAG-powered candidate search
- Multi-company support

---

# License

MIT License

---

<div align="center">

### Built with Flask • Gemini • Gmail API • SQLAlchemy • Docker • Render

</div>
