from datetime import datetime
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class Applicant(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(db.String(200))
    email = db.Column(db.String(200), nullable=False)
    phone = db.Column(db.String(50))

    resume_filename = db.Column(db.String(300))
    resume_text = db.Column(db.Text)

    source = db.Column(db.String(20))  # "email" or "upload"
    gmail_message_id = db.Column(db.String(200))  # to avoid reprocessing the same email

    score = db.Column(db.Integer)
    ai_reasoning = db.Column(db.Text)

    # pending -> just parsed, not yet scored (shouldn't linger)
    # approved_pending -> AI approved, waiting on human click to send acceptance
    # accepted_sent -> acceptance email sent
    # rejected -> AI rejected, rejection email sent (or queued if approval required)
    # rejected_pending -> AI rejected, waiting on human approval (only if AUTO_SEND_REJECTIONS=False)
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
        }
