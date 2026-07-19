import base64
import os
from email.mime.text import MIMEText

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from config import Config

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",  # needed to mark messages as read
]

_service = None


def _bootstrap_from_env():
    """On a fresh container (Render, etc.) the disk has no credentials.json
    or token.json yet. If their contents were provided as env vars, write
    them out once so the normal file-based flow below just works.
    """
    cred_dir = os.path.dirname(Config.GMAIL_CREDENTIALS_FILE)
    if cred_dir:
        os.makedirs(cred_dir, exist_ok=True)
    if Config.GMAIL_CREDENTIALS_JSON and not os.path.exists(Config.GMAIL_CREDENTIALS_FILE):
        with open(Config.GMAIL_CREDENTIALS_FILE, "w") as f:
            f.write(Config.GMAIL_CREDENTIALS_JSON)

    token_dir = os.path.dirname(Config.GMAIL_TOKEN_FILE)
    if token_dir:
        os.makedirs(token_dir, exist_ok=True)
    if Config.GMAIL_TOKEN_JSON and not os.path.exists(Config.GMAIL_TOKEN_FILE):
        with open(Config.GMAIL_TOKEN_FILE, "w") as f:
            f.write(Config.GMAIL_TOKEN_JSON)


def get_service():
    """Authenticate (once) and return a cached Gmail API service object.

    Locally: first run opens a browser for the OAuth consent screen and
    caches a token.json so subsequent runs don't require re-auth.

    On a headless server (Render, etc.): there's no browser to complete that
    flow, so credentials.json/token.json must already exist on disk —
    normally bootstrapped from the GMAIL_CREDENTIALS_JSON / GMAIL_TOKEN_JSON
    env vars (see _bootstrap_from_env). If a valid token isn't available in
    that environment, this raises instead of hanging on a browser popup
    nobody can see.
    """
    global _service
    if _service is not None:
        return _service

    _bootstrap_from_env()

    creds = None
    if os.path.exists(Config.GMAIL_TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(Config.GMAIL_TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            is_headless = bool(os.environ.get("RENDER") or os.environ.get("HEADLESS"))
            if is_headless:
                raise RuntimeError(
                    "No valid Gmail token found on this server, and there's no browser here "
                    "to complete interactive login. Generate token.json locally first "
                    "(run the app on your machine and click 'Check inbox' once to auth), "
                    "then set its contents as the GMAIL_TOKEN_JSON env var on the server."
                )
            if not os.path.exists(Config.GMAIL_CREDENTIALS_FILE):
                raise RuntimeError(
                    f"Missing {Config.GMAIL_CREDENTIALS_FILE}. Download OAuth client "
                    "credentials from Google Cloud Console and place them there."
                )
            flow = InstalledAppFlow.from_client_secrets_file(Config.GMAIL_CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(Config.GMAIL_TOKEN_FILE, "w") as f:
            f.write(creds.to_json())

    _service = build("gmail", "v1", credentials=creds)
    return _service


def fetch_resume_emails(max_results: int = 20):
    """Look for unread emails with PDF/DOCX attachments and return parsed items.

    Each item: {message_id, sender_email, sender_name, subject, attachments: [(filename, bytes)]}
    Does NOT mark messages as read — call mark_as_read() yourself once you've
    successfully processed an item, so a crash mid-batch doesn't silently
    lose applications (they'd stay unread and get picked up again next check).
    """
    service = get_service()
    query = f"is:unread has:attachment label:{Config.GMAIL_LABEL}"
    results = service.users().messages().list(
        userId="me", q=query, maxResults=max_results
    ).execute()
    messages = results.get("messages", [])

    items = []
    for m in messages:
        msg = service.users().messages().get(userId="me", id=m["id"]).execute()
        headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
        from_header = headers.get("from", "")
        sender_name, sender_email = _parse_from_header(from_header)
        subject = headers.get("subject", "")

        attachments = _extract_attachments(service, msg)
        if not attachments:
            continue  # no resume-like attachment, leave it unread for a human to check

        items.append({
            "message_id": m["id"],
            "sender_email": sender_email,
            "sender_name": sender_name,
            "subject": subject,
            "attachments": attachments,
        })

    return items


def mark_as_read(message_id: str):
    """Call this only after an item has been fully and successfully processed."""
    service = get_service()
    service.users().messages().modify(
        userId="me", id=message_id, body={"removeLabelIds": ["UNREAD"]}
    ).execute()


def _parse_from_header(from_header: str):
    # e.g. "Jane Doe <jane@example.com>"
    if "<" in from_header and ">" in from_header:
        name = from_header.split("<")[0].strip().strip('"')
        email = from_header.split("<")[1].split(">")[0].strip()
        return name or None, email
    return None, from_header.strip()


def _extract_attachments(service, msg):
    attachments = []
    parts = msg["payload"].get("parts", [])
    for part in parts:
        filename = part.get("filename", "")
        if not filename:
            continue
        ext = os.path.splitext(filename)[1].lower()
        if ext not in Config.ALLOWED_RESUME_EXT:
            continue

        body = part.get("body", {})
        attachment_id = body.get("attachmentId")
        if attachment_id:
            attachment = service.users().messages().attachments().get(
                userId="me", messageId=msg["id"], id=attachment_id
            ).execute()
            data = attachment["data"]
        else:
            data = body.get("data", "")

        file_bytes = base64.urlsafe_b64decode(data)
        attachments.append((filename, file_bytes))
    return attachments


def send_email(to_email: str, subject: str, body: str):
    service = get_service()
    message = MIMEText(body)
    message["to"] = to_email
    message["subject"] = subject
    if Config.RECRUITER_EMAIL:
        message["from"] = f"{Config.RECRUITER_NAME} <{Config.RECRUITER_EMAIL}>"

    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    service.users().messages().send(userId="me", body={"raw": raw}).execute()
