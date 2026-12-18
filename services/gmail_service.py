import base64
import hashlib
import os
from email.mime.text import MIMEText
from email.utils import getaddresses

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


_RECIPIENT_HEADERS = ("to", "cc", "delivered-to", "x-original-to")


def fetch_resume_emails(max_results: int = 20, extra_labels=None):
    """Look for unread emails with PDF/DOCX attachments and return parsed items.

    Each item contains message metadata, recipient addresses, Gmail label names,
    and a list of attachment dicts with filename, bytes, API attachment ID, and
    a stable attachment key for deduplication.

    Only top-level MIME parts are inspected. Attachments nested inside another
    multipart part are not supported.

    Does NOT mark messages as read — call mark_as_read() yourself once every
    relevant attachment has been successfully processed, so a crash mid-batch
    doesn't silently lose applications (they'd stay unread for the next check).
    """
    service = get_service()
    query = _build_query(extra_labels)
    results = service.users().messages().list(
        userId="me", q=query, maxResults=max_results
    ).execute()
    messages = results.get("messages", [])
    label_names = _label_names(service) if messages else {}

    items = []
    for m in messages:
        msg = service.users().messages().get(userId="me", id=m["id"]).execute()
        headers = _collect_headers(msg["payload"].get("headers", []))
        from_header = headers.get("from", [""])[0]
        sender_name, sender_email = _parse_from_header(from_header)
        subject = headers.get("subject", [""])[0]

        attachments = _extract_attachments(service, msg, m["id"])
        if not attachments:
            continue  # no resume-like attachment, leave it unread for a human to check

        items.append({
            "message_id": m["id"],
            "sender_email": sender_email,
            "sender_name": sender_name,
            "subject": subject,
            "recipients": _extract_recipient_addresses(headers),
            "labels": _message_label_names(msg, label_names),
            "attachments": attachments,
        })

    return items


def mark_as_read(message_id: str):
    """Call this only after an item has been fully and successfully processed."""
    service = get_service()
    service.users().messages().modify(
        userId="me", id=message_id, body={"removeLabelIds": ["UNREAD"]}
    ).execute()


def _build_query(extra_labels=None):
    base_label = (Config.GMAIL_LABEL or "").strip()
    extra = []
    seen = {base_label.casefold()}
    for label in extra_labels or []:
        if not isinstance(label, str):
            continue
        label = label.strip()
        if not label:
            continue
        key = label.casefold()
        if key in seen:
            continue
        seen.add(key)
        extra.append(label)

    if not extra:
        return f"is:unread has:attachment label:{base_label}"

    labels = [base_label] + extra
    joined = " OR ".join(
        f"label:{_quote_query_label(label)}" for label in labels if label
    )
    return f"is:unread has:attachment ({joined})"


def _quote_query_label(label):
    return '"' + label.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _label_names(service):
    response = service.users().labels().list(userId="me").execute()
    return {
        label["id"]: label["name"]
        for label in response.get("labels", [])
        if label.get("id") and label.get("name")
    }


def _collect_headers(headers):
    collected = {}
    for header in headers:
        name = (header.get("name") or "").lower()
        value = header.get("value")
        if name and value is not None:
            collected.setdefault(name, []).append(value)
    return collected


def _extract_recipient_addresses(headers):
    values = []
    for name in _RECIPIENT_HEADERS:
        values.extend(headers.get(name, []))

    recipients = []
    seen = set()
    for _, address in getaddresses(values):
        address = address.strip().lower()
        if address and address not in seen:
            seen.add(address)
            recipients.append(address)
    return recipients


def _message_label_names(msg, label_names):
    labels = []
    seen = set()
    for label_id in msg.get("labelIds", []):
        name = label_names.get(label_id)
        if name and name not in seen:
            seen.add(name)
            labels.append(name)
    return labels


def _fallback_attachment_key(message_id, part_index, file_bytes):
    digest = hashlib.sha256(file_bytes).hexdigest()
    return f"fallback:{message_id}:{part_index}:{digest}"


def _parse_from_header(from_header: str):
    # e.g. "Jane Doe <jane@example.com>"
    if "<" in from_header and ">" in from_header:
        name = from_header.split("<")[0].strip().strip('"')
        email = from_header.split("<")[1].split(">")[0].strip()
        return name or None, email
    return None, from_header.strip()


def _extract_attachments(service, msg, message_id):
    attachments = []
    parts = msg["payload"].get("parts", [])
    for part_index, part in enumerate(parts):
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
                userId="me", messageId=message_id, id=attachment_id
            ).execute()
            data = attachment["data"]
        else:
            data = body.get("data", "")

        file_bytes = base64.urlsafe_b64decode(data)
        attachment_key = (
            str(attachment_id)
            if attachment_id
            else _fallback_attachment_key(message_id, part_index, file_bytes)
        )
        attachments.append(
            {
                "filename": filename,
                "file_bytes": file_bytes,
                "attachment_id": attachment_id,
                "attachment_key": attachment_key,
            }
        )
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
