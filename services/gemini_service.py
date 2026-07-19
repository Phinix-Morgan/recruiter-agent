import json
from google import genai
from config import Config

_client = None


def _get_client():
    global _client
    if _client is None:
        if not Config.GEMINI_API_KEY:
            raise RuntimeError("GEMINI_API_KEY is not set. Add it to your .env file.")
        _client = genai.Client(api_key=Config.GEMINI_API_KEY)
    return _client


SCREENING_PROMPT = """You are a resume screening assistant for the role below.

JOB TITLE: {job_title}
JOB DESCRIPTION: {job_description}
REQUIRED SKILLS: {required_skills}

Read the resume text and evaluate the candidate strictly against the role above.
Keep the "reasoning" field to plain text only — no quotes, no line breaks, no markdown.

RESUME TEXT:
---
{resume_text}
---
"""

# Forcing a schema (rather than just asking nicely for JSON) makes Gemini
# constrain its output to valid, parseable JSON every time instead of
# occasionally producing a stray unescaped quote or truncating mid-string.
RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "candidate_name": {"type": "STRING", "nullable": True},
        "candidate_email": {"type": "STRING", "nullable": True},
        "score": {"type": "INTEGER"},
        "reasoning": {"type": "STRING"},
    },
    "required": ["score", "reasoning"],
}


def screen_resume(resume_text: str) -> dict:
    """Send resume text to Gemini and get back a structured score + reasoning.

    Never raises on a malformed model response — falls back to a low score
    with a note to review manually, so one bad resume can't 500 the whole
    inbox check.
    """
    prompt = SCREENING_PROMPT.format(
        job_title=Config.JOB_TITLE,
        job_description=Config.JOB_DESCRIPTION,
        required_skills=Config.REQUIRED_SKILLS,
        resume_text=resume_text[:15000],  # keep prompt bounded
    )

    client = _get_client()
    response = client.models.generate_content(
        model=Config.GEMINI_MODEL,
        contents=prompt,
        config={
            "response_mime_type": "application/json",
            "response_schema": RESPONSE_SCHEMA,
            "temperature": 0.2,
            "max_output_tokens": 1024,
        },
    )

    raw = (response.text or "").strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        try:
            cleaned = raw.strip("`").replace("json\n", "", 1)
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            # Give up parsing rather than crash the request — flag it for
            # a human to look at instead of losing the applicant entirely.
            data = {
                "candidate_name": None,
                "candidate_email": None,
                "score": 0,
                "reasoning": (
                    "AI screening returned an unreadable response for this resume — "
                    "needs manual review. Raw output (truncated): " + raw[:300]
                ),
            }

    # normalize/sanitize
    try:
        data["score"] = max(0, min(100, int(data.get("score", 0))))
    except (TypeError, ValueError):
        data["score"] = 0
    data.setdefault("candidate_name", None)
    data.setdefault("candidate_email", None)
    data.setdefault("reasoning", "")
    return data
