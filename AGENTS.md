# AGENTS.md

## Project
Flask + SQLite MVP for AI resume screening: Gmail/upload intake -> PDF/DOCX text extraction -> Gemini score -> human-approved acceptance emails. Routes live in `app.py` (module-level `app = create_app()`); domain logic lives in `services/`.

## Commands
- `uv sync` - create/update `.venv` from `pyproject.toml` + `uv.lock`.
- `cp .env.example .env` - the app reads `.env`; fill Gemini/Gmail/job values.
- `uv run python app.py` - dev server; `debug=True`, binds `0.0.0.0`, port from `$PORT` else `5000`.
- Docker: image exposes `8000`; CMD is `gunicorn --preload -w 2 -b 0.0.0.0:$PORT --timeout 120 app:app`.
- No tests, linter, typechecker, CI, or migration tool exist. Verify changes by running the app and exercising the affected routes.

## Config and secrets
- `config.py` loads `.env` at import and evaluates `Config` attributes once. Restart to pick up changes; set env before importing `Config`/`app` in scripts.
- `.gitignore` and `.dockerignore` exclude `.env`, `instance/`, `credentials.json`, `token.json`. Never commit them.
- Default runtime state is under `instance/`: SQLite `recruitment.db`, uploads in `resumes/`, OAuth in `credentials.json`/`token.json`. `INSTANCE_DIR`, `DATABASE_URL`, `UPLOAD_FOLDER`, and `GMAIL_*_FILE` can override these paths.
- Render mounts a disk at `/app/instance`; `_bootstrap_from_env` writes `GMAIL_CREDENTIALS_JSON`/`GMAIL_TOKEN_JSON` on first boot, but never overwrites existing files.
- With `RENDER` or `HEADLESS` set, Gmail auth raises when no valid token can be loaded/refreshed instead of opening browser OAuth.

## Architecture
- `services/pipeline.py:process_resume` is the only intake path, used by both `/apply` and `/check-inbox`: extract text -> Gemini score -> create `Applicant`, then immediately send a rejection if below `MIN_SCORE_TO_ADVANCE` and auto-send is on.
- `Applicant.status`: `pending`, `approved_pending`, `accepted_sent`, `rejected`, `rejected_pending`. Acceptance email is sent only by `/approve/<id>`; AI-approved rows wait in `approved_pending`.
- Routes: `/` dashboard, `/apply` public GET/POST, `/check-inbox` POST, `/approve/<id>` POST, `/reject/<id>` POST, `/approved-list`, `/rejected-list` (GET, read-only).
- `services/resume_parser.py` supports `.pdf` (pypdf) and `.docx` (python-docx) only.

## Security
- No authentication, authorization, CSRF protection, or rate limiting exists. `/apply` and every mutating POST endpoint are reachable unauthenticated.
- Unauthenticated mutating routes are a deployment risk and must be assessed before production exposure.
- `debug=True` applies only to the local `__main__` run; Docker/Render use gunicorn.
- Gmail OAuth scopes requested: `gmail.readonly`, `gmail.send`, `gmail.modify`.
- Uploads are limited to `.pdf`/`.docx` with `MAX_CONTENT_LENGTH = 8 MB`.

## Gotchas
- `Config.AUTO_SEND_REJECTIONS` is inverted: `True` when the env value is `"false"`, so `.env`/`render.yaml` `AUTO_SEND_REJECTIONS=true` disables auto-send and queues `rejected_pending`. Confirm intent before changing.
- Gmail dedupe checks `gmail_message_id` inside the per-attachment loop, so only the first attachment of a multi-resume email is processed; later attachments are skipped. `gmail_message_id` has no DB unique constraint, and `/apply` does no dedupe.
- `_extract_attachments` reads only top-level MIME `parts`, not nested parts.
- `_bootstrap_from_env` is write-once; changed `GMAIL_*_JSON` env vars do not replace files already on disk.
- `/apply` calls `process_resume` without a try/except, so Gemini/Gmail errors surface as HTTP 500; `/check-inbox` isolates failures per attachment and retries them next run.
- Schema is created by db.create_all() at startup; no migration tool exists. Schema changes require a deliberate migration or other reviewed handling. Recreating the database deletes existing applicant data: back up the database and review migration options before any destructive operation.
- Gmail intake query is `is:unread has:attachment label:$GMAIL_LABEL`; a message is marked read only if no attachment raised, and failed messages stay unread for retry.
- Gemini returns schema-constrained JSON and resumes are truncated to 15000 chars; unparseable output becomes score `0` with manual-review reasoning.
- Docker/Render run gunicorn `-w 2` against SQLite; keep `--preload` (commit `0f2cb84` says it prevents a SQLite concurrency crash) and avoid raising worker count casually.

## Conventions
- Keep the simple procedural style: routes in `app.py`, direct `from config import Config`, server-rendered Jinja in `templates/`, inline CSS in `templates/base.html`; no frontend build step.
- Add/remove dependencies with `uv add`/`uv remove`; keep `uv.lock` in sync. Versions are pinned.
- `README.md` documents the Gmail OAuth and Render setup walkthrough.
