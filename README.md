# Recruiter Agent

**An AI-assisted, multi-role recruitment workflow for intake, evidence-based resume screening, applicant tracking and human-reviewed hiring communications.**

Recruiter Agent accepts PDF/DOCX resumes from a web form or a labeled Gmail inbox, evaluates each application against an explicit job role with Gemini, validates the model's response against resume evidence, and records the resulting recommendation. The recruiter retains control of acceptance emails; ambiguous or insufficient evidence is routed to a review status.

This is a decision-support workflow, not a substitute for qualified human hiring judgment.

## Features

- Applicant-facing upload form and recruiter dashboard.
- Gmail intake of unread applications carrying configured labels, with attachment-level deduplication.
- 26 built-in roles with required/preferred skills, experience expectations, evaluation focus and optional role-specific thresholds.
- Structured Gemini evaluation with resume-quote verification, skill-gap validation, uncertainty handling and review flags.
- Role assignment from the upload form or Gmail recipient/label mappings.
- Applicant persistence, review/decision statuses, manual acceptance and rejection communications.
- SQLite schema migration for existing databases, Docker configuration and Render deployment manifest.

## Architecture

```mermaid
flowchart TD
    A[Applicant web upload] --> C[Role resolution]
    B[Labeled Gmail inbox] --> C
    C --> D[PDF / DOCX text extraction]
    D --> E[Gemini role evaluation]
    E --> F[Evidence and response validation]
    F --> G[Deterministic decision policy]
    D -->|Unparseable or missing role| H[Needs review]
    G --> H
    G --> I[Approved pending]
    G --> J[Rejection status]
    H --> K[(Applicant database)]
    I --> K
    J --> K
    I --> L[Recruiter approval]
    L --> M[Gmail decision email]
    J --> N[Review or configured automated rejection]
    N --> M
```

| Layer | Technology |
| --- | --- |
| Application | Python, Flask, Jinja, Werkzeug |
| Persistence | Flask-SQLAlchemy, SQLite by default |
| AI screening | Google Gemini API, structured evaluation validation |
| Email | Gmail API, OAuth 2.0 |
| Document parsing | pypdf, python-docx |
| Packaging/deployment | uv, Docker, Gunicorn, Render |

## Quick start

### 1. Prerequisites

