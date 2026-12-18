from datetime import datetime
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class Applicant(db.Model):
    __table_args__ = (
        db.Index("uq_applicant_gmail_attachment_id", "gmail_attachment_id", unique=True),
    )

    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(db.String(200))
    email = db.Column(db.String(200), nullable=False)
    phone = db.Column(db.String(50))

    resume_filename = db.Column(db.String(300))
    resume_text = db.Column(db.Text)

    source = db.Column(db.String(20))  # "email" or "upload"
    gmail_message_id = db.Column(db.String(200))  # to avoid reprocessing the same email
    gmail_attachment_id = db.Column(db.String(300))  # per-attachment deduplication

    # Role used for screening, plus the criteria snapshot needed to interpret it later.
    role_slug = db.Column(db.String(80), index=True)
    role_title = db.Column(db.String(200))
    role_assignment_source = db.Column(db.String(40))  # upload/gmail_recipient/gmail_label/manual
    role_assigned_at = db.Column(db.DateTime)
    role_criteria_version = db.Column(db.String(32))
    score_threshold = db.Column(db.Integer)

    score = db.Column(db.Integer)
    ai_reasoning = db.Column(db.Text)

    # Structured evaluation summary; detailed evidence lives in evaluation_data.
    recommendation = db.Column(db.String(30))  # advance/do_not_advance/needs_review
    evaluation_confidence = db.Column(db.String(20))  # high/medium/low
    evaluation_model = db.Column(db.String(100))
    evaluated_at = db.Column(db.DateTime)
    resume_parse_ok = db.Column(db.Boolean)
    evaluation_data = db.Column(db.JSON)

    decision_reason = db.Column(db.Text)

    # pending -> just parsed, not yet scored (shouldn't linger)
    # approved_pending -> AI approved, waiting on human click to send acceptance
    # accepted_sent -> acceptance email sent
    # rejected -> AI rejected, rejection email sent (or queued if approval required)
    # rejected_pending -> AI rejected, waiting on human approval (only if AUTO_SEND_REJECTIONS=False)
    # needs_review -> evaluation was unreliable or a role is unassigned; human review required
    status = db.Column(db.String(30), default="pending")

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    decided_at = db.Column(db.DateTime)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "phone": self.phone,
            "source": self.source,
            "score": self.score,
            "ai_reasoning": self.ai_reasoning,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "role_slug": self.role_slug,
            "role_title": self.role_title,
            "role_assignment_source": self.role_assignment_source,
            "role_assigned_at": self.role_assigned_at.isoformat() if self.role_assigned_at else None,
            "role_criteria_version": self.role_criteria_version,
            "score_threshold": self.score_threshold,
            "recommendation": self.recommendation,
            "evaluation_confidence": self.evaluation_confidence,
            "evaluation_model": self.evaluation_model,
            "evaluated_at": self.evaluated_at.isoformat() if self.evaluated_at else None,
            "resume_parse_ok": self.resume_parse_ok,
            "evaluation_data": self.evaluation_data,
            "decision_reason": self.decision_reason,
        }
