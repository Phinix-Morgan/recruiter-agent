"""Role-specific evaluation validation, decision policy, and persistence.

This module is intentionally service-only: it does not send emails, commit the
database session, or modify applicant identity fields. Callers provide the
trusted applicant record and the selected role.
"""

import copy
import re
from datetime import datetime

from config import Config
from services import gemini_service
from services import roles as role_registry


CONFIDENCE_NOTE = (
    "Model-reported estimate; not a calibrated probability or guarantee."
)

RECOMMENDATIONS = {"advance", "do_not_advance", "needs_review"}
CONFIDENCE_LEVELS = {"high", "medium", "low"}
GAP_STATUSES = {"not_evidenced", "demonstrated_absence"}

_ABSENCE_MARKER_RE = re.compile(
    r"\b(?:no|not|never|without|lack|lacks|lacking|none|absent|zero|"
    r"don't|doesn't|didn't|hasn't|haven't)\b",
    re.IGNORECASE,
)
_ABSENCE_CONTEXT_RE = re.compile(
    r"\b(?:experience|knowledge|familiarity|familiar|exposure|background|"
    r"proficien(?:cy|t)|skills?|training|used|worked|practice|practiced|"
    r"expertise)\b",
    re.IGNORECASE,
)
_CLAUSE_SPLIT_RE = re.compile(
    r"(?:[.!?;]|,\s*|\bbut\b|\bhowever\b|\balthough\b|\bthough\b|\byet\b)",
    re.IGNORECASE,
)
_SKILL_TOKEN_RE = re.compile(r"[a-z0-9+#.]+")
_SKILL_STOPWORDS = {
    "a",
    "an",
    "and",
    "or",
    "of",
    "the",
    "to",
    "with",
    "similar",
    "framework",
    "frameworks",
}


def _dedupe(values):
    result = []
    seen = set()
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _normalise_text(value):
    return " ".join(str(value or "").casefold().split())


