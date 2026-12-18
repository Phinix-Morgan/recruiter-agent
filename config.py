import os
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Everything that needs to survive a redeploy/restart lives under here.
# On Render, mount your persistent disk at this path.
INSTANCE_DIR = os.environ.get("INSTANCE_DIR", os.path.join(BASE_DIR, "instance"))


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")

    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", f"sqlite:///{os.path.join(INSTANCE_DIR, 'recruitment.db')}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # --- Gemini ---
    GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
    GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")

    # --- Job criteria the AI screens against ---
    JOB_TITLE = os.environ.get("JOB_TITLE", "Software Engineer")
    JOB_DESCRIPTION = os.environ.get(
        "JOB_DESCRIPTION",
        "We are looking for a software engineer with strong Python skills, "
        "experience with web frameworks (Flask/Django), and familiarity with SQL.",
    )
    REQUIRED_SKILLS = os.environ.get("REQUIRED_SKILLS", "Python, Flask, SQL, Git")
    MIN_SCORE_TO_ADVANCE = int(os.environ.get("MIN_SCORE_TO_ADVANCE", "65"))

    # --- Multi-role registry ---
    # Optional JSON overlay merged over the built-in roles in services/roles.py.
    # Leave blank to use only the built-in roles.
    ROLES_FILE = os.environ.get("ROLES_FILE", "")

    # --- Gmail intake/sending ---
    # Both files live on the persistent disk, not the repo — a fresh Docker
    # build has neither, so on first boot they're bootstrapped from the
    # GMAIL_CREDENTIALS_JSON / GMAIL_TOKEN_JSON env vars below if present.
    GMAIL_CREDENTIALS_FILE = os.environ.get("GMAIL_CREDENTIALS_FILE", os.path.join(INSTANCE_DIR, "credentials.json"))
    GMAIL_TOKEN_FILE = os.environ.get("GMAIL_TOKEN_FILE", os.path.join(INSTANCE_DIR, "token.json"))

    # Paste the raw file contents here as env vars for headless deploys
    # (Render, etc.) where there's no browser to complete OAuth interactively.
    GMAIL_CREDENTIALS_JSON = os.environ.get("GMAIL_CREDENTIALS_JSON", "")
    GMAIL_TOKEN_JSON = os.environ.get("GMAIL_TOKEN_JSON", "")

    RECRUITER_NAME = os.environ.get("RECRUITER_NAME", "Hiring Team")
    RECRUITER_EMAIL = os.environ.get("RECRUITER_EMAIL", "")  # the Gmail address being used

    # Only scan emails carrying this Gmail label — keeps the agent from
    # scanning your whole inbox (bank statements, alerts, etc.) and only
    # looking at mail you've actually tagged as job applications.
    GMAIL_LABEL = os.environ.get("GMAIL_LABEL", "Applications")

    # Optional JSON mapping from recipient addresses and/or Gmail label names
    # to canonical role slugs. Recipient matches take precedence over labels.
    GMAIL_ROLE_MAP_JSON = os.environ.get("GMAIL_ROLE_MAP_JSON", "")

    # Only pull resume attachments with these extensions
    ALLOWED_RESUME_EXT = {".pdf", ".docx"}

    # Local upload form settings
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", os.path.join(INSTANCE_DIR, "resumes"))
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024  # 8 MB

    # If True, rejection emails auto-send. If False, they queue for approval too.
    AUTO_SEND_REJECTIONS = os.environ.get("AUTO_SEND_REJECTIONS", "false").lower() == "false"
