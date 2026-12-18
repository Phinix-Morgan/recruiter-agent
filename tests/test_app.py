import io
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy.exc import OperationalError

_TEST_ROOT = tempfile.mkdtemp(prefix="recruiter-agent-tests-")
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["INSTANCE_DIR"] = _TEST_ROOT
os.environ["UPLOAD_FOLDER"] = os.path.join(_TEST_ROOT, "resumes")
os.environ["ROLES_FILE"] = ""
os.environ["GMAIL_ROLE_MAP_JSON"] = ""
os.environ["SECRET_KEY"] = "test-secret"

import config

config.Config.SQLALCHEMY_DATABASE_URI = "sqlite://"
config.Config.UPLOAD_FOLDER = os.path.join(_TEST_ROOT, "resumes")
config.Config.ROLES_FILE = ""
config.Config.GMAIL_ROLE_MAP_JSON = ""
config.Config.SECRET_KEY = "test-secret"
config.Config.GMAIL_CREDENTIALS_FILE = os.path.join(
    _TEST_ROOT, "credentials.json"
)
config.Config.GMAIL_TOKEN_FILE = os.path.join(_TEST_ROOT, "token.json")

import app as app_module
from models import Applicant, db
from services import role_mapping


def tearDownModule():
    shutil.rmtree(_TEST_ROOT, ignore_errors=True)


def advance_result():
    return {
        "data": {
            "candidate_name": "Model Candidate",
            "candidate_email": "model@example.com",
            "score": 80,
            "recommendation": "advance",
            "confidence": "high",
            "explanation": "Verified backend evidence supports this role.",
            "evidence": [
                {
                    "claim": "Python API delivery",
                    "resume_quote": "Built Python REST APIs",
                }
            ],
            "strengths": ["Python API delivery"],
            "skill_gaps": [],
            "uncertainties": [],
            "informational_notes": [],
            "reasons_to_advance": ["Relevant API delivery."],
            "reasons_not_to_advance": [],
        },
        "response_parse_ok": True,
        "error": None,
        "error_code": None,
    }


class ConfigurationTests(unittest.TestCase):
    def test_invalid_gmail_role_mapping_fails_app_startup(self):
        invalid = '{"recipients": {"jobs@example.com": "not-a-role"}}'

        with patch.object(
            config.Config, "GMAIL_ROLE_MAP_JSON", invalid
        ), self.assertRaisesRegex(
            role_mapping.RoleMappingError, "unknown role slug"
        ):
            app_module.create_app()


class ApplyRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()
        app_module.app.config["GMAIL_ROLE_MAP"] = role_mapping.load_mapping("")
        self.upload_folder = app_module.app.config["UPLOAD_FOLDER"]
        for entry in os.listdir(self.upload_folder):
            path = os.path.join(self.upload_folder, entry)
            if os.path.isfile(path):
                os.remove(path)
        with app_module.app.app_context():
            db.drop_all()
            db.create_all()

    def submit_application(self, role_slug):
        return self.client.post(
            "/apply",
            data={
                "name": "Jane Smith",
                "email": "jane@example.com",
                "role_slug": role_slug,
                "resume": (io.BytesIO(b"%PDF-1.4 test"), "resume.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )

    def test_get_lists_grouped_roles_without_recruiter_navigation(self):
        response = self.client.get("/apply")
        html = response.data

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'name="role_slug"', html)
        self.assertIn(b'id="roleSlug"', html)
        self.assertIn(b"Select a role", html)
        self.assertIn(b'<optgroup label="Software Engineering">', html)
        self.assertIn(b'value="backend-developer"', html)
        self.assertIn(b">Backend Engineer<", html)
        self.assertNotIn(b'id="sidebar"', html)
        self.assertNotIn(b"/approved-list", html)
        self.assertNotIn(b"/rejected-list", html)

    def test_missing_role_is_rejected_before_processing(self):
        with patch("app.process_resume") as process_resume:
            response = self.submit_application("")

        process_resume.assert_not_called()
        self.assertIn(b"Please select a valid role.", response.data)
        self.assertEqual(os.listdir(self.upload_folder), [])

    def test_invalid_role_is_rejected_before_processing(self):
        with patch("app.process_resume") as process_resume:
            response = self.submit_application("not-a-real-role")

        process_resume.assert_not_called()
        self.assertIn(b"Please select a valid role.", response.data)
        self.assertEqual(os.listdir(self.upload_folder), [])

    def test_valid_role_is_accepted_with_role_pipeline_arguments(self):
        with patch("app.process_resume") as process_resume:
            response = self.submit_application("backend-developer")

        process_resume.assert_called_once()
        kwargs = process_resume.call_args.kwargs
        self.assertEqual(kwargs["filename"], "resume.pdf")
        self.assertEqual(kwargs["source"], "upload")
        self.assertEqual(kwargs["fallback_email"], "jane@example.com")
        self.assertEqual(kwargs["fallback_name"], "Jane Smith")
        self.assertEqual(kwargs["role"]["slug"], "backend-developer")
        self.assertEqual(kwargs["role"]["title"], "Backend Engineer")
        self.assertEqual(kwargs["role_assignment_source"], "upload")
        self.assertIn(b"Thanks! Your application has been received.", response.data)
        self.assertEqual(len(os.listdir(self.upload_folder)), 1)


class CheckInboxTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()
        app_module.app.config["GMAIL_ROLE_MAP"] = role_mapping.load_mapping("")
        with app_module.app.app_context():
            db.drop_all()
            db.create_all()

    def set_mapping(self, recipients=None, labels=None):
        data = {}
        if recipients is not None:
            data["recipients"] = recipients
        if labels is not None:
            data["labels"] = labels
        raw = json.dumps(data) if data else ""
        app_module.app.config["GMAIL_ROLE_MAP"] = role_mapping.load_mapping(raw)

    def attachment(self, filename, *, key, data=b"%PDF-1.4 test"):
        return {
            "filename": filename,
            "file_bytes": data,
            "attachment_id": key,
            "attachment_key": key,
        }

    def item(self, attachments, *, recipients=None, labels=None):
        return {
            "message_id": "message-1",
            "sender_email": "jane@example.com",
            "sender_name": "Jane Smith",
            "subject": "Application",
            "recipients": recipients or [],
            "labels": labels or [],
            "attachments": attachments,
        }

    def test_recipient_mapping_takes_precedence_and_uses_attachment_key(self):
        self.set_mapping(
            recipients={"backend-jobs@example.com": "backend-developer"},
            labels={"Applications/Product": "product-manager"},
        )
        item = self.item(
            [self.attachment("resume.pdf", key="attachment-1")],
            recipients=["backend-jobs@example.com"],
            labels=["Applications/Product"],
        )

        with patch(
            "app.gmail_service.fetch_resume_emails", return_value=[item]
        ) as fetch, patch("app.process_resume") as process_resume, patch(
            "app.gmail_service.mark_as_read"
        ) as mark_as_read:
            self.client.post("/check-inbox", follow_redirects=True)

        fetch.assert_called_once_with(
            extra_labels=["Applications/Product"]
        )
        process_resume.assert_called_once()
        kwargs = process_resume.call_args.kwargs
        self.assertEqual(kwargs["role"]["slug"], "backend-developer")
        self.assertEqual(kwargs["role_assignment_source"], "gmail_recipient")
        self.assertEqual(kwargs["gmail_attachment_id"], "attachment-1")
        self.assertEqual(kwargs["gmail_message_id"], "message-1")
        self.assertIsNone(kwargs["review_reason"])
        mark_as_read.assert_called_once_with("message-1")

    def test_label_mapping_is_used_only_when_no_recipient_matches(self):
        self.set_mapping(
            recipients={"backend-jobs@example.com": "backend-developer"},
            labels={"Applications/Frontend": "frontend-developer"},
        )
        item = self.item(
            [self.attachment("resume.pdf", key="attachment-1")],
            recipients=["unknown@example.com"],
            labels=["applications/frontend"],
        )

        with patch(
            "app.gmail_service.fetch_resume_emails", return_value=[item]
        ), patch("app.process_resume") as process_resume, patch(
            "app.gmail_service.mark_as_read"
        ) as mark_as_read:
            self.client.post("/check-inbox", follow_redirects=True)

        kwargs = process_resume.call_args.kwargs
        self.assertEqual(kwargs["role"]["slug"], "frontend-developer")
        self.assertEqual(kwargs["role_assignment_source"], "gmail_label")
        mark_as_read.assert_called_once_with("message-1")

    def test_ambiguous_recipients_do_not_fall_back_to_labels(self):
        self.set_mapping(
            recipients={
                "backend-jobs@example.com": "backend-developer",
                "design-jobs@example.com": "ui-ux-designer",
            },
            labels={"Applications/Product": "product-manager"},
        )
        item = self.item(
            [self.attachment("resume.pdf", key="attachment-1")],
            recipients=[
                "backend-jobs@example.com",
                "design-jobs@example.com",
            ],
            labels=["Applications/Product"],
        )

        with patch(
            "app.gmail_service.fetch_resume_emails", return_value=[item]
        ), patch("app.process_resume") as process_resume, patch(
            "app.gmail_service.mark_as_read"
        ) as mark_as_read:
            self.client.post("/check-inbox", follow_redirects=True)

        kwargs = process_resume.call_args.kwargs
        self.assertIsNone(kwargs["role"])
        self.assertIsNone(kwargs["role_assignment_source"])
        self.assertIn("Ambiguous Gmail role mapping", kwargs["review_reason"])
        mark_as_read.assert_called_once_with("message-1")

    def test_unmatched_mapping_persists_needs_review_and_marks_read(self):
        item = self.item(
            [self.attachment("resume.pdf", key="attachment-1")],
            recipients=["unknown@example.com"],
            labels=["Inbox"],
        )

        with patch(
            "app.gmail_service.fetch_resume_emails", return_value=[item]
        ), patch(
            "services.pipeline.resume_parser.extract_text",
            return_value="Resume text.",
        ), patch(
            "services.gemini_service.request_role_evaluation"
        ) as request, patch(
            "app.gmail_service.mark_as_read"
        ) as mark_as_read:
            self.client.post("/check-inbox", follow_redirects=True)

        with app_module.app.app_context():
            applicant = Applicant.query.one()
            self.assertEqual(applicant.status, "needs_review")
            self.assertIsNone(applicant.role_slug)
            self.assertEqual(applicant.gmail_message_id, "message-1")
            self.assertEqual(applicant.gmail_attachment_id, "attachment-1")
            self.assertIn(
                "No Gmail role mapping matched", applicant.decision_reason
            )
        request.assert_not_called()
        mark_as_read.assert_called_once_with("message-1")

    def test_multiple_attachments_in_one_email_are_processed_independently(self):
        item = self.item(
            [
                self.attachment(
                    "first.pdf", key="attachment-1", data=b"%PDF first"
                ),
                self.attachment(
                    "second.pdf", key="attachment-2", data=b"%PDF second"
                ),
            ],
            recipients=["unknown@example.com"],
        )

        with patch(
            "app.gmail_service.fetch_resume_emails", return_value=[item]
        ), patch(
            "services.pipeline.resume_parser.extract_text",
            return_value="Resume text.",
        ), patch(
            "services.gemini_service.request_role_evaluation"
        ) as request, patch(
            "app.gmail_service.mark_as_read"
        ) as mark_as_read:
            self.client.post("/check-inbox", follow_redirects=True)

        with app_module.app.app_context():
            applicants = Applicant.query.order_by(Applicant.id).all()
            self.assertEqual(len(applicants), 2)
            self.assertEqual(
                [applicant.resume_filename for applicant in applicants],
                ["first.pdf", "second.pdf"],
            )
            self.assertEqual(
                [applicant.gmail_attachment_id for applicant in applicants],
                ["attachment-1", "attachment-2"],
            )
        request.assert_not_called()
        mark_as_read.assert_called_once_with("message-1")

    def test_confirmed_duplicate_is_safely_processed_without_reevaluation(self):
        self.set_mapping(
            recipients={"backend-jobs@example.com": "backend-developer"}
        )
        with app_module.app.app_context():
            db.session.add(
                Applicant(
                    name="Existing Candidate",
                    email="existing@example.com",
                    source="email",
                    gmail_message_id="message-1",
                    gmail_attachment_id="attachment-1",
                    status="needs_review",
                )
            )
            db.session.commit()

        item = self.item(
            [
                self.attachment(
                    "duplicate.pdf", key="attachment-1", data=b"%PDF old"
                ),
                self.attachment(
                    "new.pdf", key="attachment-2", data=b"%PDF new"
                ),
            ],
            recipients=["backend-jobs@example.com"],
        )

        with patch(
            "app.gmail_service.fetch_resume_emails", return_value=[item]
        ), patch(
            "services.pipeline.resume_parser.extract_text",
            return_value="Built Python REST APIs with SQL.",
        ), patch(
            "services.gemini_service.request_role_evaluation",
            return_value=advance_result(),
        ) as request, patch(
            "app.gmail_service.send_email"
        ) as send_email, patch(
            "app.gmail_service.mark_as_read"
        ) as mark_as_read:
            self.client.post("/check-inbox", follow_redirects=True)

        with app_module.app.app_context():
            self.assertEqual(Applicant.query.count(), 2)
            new_applicant = Applicant.query.filter_by(
                gmail_attachment_id="attachment-2"
            ).one()
            self.assertEqual(new_applicant.resume_filename, "new.pdf")
            self.assertEqual(new_applicant.role_slug, "backend-developer")
            self.assertEqual(new_applicant.status, "approved_pending")

        request.assert_called_once()
        send_email.assert_not_called()
        mark_as_read.assert_called_once_with("message-1")

    def test_missing_attachment_ids_persist_distinct_fallback_records(self):
        item = self.item(
            [
                self.attachment(
                    "first.pdf",
                    key="fallback:message-1:0:samehash",
                    data=b"identical",
                ),
                self.attachment(
                    "second.pdf",
                    key="fallback:message-1:1:samehash",
                    data=b"identical",
                ),
            ],
            recipients=["unknown@example.com"],
        )

        with patch(
            "app.gmail_service.fetch_resume_emails", return_value=[item]
        ), patch(
            "services.pipeline.resume_parser.extract_text",
            return_value="Resume text.",
        ), patch(
            "app.gmail_service.mark_as_read"
        ) as mark_as_read:
            self.client.post("/check-inbox", follow_redirects=True)

        with app_module.app.app_context():
            applicants = Applicant.query.order_by(Applicant.id).all()
            self.assertEqual(len(applicants), 2)
            self.assertEqual(
                {applicant.gmail_attachment_id for applicant in applicants},
                {
                    "fallback:message-1:0:samehash",
                    "fallback:message-1:1:samehash",
                },
            )
        mark_as_read.assert_called_once_with("message-1")

    def test_check_inbox_does_not_mark_read_when_processing_fails(self):
        item = self.item(
            [self.attachment("resume.pdf", key="attachment-1")]
        )

        with patch(
            "app.gmail_service.fetch_resume_emails", return_value=[item]
        ), patch(
            "app.process_resume", side_effect=RuntimeError("database unavailable")
        ), patch(
            "app.gmail_service.mark_as_read"
        ) as mark_as_read:
            response = self.client.post("/check-inbox", follow_redirects=True)

        mark_as_read.assert_not_called()
        self.assertIn(b"failed and were left unread for retry", response.data)

    def test_check_inbox_continues_after_commit_failure_without_marking_read(
        self,
    ):
        item = self.item(
            [
                self.attachment(
                    "first.pdf", key="attachment-1", data=b"%PDF first"
                ),
                self.attachment(
                    "second.pdf", key="attachment-2", data=b"%PDF second"
                ),
            ]
        )

        with app_module.app.app_context():
            session = db.session()
            original_commit = session.commit
            commit_calls = {"count": 0}

            def flaky_commit():
                commit_calls["count"] += 1
                if commit_calls["count"] == 1:
                    raise OperationalError(
                        "INSERT INTO applicant",
                        {},
                        RuntimeError("forced commit failure"),
                    )
                return original_commit()

            with patch(
                "app.gmail_service.fetch_resume_emails", return_value=[item]
            ), patch(
                "app.gmail_service.mark_as_read"
            ) as mark_as_read, patch(
                "app.gmail_service.send_email"
            ) as send_email, patch(
                "services.pipeline.resume_parser.extract_text",
                return_value="Resume text.",
            ), patch.object(
                session, "commit", side_effect=flaky_commit
            ), patch.object(
                session, "rollback", wraps=session.rollback
            ) as rollback:
                response = self.client.post(
                    "/check-inbox", follow_redirects=True
                )

            self.assertGreaterEqual(rollback.call_count, 1)
            self.assertEqual(commit_calls["count"], 2)
            self.assertEqual(Applicant.query.count(), 1)
            self.assertEqual(
                Applicant.query.one().resume_filename, "second.pdf"
            )

        mark_as_read.assert_not_called()
        send_email.assert_not_called()
        self.assertIn(b"1 failed and were left unread", response.data)


if __name__ == "__main__":
    unittest.main()
