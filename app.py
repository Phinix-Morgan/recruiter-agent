import os
from datetime import datetime

from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from werkzeug.utils import secure_filename

from config import Config
from models import db, Applicant
from services import gmail_service
from services.pipeline import process_resume
from services.email_templates import acceptance_email, rejection_email


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(os.path.join(os.path.dirname(__file__), "instance"), exist_ok=True)

    db.init_app(app)
    with app.app_context():
        db.create_all()

    register_routes(app)
    return app


def register_routes(app):

    # ---------- Public: applicant-facing upload form ----------
    @app.route("/apply", methods=["GET", "POST"])
    def apply():
        if request.method == "GET":
            return render_template("upload.html", job_title=Config.JOB_TITLE)

        name = request.form.get("name")
        email = request.form.get("email")
        file = request.files.get("resume")

        if not email or not file or file.filename == "":
            flash("Name, email and a resume file are required.", "error")
            return redirect(url_for("apply"))

        ext = os.path.splitext(file.filename)[1].lower()
        if ext not in Config.ALLOWED_RESUME_EXT:
            flash("Resume must be a PDF or DOCX file.", "error")
            return redirect(url_for("apply"))

        filename = secure_filename(file.filename)
        file_bytes = file.read()

        # save a copy for the record
        save_path = os.path.join(app.config["UPLOAD_FOLDER"], f"{datetime.utcnow().timestamp()}_{filename}")
        with open(save_path, "wb") as f:
            f.write(file_bytes)

        process_resume(
            file_bytes=file_bytes,
            filename=filename,
            source="upload",
            fallback_email=email,
            fallback_name=name,
        )

        flash("Thanks! Your application has been received.", "success")
        return redirect(url_for("apply"))

    # ---------- Admin: dashboard ----------
    @app.route("/")
    def dashboard():
        approved_pending = Applicant.query.filter_by(status="approved_pending").order_by(Applicant.score.desc()).all()
        rejected_pending = Applicant.query.filter_by(status="rejected_pending").order_by(Applicant.created_at.desc()).all()
        stats = {
            "total": Applicant.query.count(),
            "approved_pending": len(approved_pending),
            "accepted_sent": Applicant.query.filter_by(status="accepted_sent").count(),
            "rejected": Applicant.query.filter(Applicant.status.in_(["rejected", "rejected_pending"])).count(),
        }
        return render_template(
            "dashboard.html",
            approved_pending=approved_pending,
            rejected_pending=rejected_pending,
            stats=stats,
            auto_reject=Config.AUTO_SEND_REJECTIONS,
        )

    # ---------- Admin: trigger a mailbox check ----------
    @app.route("/check-inbox", methods=["POST"])
    def check_inbox():
        try:
            items = gmail_service.fetch_resume_emails()
        except Exception as e:
            flash(f"Inbox check failed: {e}", "error")
            return redirect(url_for("dashboard"))

        processed = 0
        failed = 0
        for item in items:
            item_had_failure = False
            for filename, file_bytes in item["attachments"]:
                # avoid double-processing the same email if it has multiple attachments loop-wise;
                # this is fine since each attachment could be a distinct candidate's resume
                existing = Applicant.query.filter_by(gmail_message_id=item["message_id"]).first()
                if existing:
                    continue
                try:
                    process_resume(
                        file_bytes=file_bytes,
                        filename=filename,
                        source="email",
                        fallback_email=item["sender_email"],
                        fallback_name=item["sender_name"],
                        gmail_message_id=item["message_id"],
                    )
                    processed += 1
                except Exception as e:
                    # one broken resume (bad PDF, unreadable file, etc.) shouldn't
                    # stop the rest of the batch from being processed
                    failed += 1
                    item_had_failure = True
                    print(f"Failed to process {filename} from {item['sender_email']}: {e}")

            if not item_had_failure:
                # only mark read once every attachment in this email succeeded —
                # otherwise leave it unread so the next "check inbox" retries it
                try:
                    gmail_service.mark_as_read(item["message_id"])
                except Exception as e:
                    print(f"Failed to mark message {item['message_id']} as read: {e}")

        msg = f"Processed {processed} new application(s) from inbox."
        if failed:
            msg += f" {failed} failed and were left unread for retry (check server logs)."
        flash(msg, "success" if not failed else "error")
        return redirect(url_for("dashboard"))

    # ---------- Admin: approve -> send acceptance email ----------
    @app.route("/approve/<int:applicant_id>", methods=["POST"])
    def approve(applicant_id):
        applicant = Applicant.query.get_or_404(applicant_id)
        if applicant.status != "approved_pending":
            flash("This applicant isn't awaiting approval.", "error")
            return redirect(url_for("dashboard"))

        if not applicant.email:
            flash("No email address on file for this applicant — can't send.", "error")
            return redirect(url_for("dashboard"))

        subject, body = acceptance_email(applicant.name)
        gmail_service.send_email(applicant.email, subject, body)

        applicant.status = "accepted_sent"
        applicant.decided_at = datetime.utcnow()
        db.session.commit()

        flash(f"Acceptance email sent to {applicant.email}.", "success")
        return redirect(url_for("dashboard"))

    # ---------- Admin: manually reject (skips AI, e.g. override) ----------
    @app.route("/reject/<int:applicant_id>", methods=["POST"])
    def reject(applicant_id):
        applicant = Applicant.query.get_or_404(applicant_id)
        if applicant.email:
            subject, body = rejection_email(applicant.name)
            gmail_service.send_email(applicant.email, subject, body)
        applicant.status = "rejected"
        applicant.decided_at = datetime.utcnow()
        db.session.commit()
        flash("Rejection email sent.", "success")
        return redirect(url_for("dashboard"))

    # ---------- Reference lists ----------
    @app.route("/approved-list")
    def approved_list():
        applicants = Applicant.query.filter(Applicant.status.in_(["approved_pending", "accepted_sent"])) \
            .order_by(Applicant.score.desc()).all()
        return render_template("list.html", title="Approved Applicants", applicants=applicants)

    @app.route("/rejected-list")
    def rejected_list():
        applicants = Applicant.query.filter(Applicant.status.in_(["rejected", "rejected_pending"])) \
            .order_by(Applicant.created_at.desc()).all()
        return render_template("list.html", title="Rejected Applicants", applicants=applicants)


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    app.run(debug=True, host="0.0.0.0", port=port)
