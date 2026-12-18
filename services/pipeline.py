from sqlalchemy.exc import IntegrityError

from config import Config
from models import db, Applicant
from services import evaluation_service, gmail_service, resume_parser, roles
from services.email_templates import rejection_email


_DEFAULT_REVIEW_REASONS = {
    "role_unassigned": "No role was assigned; automatic evaluation was skipped. Manual review required.",
    "invalid_role": "The assigned role is not in the configured role registry; automatic evaluation was skipped. Manual review required.",
    "resume_parse_failed": "Resume text could not be extracted; automatic evaluation was skipped. Manual review required.",
}


def _resolve_role(role):
    if role is None:
        return None, None, "missing"

    if isinstance(role, str):
        slug = role.strip()
        if not slug:
            return None, None, "missing"
        canonical = roles.get_role(slug)
        if canonical is None:
            return None, {"slug": slug}, "invalid"
        return canonical, canonical, None

    if isinstance(role, dict):
        slug = role.get("slug")
        if not isinstance(slug, str) or not slug.strip():
            return None, {"slug": "__invalid_role__"}, "invalid"
        slug = slug.strip()
        canonical = roles.get_role(slug)
        if canonical is None:
            return None, {"slug": slug}, "invalid"
        return canonical, canonical, None

    return None, {"slug": "__invalid_role__"}, "invalid"


def _extract_resume(file_bytes, filename):
    try:
        resume_text = resume_parser.extract_text(file_bytes, filename)
    except Exception:
        return "", False

    if not isinstance(resume_text, str):
        return "", False
    if not resume_text.strip():
        return resume_text, False
    return resume_text, True


def _clean_review_reason(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _default_review_reason(review_flags):
    for flag in review_flags:
        reason = _DEFAULT_REVIEW_REASONS.get(flag)
        if reason:
            return reason
    return None


def _find_existing_attachment(gmail_attachment_id):
    if not gmail_attachment_id:
        return None
    return Applicant.query.filter_by(
        gmail_attachment_id=gmail_attachment_id
    ).first()


def process_resume(
    file_bytes: bytes,
    filename: str,
    source: str,
    fallback_email: str = None,
    fallback_name: str = None,
    gmail_message_id: str = None,
    role=None,
    role_assignment_source: str = None,
    gmail_attachment_id: str = None,
    review_reason: str = None,
) -> Applicant:
    """Evaluate one resume against an optional role and persist the result.

    Identity comes only from the trusted fallback values. Gemini candidate
    metadata is retained solely as unverified evaluation data.
    """
    gmail_attachment_id = gmail_attachment_id or None

    existing = _find_existing_attachment(gmail_attachment_id)
    if existing is not None:
        return existing

    canonical_role, evaluation_role, role_issue = _resolve_role(role)
    resume_text, resume_parse_ok = _extract_resume(file_bytes, filename)

    applicant = Applicant(
        name=fallback_name,
        email=fallback_email,
        resume_filename=filename,
        resume_text=resume_text,
        source=source,
        gmail_message_id=gmail_message_id,
        gmail_attachment_id=gmail_attachment_id,
    )

    result = evaluation_service.evaluate_resume(
        resume_text,
        evaluation_role,
        resume_parse_ok=resume_parse_ok,
    )

    evaluation_service.apply_evaluation(
        applicant,
        result,
        role=canonical_role if role_issue is None else None,
        assignment_source=(
            role_assignment_source if canonical_role is not None else None
        ),
    )

    if applicant.status == "needs_review":
        reason = _clean_review_reason(review_reason)
        if reason is None:
            reason = _default_review_reason(result["decision"]["review_flags"])
        if reason:
            applicant.decision_reason = reason

    try:
        db.session.add(applicant)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing = _find_existing_attachment(gmail_attachment_id)
        if existing is not None:
            return existing
        raise
    except Exception:
        db.session.rollback()
        raise

    if (
        applicant.status == "rejected"
        and Config.AUTO_SEND_REJECTIONS
        and applicant.email
    ):
        subject, body = rejection_email(applicant.name)
        try:
            gmail_service.send_email(applicant.email, subject, body)
        except Exception as e:
            applicant.ai_reasoning = (
                (applicant.ai_reasoning or "")
                + f"\n[WARNING: rejection email failed to send: {e}]"
            )
            try:
                db.session.commit()
            except Exception:
                db.session.rollback()
                raise

    return applicant
