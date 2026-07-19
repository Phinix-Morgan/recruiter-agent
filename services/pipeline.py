from datetime import datetime

from config import Config
from models import db, Applicant
from services import gemini_service, gmail_service, resume_parser
from services.email_templates import rejection_email


def process_resume(
    file_bytes: bytes,
    filename: str,
    source: str,
    fallback_email: str = None,
    fallback_name: str = None,
    gmail_message_id: str = None,
) -> Applicant:
    """Full pipeline for one resume: extract text -> score -> classify -> act.

    Returns the created Applicant row.
    """
    resume_text = resume_parser.extract_text(file_bytes, filename)
    result = gemini_service.screen_resume(resume_text)

    name = result.get("candidate_name") or fallback_name
    email = result.get("candidate_email") or fallback_email
    score = result["score"]
    reasoning = result["reasoning"]

    applicant = Applicant(
        name=name,
        email=email,
        resume_filename=filename,
        resume_text=resume_text,
        source=source,
        gmail_message_id=gmail_message_id,
        score=score,
        ai_reasoning=reasoning,
    )

    if score >= Config.MIN_SCORE_TO_ADVANCE:
        applicant.status = "approved_pending"  # waits for human click to send acceptance
    else:
        if Config.AUTO_SEND_REJECTIONS:
            applicant.status = "rejected"
            applicant.decided_at = datetime.utcnow()
        else:
            applicant.status = "rejected_pending"  # waits for human approval too

    db.session.add(applicant)
    db.session.commit()

    if applicant.status == "rejected" and email:
        subject, body = rejection_email(name)
        try:
            gmail_service.send_email(email, subject, body)
        except Exception as e:
            # don't let an email failure lose the applicant record
            applicant.ai_reasoning += f"\n[WARNING: rejection email failed to send: {e}]"
            db.session.commit()

    return applicant