- Git, [uv](https://docs.astral.sh/uv/) and Python 3.10 or newer (Python 3.12 recommended, matching Docker).
- A Gemini API key and access to the selected Gemini model for AI screening.
- A Gmail account and Google Cloud OAuth desktop client credentials **only** if you want Gmail intake or sending.
- Write access to the local `instance/` directory (resumes, SQLite and OAuth token).

### 2. Install

```bash
git clone https://github.com/Phinix-Morgan/recruiter-agent.git
cd recruiter-agent
uv python install 3.12
uv sync --locked --python 3.12
cp .env.example .env
```

Use `Copy-Item .env.example .env` on PowerShell if needed. Generate a unique Flask secret:

```bash
uv run python -c "import secrets; print(secrets.token_hex(32))"
```

### 3. Configure

Edit the repository-root `.env` and use a valid Gemini model available to your account. Example for development with automated rejection sending disabled:

```dotenv
SECRET_KEY=REPLACE_WITH_GENERATED_SECRET
GEMINI_API_KEY=YOUR_GEMINI_API_KEY
GEMINI_MODEL=gemini-3.5-flash
MIN_SCORE_TO_ADVANCE=65
RECRUITER_NAME=Hiring Team
RECRUITER_EMAIL=your-inbox@gmail.com
GMAIL_LABEL=Applications
AUTO_SEND_REJECTIONS=true
```

**Important: the current rejection flag is inverted.** In [config.py](config.py), the boolean is computed by comparing the string to `"false"`. Therefore the literal `AUTO_SEND_REJECTIONS=true` disables automatic rejection sending, while `AUTO_SEND_REJECTIONS=false` (including the application's default when unset) enables it. This contradicts the variable's name and example-file comments. Until that code is corrected, explicitly use `true` for development and review-only rejection sending, and verify the effective value before processing real applicants. Do not rely on the default.

### 4. Run locally

```bash
uv run flask --app app run --host 127.0.0.1 --port 5000
```

- Recruiter dashboard: http://127.0.0.1:5000/
- Applicant form: http://127.0.0.1:5000/apply

The application automatically creates tables for a new SQLite database. No separate database server is required. An existing pre-multi-role database requires the migration below.

The code also supports `uv run python app.py`, but that entry point binds all interfaces with debug mode enabled. Prefer the localhost-only Flask command for development.

## Usage

### Web application flow

1. Open `/apply`, enter applicant identity, select a role and upload a text-readable PDF or DOCX resume.
2. The server stores the upload, extracts its text, evaluates it against the selected role, validates the response and records the application. The upload request is limited to 8 MiB.
3. Review advance recommendations from the recruiter dashboard; approving an applicant sends the acceptance email through configured Gmail.
4. Review rejection recommendations and uncertain cases before taking action. The current dashboard lists `approved_pending` and `rejected_pending` applicants; it does not provide a dedicated `needs_review` queue or reassignment/re-evaluation workflow. Those records are persisted and require an additional operator workflow.
5. Consult approved/rejected lists for recorded decisions.

Use synthetic or consented sample resumes when testing; a live Gmail token can send actual emails.

### Gmail integration (optional)

1. In Google Cloud Console, enable Gmail API for your project, configure the OAuth consent screen, and create a **Desktop app** OAuth client. If in testing mode, register the authorized mailbox as a test user.
2. Download the OAuth client JSON into `instance/credentials.json` (or the path in `GMAIL_CREDENTIALS_FILE`).
3. Create the configured Gmail label (default `Applications`), label test applications, and ensure they are unread.
4. Set `GMAIL_ROLE_MAP_JSON` so the inbox applications map to a valid role. Start the server and click **Check inbox** to complete browser OAuth consent. The client writes the authorized-user token to `instance/token.json`.
5. Subsequent checks use the saved token, refreshing it when possible. Protect it as a secret: the app requests Gmail read, send and modify scopes.

Each click checks up to 20 unread matching messages by default. Only supported top-level PDF/DOCX attachments are processed. The service marks a message read after all relevant attachments succeed, leaves failed messages unread for retry, and uses stored attachment IDs/keys to prevent duplicates. There is no background mailbox polling scheduler in the current app.

### Map Gmail applications to roles

Use a single-line JSON object in `.env`:

```dotenv
GMAIL_ROLE_MAP_JSON='{"recipients":{"backend-jobs@example.com":"backend-developer"},"labels":{"Applications/Backend":"backend-developer","Applications/Product":"product-manager"}}'
```

Create the matching mailbox/labels before using this example and substitute your real addresses. Recipient matches take precedence over labels. Ambiguous recipient mappings do not fall back to labels. Missing or ambiguous matches are recorded for review and skip automatic role evaluation.

## Role registry and evaluation policy

The canonical registry lives in [services/roles.py](services/roles.py): software engineering, systems/embedded, web/mobile, AI/ML, data, infrastructure, security, QA, support, product, business analysis and design roles.

To add a role or replace an existing definition, create an external JSON file and point `ROLES_FILE` to it. The overlay replaces an entire definition for a matching slug, not individual fields.

```json
{
  "roles": [
    {
      "slug": "python-engineer",
      "title": "Python Engineer",
      "category": "Engineering",
      "summary": "Build and maintain Python services.",
      "required_skills": ["Python", "Git"],
      "preferred_skills": ["Flask", "PostgreSQL"],
      "experience_expectations": "Evidence of building maintainable services.",
      "evaluation_focus": ["Code quality", "Testing", "API design"],
      "min_score_to_advance": 70
    }
  ]
}
```

All fields except the threshold are required; a role threshold overrides `MIN_SCORE_TO_ADVANCE`. The legacy `JOB_TITLE`, `JOB_DESCRIPTION` and `REQUIRED_SKILLS` settings are not a substitute for the role registry used in the main multi-role evaluation path.

### How decisions are produced

1. Resolve the canonical role and extract resume text. Missing/invalid role or extraction failure short-circuits model screening.
2. Gemini produces a structured recommendation, score, confidence, reasons, supporting quotes, skill gaps and uncertainties.
3. The validation layer verifies supporting quotes against the actual extracted resume. Lack of evidence is distinguished from demonstrated absence; model-provided candidate identity is not used as trusted contact information.
4. The deterministic decision policy applies the role threshold and review conditions. Low confidence, material uncertainty, invalid output or inconsistent evidence leads to `needs_review`.
5. Store decision metadata and role version with the applicant; communicate decisions according to the configured workflow.

| Database status | Meaning |
| --- | --- |
| `approved_pending` | Advance recommendation; requires manual approval to send the acceptance email |
| `accepted_sent` | Acceptance email sent and status saved |
| `rejected_pending` | Rejection recommendation awaiting manual action |
| `rejected` | Rejected status; automatic sending depends on effective configuration and may fail |
| `needs_review` | Insufficient, uncertain, invalid or conflicting evaluation; no automatic decision |

The confidence label is model-reported, not a calibrated probability. A stored decision status is not proof of email delivery.

## Configuration reference

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Flask secret; set a strong unique value |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Gemini credentials and model identifier |
| `MIN_SCORE_TO_ADVANCE` | Default score threshold (65) |
| `ROLES_FILE` | Optional complete-role JSON overlay |
| `GMAIL_LABEL`, `GMAIL_ROLE_MAP_JSON` | Inbox selection and role assignment |
| `GMAIL_CREDENTIALS_FILE`, `GMAIL_TOKEN_FILE` | Local OAuth file locations |
| `GMAIL_CREDENTIALS_JSON`, `GMAIL_TOKEN_JSON` | Raw JSON secrets for headless first-use provisioning |
| `RECRUITER_NAME`, `RECRUITER_EMAIL` | Recruiter identity and contact details |
| `AUTO_SEND_REJECTIONS` | Inverted in current code; literal `true` disables automatic rejection emails |
| `INSTANCE_DIR`, `UPLOAD_FOLDER` | Persistent data and resume upload paths |
| `DATABASE_URL` | Override default SQLite URI (additional DB driver may be required) |
| `HEADLESS` / `RENDER` | Prevent browser OAuth on a headless server when set |
| `PORT` | Server port for Python/Gunicorn entry points |

## Routes

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/` | Recruiter dashboard |
| GET/POST | `/apply` | Application upload |
| POST | `/check-inbox` | Pull labeled unread Gmail attachments |
| POST | `/approve/<applicant_id>` | Send acceptance for pending-approved applicant |
| POST | `/reject/<applicant_id>` | Manually reject and send an email when an address exists |
| GET | `/approved-list` | Approved and accepted applicants |
| GET | `/rejected-list` | Rejected and pending-rejection applicants |

These are Flask form/navigation routes, not an authenticated REST API.

## Existing database migration

Fresh databases require no migration. For an existing SQLite deployment using the older schema, stop the app, back up the database, then run:

```bash
uv run python -m scripts.migrate_multi_role --database instance/recruitment.db
```

Use the actual database path if customized. The migration script validates the old schema, makes a timestamped verified backup, adds nullable role/evaluation fields and indexes, checks row preservation and is safe to rerun against the same migrated schema. Review the script's output before restarting. It does not automatically re-evaluate historic applicants.

## Testing

```bash
uv run python -m unittest discover -s tests
```

Tests cover the role registry, role mapping, evidence validation, model response handling, applicant persistence, Gmail parsing, pipeline decisions, migration and Flask routes. Use isolated test data and mocked external services, not a real recruitment mailbox.

## Container and deployment

The included Dockerfile installs from the uv lockfile and serves Flask through Gunicorn on port 8000. Build from the repository root:

```bash
docker build -t recruiter-agent .
docker run --rm --env-file .env -e HEADLESS=true \
  -p 127.0.0.1:8000:8000 \
  -v recruiter-agent-data:/app/instance recruiter-agent
```

Open http://127.0.0.1:8000. For Gmail in the container, provide valid locally generated credentials/token via secure JSON environment configuration or the mounted persistent directory. Ensure any role overlay is also mounted or present. Headless authentication bootstraps files only if absent; update persisted token files securely when rotating credentials.

The Render Blueprint in `render.yaml` configures a Docker web service, Gunicorn, environment variables and a persistent disk at `/app/instance`. Review it before deployment; supply secrets through Render settings and verify the effective rejection flag. Keep the SQLite database, resumes and OAuth files on a persistent volume.

**Public deployment is not recommended without additional security work.** The current dashboard and administrative routes have no implemented login/role authorization or CSRF protection. Protect all recruiter controls, enforce upload validation and retention, implement an actual manual review workflow, test concurrent operations and email idempotency, and disable automated rejection sending until the flag is corrected and reviewed.

## Responsible use and limitations

- Treat all model evaluations as recommendations, not definitive measures of applicant ability. Human review should include candidates the model might miss.
- The system transmits extracted resume text to Gemini; obtain the appropriate consent and protect personal data, credentials, stored resumes and backups.
- No OCR pipeline is included for scanned/image-only PDFs; unsupported or empty extracted text requires review.
- Resume quote validation and conservative review flags reduce unsupported decisions but do not establish model fairness, accuracy or absence of bias.
- There is no dedicated `needs_review` workflow or production-grade administrative authorization yet. Do not expose real candidate data or live sending controls publicly in its current form.

## Repository layout

```text
recruiter-agent/
├── app.py                       # Flask application and routes
├── config.py                    # Environment configuration
├── models.py                    # Applicant database model
├── services/                    # Roles, role routing, resume parser, Gemini,
│                               # validation, decision pipeline and Gmail
├── templates/                   # Applicant and recruiter interfaces
├── scripts/migrate_multi_role.py
├── tests/                       # Unit and integration tests
├── .env.example
├── pyproject.toml
├── uv.lock
├── Dockerfile
└── render.yaml
```

## License

The previous README identified this project as MIT-licensed, but no standalone license file is currently included. Confirm the intended licensing terms before redistribution.
