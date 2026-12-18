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


ROLE_EVALUATION_PROMPT = """You are a careful resume screening assistant. Evaluate the resume only against the role below.

ROLE TITLE: {role_title}
ROLE CATEGORY: {role_category}
ROLE SUMMARY: {role_summary}

REQUIRED SKILLS:
{required_skills}

PREFERRED SKILLS:
{preferred_skills}

EXPERIENCE EXPECTATIONS:
{experience_expectations}

EVALUATION FOCUS:
{evaluation_focus}

EFFECTIVE SCORE THRESHOLD: {threshold}

Evaluate only from evidence in the resume. Do not invent experience, skills, education, or achievements. Do not treat a missing keyword as proof that the candidate lacks a skill.

Definitions:
- not_evidenced: the resume does not provide enough information about this skill. This is informational and is NOT evidence of absence.
- demonstrated_absence: the resume explicitly states that the candidate lacks the skill or has no experience with it. This requires an exact, short resume quote that itself establishes the absence.

Provide short exact quotes copied from the resume. A quote that merely mentions the skill does not demonstrate absence.

Recommendation guidance:
- advance: the resume shows enough verified evidence for the role.
- do_not_advance: the resume shows verified evidence of a meaningful role-relevant gap.
- needs_review: the evidence is incomplete, contradictory, or uncertain.

Confidence is a model-reported estimate, not a calibrated probability or guarantee.

Separate decision-material uncertainties into "uncertainties" and non-blocking observations into "informational_notes". Be conservative: if the resume evidence is not reliable enough for a recommendation, use needs_review.

Return only the requested JSON object. Do not use markdown.

RESUME TEXT:
---
{resume_text}
---
"""


ROLE_EVALUATION_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "candidate_name": {"type": "STRING", "nullable": True},
        "candidate_email": {"type": "STRING", "nullable": True},
        "score": {"type": "INTEGER"},
        "recommendation": {
            "type": "STRING",
            "enum": ["advance", "do_not_advance", "needs_review"],
        },
        "confidence": {
            "type": "STRING",
            "enum": ["high", "medium", "low"],
        },
        "explanation": {"type": "STRING"},
        "evidence": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "claim": {"type": "STRING"},
                    "resume_quote": {"type": "STRING"},
                },
                "required": ["claim", "resume_quote"],
            },
        },
        "strengths": {"type": "ARRAY", "items": {"type": "STRING"}},
        "skill_gaps": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "skill": {"type": "STRING"},
                    "status": {
                        "type": "STRING",
                        "enum": ["not_evidenced", "demonstrated_absence"],
                    },
                    "reason": {"type": "STRING"},
                    "resume_quote": {"type": "STRING", "nullable": True},
                },
                "required": ["skill", "status", "reason"],
            },
        },
        "uncertainties": {"type": "ARRAY", "items": {"type": "STRING"}},
        "informational_notes": {"type": "ARRAY", "items": {"type": "STRING"}},
        "reasons_to_advance": {"type": "ARRAY", "items": {"type": "STRING"}},
        "reasons_not_to_advance": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": [
        "score",
        "recommendation",
        "confidence",
        "explanation",
        "evidence",
        "strengths",
        "skill_gaps",
        "uncertainties",
        "informational_notes",
        "reasons_to_advance",
        "reasons_not_to_advance",
    ],
}


def _format_prompt_list(values):
    items = [str(value).strip() for value in (values or []) if str(value).strip()]
    return "\n".join(f"- {item}" for item in items) if items else "- None specified"


def build_role_evaluation_prompt(resume_text, role, threshold):
    """Build the role-specific prompt without calling Gemini."""
    return ROLE_EVALUATION_PROMPT.format(
        role_title=role.get("title", ""),
        role_category=role.get("category", ""),
        role_summary=role.get("summary", ""),
        required_skills=_format_prompt_list(role.get("required_skills")),
        preferred_skills=_format_prompt_list(role.get("preferred_skills")),
        experience_expectations=role.get("experience_expectations", ""),
        evaluation_focus=_format_prompt_list(role.get("evaluation_focus")),
        threshold=threshold,
        resume_text=(resume_text or "")[:15000],
    )


def _parse_role_evaluation_json(raw):
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        try:
            cleaned = raw.strip("`").replace("json\n", "", 1)
            return json.loads(cleaned)
        except json.JSONDecodeError:
            return None


def request_role_evaluation(resume_text, role, threshold):
    """Request one structured role evaluation from Gemini.

    Returns a result envelope instead of raising for API or JSON failures so
    callers can persist a safe needs_review record.
    """
    prompt = build_role_evaluation_prompt(resume_text, role, threshold)

    try:
        client = _get_client()
        response = client.models.generate_content(
            model=Config.GEMINI_MODEL,
            contents=prompt,
            config={
                "response_mime_type": "application/json",
                "response_schema": ROLE_EVALUATION_SCHEMA,
                "temperature": 0.2,
                "max_output_tokens": 2048,
            },
        )
    except Exception as exc:
        return {
            "data": None,
            "response_parse_ok": False,
            "error": f"Gemini request failed: {exc}",
            "error_code": "api_error",
        }

    raw = (getattr(response, "text", None) or "").strip()
    data = _parse_role_evaluation_json(raw) if raw else None
    if not isinstance(data, dict):
        return {
            "data": None,
            "response_parse_ok": False,
            "error": "Gemini returned an unreadable or non-object JSON response.",
            "error_code": "invalid_json",
        }

    return {
        "data": data,
        "response_parse_ok": True,
        "error": None,
        "error_code": None,
    }