def _clean_string(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _string_list(value, field, flags, *, informational=False):
    if value is None:
        if informational:
            return []
        flags.append(f"invalid_{field}")
        return []
    if not isinstance(value, list):
        if informational:
            return []
        flags.append(f"invalid_{field}")
        return []

    items = []
    for item in value:
        cleaned = _clean_string(item)
        if cleaned is None:
            if not informational:
                flags.append(f"invalid_{field}")
            continue
        items.append(cleaned)
    return items


def _normalise_score(value, flags):
    if isinstance(value, bool) or not isinstance(value, int):
        flags.append("invalid_score")
        return 0
    if value < 0 or value > 100:
        flags.append("invalid_score")
        return max(0, min(100, value))
    return value


def _quote_in_resume(quote, resume_text):
    normalised_quote = _normalise_text(quote)
    if not normalised_quote:
        return False
    return normalised_quote in _normalise_text(resume_text)


def _skill_tokens(skill):
    tokens = _SKILL_TOKEN_RE.findall(_normalise_text(skill))
    return [
        token
        for token in tokens
        if token not in _SKILL_STOPWORDS and (len(token) > 1 or token.isdigit())
    ]


def _token_in_text(token, text):
    pattern = rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _quote_establishes_absence(quote, skill):
    """Conservatively check whether a quote explicitly signals absence.

    This is a deterministic lexical guard, not a semantic proof. The quote must
    place an absence marker, an experience/context term, and a meaningful token
    from the skill name in the same clause. Generic negation next to a skill is
    not sufficient; uncertain cases must be reviewed by a human.
    """
    normalised_quote = _normalise_text(quote)
    if not normalised_quote:
        return False

    tokens = _skill_tokens(skill)
    if not tokens:
        return False

    for clause in _CLAUSE_SPLIT_RE.split(normalised_quote):
        if not clause.strip():
            continue
        if not _ABSENCE_MARKER_RE.search(clause):
            continue
        if not _ABSENCE_CONTEXT_RE.search(clause):
            continue
        if any(_token_in_text(token, clause) for token in tokens):
            return True
    return False


def _normalise_evidence(value, resume_text, flags):
    if not isinstance(value, list):
        flags.append("invalid_evidence")
        return []

    evidence = []
    for item in value:
        if not isinstance(item, dict):
            flags.append("invalid_evidence")
            continue
        claim = _clean_string(item.get("claim"))
        quote = _clean_string(item.get("resume_quote"))
        if claim is None or quote is None:
            flags.append("invalid_evidence")
            continue

        verified = _quote_in_resume(quote, resume_text)
        if not verified:
            flags.append("unverified_evidence")
        evidence.append(
            {
                "claim": claim,
                "resume_quote": quote,
                "verified": verified,
            }
        )
    return evidence


def _normalise_skill_gaps(value, resume_text, flags):
    if not isinstance(value, list):
        flags.append("invalid_skill_gaps")
        return []

    gaps = []
    for item in value:
        if not isinstance(item, dict):
            flags.append("invalid_skill_gap")
            continue

        skill = _clean_string(item.get("skill"))
        status = _clean_string(item.get("status"))
        reason = _clean_string(item.get("reason"))
        if skill is None or status not in GAP_STATUSES or reason is None:
            flags.append("invalid_skill_gap")
            continue

        quote = _clean_string(item.get("resume_quote"))
        verified = False

        if status == "demonstrated_absence":
            quote_verified = bool(quote) and _quote_in_resume(quote, resume_text)
            if not quote_verified or not _quote_establishes_absence(quote, skill):
                flags.append("unverified_demonstrated_absence")
                status = "not_evidenced"
            else:
                verified = True

        gaps.append(
            {
                "skill": skill,
                "status": status,
                "reason": reason,
                "resume_quote": quote,
                "verified": verified,
            }
        )
    return gaps


def _failure_evaluation(
    flag,
    message,
    *,
    resume_parse_ok,
    response_parse_ok,
    error_code=None,
):
    return {
        "score": 0,
        "model_recommendation": "needs_review",
        "recommendation": "needs_review",
        "confidence": "low",
        "confidence_note": CONFIDENCE_NOTE,
        "explanation": message,
        "unverified_candidate_metadata": {"name": None, "email": None},
        "evidence": [],
        "strengths": [],
        "skill_gaps": [],
        "uncertainties": [],
        "informational_notes": [],
        "reasons_to_advance": [],
        "reasons_not_to_advance": [],
        "review_flags": [flag],
        "parsing": {
            "resume_parse_ok": resume_parse_ok,
            "response_parse_ok": response_parse_ok,
            "errors": [message],
            "error_code": error_code,
        },
    }


def resolve_threshold(role):
    """Return the effective threshold and whether it came from the role/config."""
    if isinstance(role, dict) and "min_score_to_advance" in role:
        value = role["min_score_to_advance"]
        if (
            isinstance(value, int)
            and not isinstance(value, bool)
            and 0 <= value <= 100
        ):
            return {"value": value, "source": "role"}

    return {"value": Config.MIN_SCORE_TO_ADVANCE, "source": "config"}


def validate_evaluation(
    raw,
    resume_text,
    *,
    response_parse_ok=True,
    request_error=None,
    request_error_code=None,
    resume_parse_ok=True,
):
    """Normalize and strictly validate a Gemini evaluation payload."""
    if not resume_parse_ok or not _normalise_text(resume_text):
        return _failure_evaluation(
            "resume_parse_failed",
            "Resume text was unavailable; automatic evaluation is unsafe.",
            resume_parse_ok=False,
            response_parse_ok=False,
            error_code="resume_parse_failed",
        )

    if not response_parse_ok or not isinstance(raw, dict):
        flag = "api_error" if request_error_code == "api_error" else "invalid_model_response"
        return _failure_evaluation(
            flag,
            request_error or "Gemini returned no usable evaluation.",
            resume_parse_ok=True,
            response_parse_ok=False,
            error_code=request_error_code or "invalid_model_response",
        )

    flags = []

    score = _normalise_score(raw.get("score"), flags)

    model_recommendation = raw.get("recommendation")
    if model_recommendation not in RECOMMENDATIONS:
        flags.append("invalid_recommendation")
        model_recommendation = "needs_review"

    confidence = raw.get("confidence")
    if confidence not in CONFIDENCE_LEVELS:
        flags.append("invalid_confidence")
        confidence = "low"

    explanation = _clean_string(raw.get("explanation"))
    if explanation is None:
        flags.append("missing_explanation")
        explanation = "No reliable explanation was provided by the model."

    evidence = _normalise_evidence(raw.get("evidence"), resume_text, flags)
    strengths = _string_list(raw.get("strengths"), "strengths", flags)
    skill_gaps = _normalise_skill_gaps(
        raw.get("skill_gaps"), resume_text, flags
    )
    uncertainties = _string_list(
        raw.get("uncertainties"), "uncertainties", flags
    )
    informational_notes = _string_list(
        raw.get("informational_notes"),
        "informational_notes",
        flags,
        informational=True,
    )
    reasons_to_advance = _string_list(
        raw.get("reasons_to_advance"), "reasons_to_advance", flags
    )
    reasons_not_to_advance = _string_list(
        raw.get("reasons_not_to_advance"), "reasons_not_to_advance", flags
    )

    name = _clean_string(raw.get("candidate_name"))
    email = _clean_string(raw.get("candidate_email"))

    return {
        "score": score,
        "model_recommendation": model_recommendation,
        "recommendation": model_recommendation,
        "confidence": confidence,
        "confidence_note": CONFIDENCE_NOTE,
        "explanation": explanation,
        "unverified_candidate_metadata": {
            "name": name,
            "email": email,
            "verified": False,
        },
        "evidence": evidence,
        "strengths": strengths,
        "skill_gaps": skill_gaps,
        "uncertainties": uncertainties,
        "informational_notes": informational_notes,
        "reasons_to_advance": reasons_to_advance,
        "reasons_not_to_advance": reasons_not_to_advance,
        "review_flags": _dedupe(flags),
        "parsing": {
            "resume_parse_ok": True,
            "response_parse_ok": True,
            "errors": [],
            "error_code": None,
        },
    }


def decide_evaluation(evaluation, role, threshold_info=None):
    """Apply the conservative decision policy to a validated evaluation."""
    final_evaluation = copy.deepcopy(evaluation)
    if threshold_info is None:
        threshold_info = resolve_threshold(role)

    threshold = threshold_info["value"]
    flags = list(evaluation.get("review_flags") or [])

    if not isinstance(role, dict) or not role.get("slug"):
        flags.append("role_unassigned")
    elif role_registry.get_role(role["slug"]) is None:
        flags.append("invalid_role")

    if evaluation.get("confidence") == "low":
        flags.append("low_confidence")

    if evaluation.get("uncertainties"):
        flags.append("material_uncertainty")

    model_recommendation = evaluation.get("model_recommendation")
    score = evaluation.get("score", 0)
    verified_evidence = [
        item for item in evaluation.get("evidence", []) if item.get("verified")
    ]
    demonstrated_absence = [
        gap
        for gap in evaluation.get("skill_gaps", [])
        if gap.get("status") == "demonstrated_absence" and gap.get("verified")
    ]

    if model_recommendation == "advance":
        if score < threshold:
            flags.append("score_below_threshold_for_advance")
        if not verified_evidence:
            flags.append("missing_evidence")
        if not evaluation.get("reasons_to_advance"):
            flags.append("missing_reasons_to_advance")
    elif model_recommendation == "do_not_advance":
        if score >= threshold:
            flags.append("score_at_or_above_threshold_for_rejection")
        if not demonstrated_absence:
            flags.append("no_demonstrated_absence_for_rejection")
        if not evaluation.get("reasons_not_to_advance"):
            flags.append("missing_reasons_not_to_advance")
    elif model_recommendation == "needs_review":
        flags.append("model_recommendation_needs_review")
    else:
        flags.append("invalid_recommendation")

    flags = _dedupe(flags)

    if flags or model_recommendation == "needs_review":
        final_recommendation = "needs_review"
        status = "needs_review"
    elif model_recommendation == "advance":
        final_recommendation = "advance"
        status = "approved_pending"
    else:
        final_recommendation = "do_not_advance"
        status = "rejected" if Config.AUTO_SEND_REJECTIONS else "rejected_pending"

    final_evaluation["recommendation"] = final_recommendation
    final_evaluation["review_flags"] = flags
    final_evaluation["threshold"] = threshold
    final_evaluation["threshold_source"] = threshold_info["source"]

    return {
        "status": status,
        "recommendation": final_recommendation,
        "model_recommendation": model_recommendation,
        "threshold": threshold,
        "threshold_source": threshold_info["source"],
        "review_flags": flags,
        "review_required": final_recommendation == "needs_review",
        "evaluation": final_evaluation,
    }


def evaluate_resume(
    resume_text,
    role,
    *,
    resume_parse_ok=True,
    request_fn=None,
):
    """Evaluate one resume against one role without persisting or emailing.

    ``model_called`` is False when the evaluation stopped before requesting a
    role-evaluation model, and True once that request is attempted.
    """
    threshold_info = resolve_threshold(role)

    if not isinstance(role, dict) or not role.get("slug"):
        evaluation = _failure_evaluation(
            "role_unassigned",
            "No role was assigned, so role-specific evaluation is unsafe.",
            resume_parse_ok=resume_parse_ok,
            response_parse_ok=False,
            error_code="role_unassigned",
        )
        decision = decide_evaluation(evaluation, role, threshold_info)
        return {
            "evaluation": decision["evaluation"],
            "decision": decision,
            "model_called": False,
        }

    if role_registry.get_role(role["slug"]) is None:
        evaluation = _failure_evaluation(
            "invalid_role",
            "The assigned role is not in the configured role registry, so role-specific evaluation is unsafe.",
            resume_parse_ok=resume_parse_ok,
            response_parse_ok=False,
            error_code="invalid_role",
        )
        decision = decide_evaluation(evaluation, role, threshold_info)
        return {
            "evaluation": decision["evaluation"],
            "decision": decision,
            "model_called": False,
        }

    if not resume_parse_ok or not _normalise_text(resume_text):
        evaluation = _failure_evaluation(
            "resume_parse_failed",
            "Resume text was unavailable; automatic evaluation is unsafe.",
            resume_parse_ok=False,
            response_parse_ok=False,
            error_code="resume_parse_failed",
        )
        decision = decide_evaluation(evaluation, role, threshold_info)
        return {
            "evaluation": decision["evaluation"],
            "decision": decision,
            "model_called": False,
        }

    request = request_fn or gemini_service.request_role_evaluation
    try:
        request_result = request(resume_text, role, threshold_info["value"])
    except Exception as exc:
        request_result = {
            "data": None,
            "response_parse_ok": False,
            "error": f"Gemini request failed: {exc}",
            "error_code": "api_error",
        }

    if not isinstance(request_result, dict):
        request_result = {
            "data": None,
            "response_parse_ok": False,
            "error": "Gemini request returned an invalid result envelope.",
            "error_code": "invalid_model_response",
        }

    evaluation = validate_evaluation(
        request_result.get("data"),
        resume_text,
        response_parse_ok=bool(request_result.get("response_parse_ok")),
        request_error=request_result.get("error"),
        request_error_code=request_result.get("error_code"),
        resume_parse_ok=resume_parse_ok,
    )
    decision = decide_evaluation(evaluation, role, threshold_info)
    return {
        "evaluation": decision["evaluation"],
        "decision": decision,
        "model_called": True,
    }


def apply_evaluation(
    applicant,
    result,
    role=None,
    assignment_source=None,
    now=None,
):
    """Populate an Applicant from an evaluation result.

    This helper never commits, sends email, or overwrites name/email. Gemini's
    candidate metadata is stored as unverified and must not be treated as
    trusted identity. ``evaluation_model`` is NULL unless a model request was
    actually attempted.
    """
    decision = result["decision"]
    evaluation = decision.get("evaluation") or result["evaluation"]
    timestamp = now or datetime.utcnow()

    applicant.score = evaluation["score"]
    applicant.ai_reasoning = evaluation["explanation"]
    applicant.recommendation = decision["recommendation"]
    applicant.evaluation_confidence = evaluation["confidence"]
    applicant.evaluation_model = (
        Config.GEMINI_MODEL if result.get("model_called") else None
    )
    applicant.evaluated_at = timestamp
    applicant.resume_parse_ok = evaluation["parsing"]["resume_parse_ok"]
    applicant.evaluation_data = copy.deepcopy(evaluation)
    applicant.score_threshold = decision["threshold"]
    applicant.status = decision["status"]

    if role:
        applicant.role_slug = role.get("slug")
        applicant.role_title = role.get("title")
        applicant.role_criteria_version = role_registry.role_version(role)
        if applicant.role_assigned_at is None:
            applicant.role_assigned_at = timestamp

    if assignment_source:
        applicant.role_assignment_source = assignment_source

    if decision["status"] == "rejected":
        applicant.decided_at = timestamp
    else:
        applicant.decided_at = None

    return applicant
