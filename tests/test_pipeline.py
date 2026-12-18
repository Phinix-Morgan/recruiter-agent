import unittest
from unittest.mock import patch

from flask import Flask
from sqlalchemy.exc import OperationalError

from config import Config
from models import Applicant, db
from services import pipeline, roles


RESUME_TEXT = (
    "Built Python REST APIs with SQL and automated tests. "
    "I have no Kubernetes experience."
)

ROLE = roles.get_role("backend-developer")


def request_result(payload):
    return {
        "data": payload,
        "response_parse_ok": True,
        "error": None,
        "error_code": None,
    }


def advance_payload():
    return {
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
        "skill_gaps": [
            {
                "skill": "Kubernetes",
                "status": "not_evidenced",
                "reason": "No deployment evidence.",
                "resume_quote": None,
            }
        ],
        "uncertainties": [],
        "informational_notes": ["No location information."],
        "reasons_to_advance": ["Relevant API and SQL delivery."],
        "reasons_not_to_advance": [],
    }


def rejection_payload():
    return {
        "candidate_name": "Model Candidate",
        "candidate_email": "model@example.com",
        "score": 20,
        "recommendation": "do_not_advance",
        "confidence": "high",
        "explanation": "The resume explicitly establishes a required gap.",
        "evidence": [],
        "strengths": [],
        "skill_gaps": [
            {
                "skill": "Kubernetes",
                "status": "demonstrated_absence",
                "reason": "Explicitly states no Kubernetes experience.",
                "resume_quote": "I have no Kubernetes experience.",
            }
        ],
        "uncertainties": [],
        "informational_notes": [],
        "reasons_to_advance": [],
        "reasons_not_to_advance": ["Explicitly no Kubernetes experience."],
    }


class PipelineTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = Flask(__name__)
        cls.app.config.update(
            SQLALCHEMY_DATABASE_URI="sqlite://",
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        db.init_app(cls.app)

    def setUp(self):
        self.context = self.app.app_context()
        self.context.push()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def run_pipeline(
        self,
        *,
        role=ROLE,
        review_reason=None,
        gmail_attachment_id=None,
        gmail_message_id=None,
        role_assignment_source="upload",
        fallback_email="trusted@example.com",
        fallback_name="Trusted Candidate",
        extract_error=None,
        request_error=None,
        request_value=None,
    ):
        with patch(
            "services.pipeline.resume_parser.extract_text"
        ) as extract_text, patch(
            "services.gemini_service.request_role_evaluation"
        ) as request, patch(
            "services.pipeline.gmail_service.send_email"
        ) as send_email, patch(
            "services.gemini_service.screen_resume"
        ) as legacy_screen:
            if extract_error is not None:
                extract_text.side_effect = extract_error
            else:
                extract_text.return_value = RESUME_TEXT

            if request_error is not None:
                request.side_effect = request_error
            else:
                request.return_value = (
                    request_value
                    if request_value is not None
                    else request_result(advance_payload())
                )

            applicant = pipeline.process_resume(
                file_bytes=b"resume-bytes",
                filename="resume.pdf",
                source="email",
                fallback_email=fallback_email,
                fallback_name=fallback_name,
                gmail_message_id=gmail_message_id,
                role=role,
                role_assignment_source=role_assignment_source,
                gmail_attachment_id=gmail_attachment_id,
                review_reason=review_reason,
            )

            return applicant, request, send_email, legacy_screen


class AdvancementTests(PipelineTestCase):
    def test_successful_advance_persists_evaluation_and_role_snapshot(self):
        applicant, request, send_email, legacy_screen = self.run_pipeline(
            gmail_attachment_id="attachment-1",
            gmail_message_id="message-1",
        )

        self.assertEqual(applicant.status, "approved_pending")
        self.assertEqual(applicant.score, 80)
        self.assertEqual(applicant.recommendation, "advance")
        self.assertEqual(applicant.evaluation_confidence, "high")
        self.assertEqual(applicant.evaluation_model, Config.GEMINI_MODEL)
        self.assertEqual(applicant.role_slug, ROLE["slug"])
        self.assertEqual(applicant.role_title, ROLE["title"])
        self.assertEqual(
            applicant.role_criteria_version, roles.role_version(ROLE)
        )
        self.assertEqual(applicant.role_assignment_source, "upload")
        self.assertIsNotNone(applicant.role_assigned_at)
        self.assertIsNotNone(applicant.evaluated_at)
        self.assertEqual(applicant.gmail_message_id, "message-1")
        self.assertEqual(applicant.gmail_attachment_id, "attachment-1")
        self.assertIsNone(applicant.decided_at)
        self.assertIsNone(applicant.decision_reason)
        self.assertTrue(applicant.resume_parse_ok)
        self.assertEqual(
            applicant.evaluation_data["recommendation"], "advance"
        )

        request.assert_called_once()
        self.assertEqual(request.call_args.args[1]["slug"], ROLE["slug"])
        send_email.assert_not_called()
        legacy_screen.assert_not_called()

    def test_model_candidate_metadata_never_overwrites_trusted_identity(self):
        applicant, _, send_email, _ = self.run_pipeline()

        self.assertEqual(applicant.name, "Trusted Candidate")
        self.assertEqual(applicant.email, "trusted@example.com")
        self.assertEqual(applicant.source, "email")
        self.assertEqual(applicant.resume_filename, "resume.pdf")
        self.assertEqual(applicant.resume_text, RESUME_TEXT)
        unverified = applicant.evaluation_data["unverified_candidate_metadata"]
        self.assertEqual(unverified["name"], "Model Candidate")
        self.assertEqual(unverified["email"], "model@example.com")
        self.assertFalse(unverified["verified"])
        send_email.assert_not_called()


class RejectionTests(PipelineTestCase):
    def test_rejection_respects_auto_send_setting(self):
        cases = (
            (True, "rejected"),
            (False, "rejected_pending"),
        )

        for auto_send, expected_status in cases:
            with self.subTest(auto_send=auto_send):
                with patch.object(
                    Config, "AUTO_SEND_REJECTIONS", auto_send
                ):
                    applicant, _, send_email, _ = self.run_pipeline(
                        request_value=request_result(rejection_payload())
                    )

                self.assertEqual(applicant.status, expected_status)
                self.assertEqual(applicant.recommendation, "do_not_advance")
                if auto_send:
                    self.assertIsNotNone(applicant.decided_at)
                    send_email.assert_called_once()
                    self.assertEqual(
                        send_email.call_args.args[0], "trusted@example.com"
                    )
                else:
                    self.assertIsNone(applicant.decided_at)
                    send_email.assert_not_called()


class PersistenceFailureTests(PipelineTestCase):
    def test_commit_failure_rolls_back_and_suppresses_rejection(self):
        session = db.session()
        commit_error = OperationalError(
            "INSERT INTO applicant",
            {},
            RuntimeError("forced commit failure"),
        )

        with patch(
            "services.pipeline.resume_parser.extract_text",
            return_value=RESUME_TEXT,
        ), patch(
            "services.gemini_service.request_role_evaluation",
            return_value=request_result(rejection_payload()),
        ), patch(
            "services.pipeline.gmail_service.send_email"
        ) as send_email, patch.object(
            Config, "AUTO_SEND_REJECTIONS", True
        ), patch.object(
            session, "commit", side_effect=commit_error
        ), patch.object(
            session, "rollback", wraps=session.rollback
        ) as rollback:
            with self.assertRaises(OperationalError):
                pipeline.process_resume(
                    file_bytes=b"resume-bytes",
                    filename="resume.pdf",
                    source="email",
                    fallback_email="trusted@example.com",
                    fallback_name="Trusted Candidate",
                    role=ROLE,
                    role_assignment_source="upload",
                )

        rollback.assert_called_once()
        send_email.assert_not_called()
        self.assertEqual(Applicant.query.count(), 0)


class ReviewTests(PipelineTestCase):
    def test_missing_role_skips_gemini_and_persists_review(self):
        applicant, request, send_email, legacy_screen = self.run_pipeline(
            role=None,
            role_assignment_source=None,
        )

        self.assertEqual(applicant.status, "needs_review")
        self.assertEqual(applicant.score, 0)
        self.assertEqual(applicant.recommendation, "needs_review")
        self.assertIn(
            "role_unassigned", applicant.evaluation_data["review_flags"]
        )
        self.assertIn("No role was assigned", applicant.decision_reason)
        self.assertIsNone(applicant.role_slug)
        self.assertIsNone(applicant.role_title)
        self.assertIsNone(applicant.role_criteria_version)
        self.assertIsNone(applicant.role_assigned_at)
        self.assertIsNone(applicant.role_assignment_source)
        self.assertIsNone(applicant.evaluation_model)
        request.assert_not_called()
        legacy_screen.assert_not_called()
        send_email.assert_not_called()

    def test_invalid_role_skips_gemini_and_does_not_persist_role_snapshot(self):
        invalid_role = dict(ROLE)
        invalid_role["slug"] = "not-in-registry"

        applicant, request, send_email, legacy_screen = self.run_pipeline(
            role=invalid_role,
            review_reason="Role mapping did not match a configured role.",
        )

        self.assertEqual(applicant.status, "needs_review")
        self.assertIn("invalid_role", applicant.evaluation_data["review_flags"])
        self.assertEqual(
            applicant.decision_reason,
            "Role mapping did not match a configured role.",
        )
        self.assertIsNone(applicant.role_slug)
        self.assertIsNone(applicant.role_title)
        self.assertIsNone(applicant.role_criteria_version)
        self.assertIsNone(applicant.role_assigned_at)
        self.assertIsNone(applicant.role_assignment_source)
        self.assertIsNone(applicant.evaluation_model)
        request.assert_not_called()
        legacy_screen.assert_not_called()
        send_email.assert_not_called()

    def test_parse_failure_skips_gemini_and_persists_review(self):
        applicant, request, send_email, legacy_screen = self.run_pipeline(
            extract_error=ValueError("unreadable resume")
        )

        self.assertEqual(applicant.status, "needs_review")
        self.assertFalse(applicant.resume_parse_ok)
        self.assertEqual(applicant.resume_text, "")
        self.assertIn(
            "resume_parse_failed", applicant.evaluation_data["review_flags"]
        )
        self.assertIn("could not be extracted", applicant.decision_reason)
        self.assertEqual(applicant.role_slug, ROLE["slug"])
        self.assertIsNone(applicant.evaluation_model)
        request.assert_not_called()
        legacy_screen.assert_not_called()
        send_email.assert_not_called()

    def test_evaluator_exception_becomes_review_without_email(self):
        applicant, request, send_email, _ = self.run_pipeline(
            request_error=RuntimeError("network down")
        )

        self.assertEqual(applicant.status, "needs_review")
        self.assertIn("api_error", applicant.evaluation_data["review_flags"])
        self.assertIn("network down", applicant.ai_reasoning)
        self.assertEqual(applicant.role_slug, ROLE["slug"])
        self.assertEqual(applicant.evaluation_model, Config.GEMINI_MODEL)
        request.assert_called_once()
        send_email.assert_not_called()

    def test_malformed_evaluator_response_becomes_review_without_email(self):
        applicant, request, send_email, _ = self.run_pipeline(
            request_value={
                "data": None,
                "response_parse_ok": False,
                "error": "unreadable model output",
                "error_code": "invalid_json",
            }
        )

        self.assertEqual(applicant.status, "needs_review")
        self.assertIn(
            "invalid_model_response",
            applicant.evaluation_data["review_flags"],
        )
        self.assertEqual(applicant.evaluation_model, Config.GEMINI_MODEL)
        request.assert_called_once()
        send_email.assert_not_called()


class DuplicateAttachmentTests(PipelineTestCase):
    def test_duplicate_attachment_returns_existing_record_without_email(self):
        with patch(
            "services.pipeline.resume_parser.extract_text",
            return_value=RESUME_TEXT,
        ), patch(
            "services.gemini_service.request_role_evaluation"
        ) as request, patch(
            "services.pipeline.gmail_service.send_email"
        ) as send_email:
            request.return_value = request_result(advance_payload())

            first = pipeline.process_resume(
                file_bytes=b"resume-bytes",
                filename="resume.pdf",
                source="email",
                fallback_email="trusted@example.com",
                fallback_name="Trusted Candidate",
                role=ROLE,
                role_assignment_source="gmail_recipient",
                gmail_attachment_id="attachment-duplicate",
            )
            request.reset_mock()

            second = pipeline.process_resume(
                file_bytes=b"different-bytes",
                filename="different.pdf",
                source="email",
                fallback_email="other@example.com",
                fallback_name="Other Candidate",
                role=ROLE,
                role_assignment_source="gmail_recipient",
                gmail_attachment_id="attachment-duplicate",
            )

        self.assertEqual(second.id, first.id)
        self.assertEqual(Applicant.query.count(), 1)
        self.assertEqual(second.name, "Trusted Candidate")
        self.assertEqual(second.email, "trusted@example.com")
        self.assertEqual(second.resume_filename, "resume.pdf")
        request.assert_not_called()
        send_email.assert_not_called()

    def test_duplicate_race_returns_existing_record_without_email(self):
        with patch(
            "services.pipeline.resume_parser.extract_text",
            return_value=RESUME_TEXT,
        ), patch(
            "services.gemini_service.request_role_evaluation",
            return_value=request_result(advance_payload()),
        ), patch(
            "services.pipeline.gmail_service.send_email"
        ) as send_email, patch(
            "services.pipeline._find_existing_attachment",
            return_value=None,
        ):
            first = pipeline.process_resume(
                file_bytes=b"resume-bytes",
                filename="resume.pdf",
                source="email",
                fallback_email="trusted@example.com",
                fallback_name="Trusted Candidate",
                role=ROLE,
                role_assignment_source="gmail_recipient",
                gmail_attachment_id="attachment-race",
            )

        with patch(
            "services.pipeline.resume_parser.extract_text",
            return_value=RESUME_TEXT,
        ), patch(
            "services.gemini_service.request_role_evaluation",
            return_value=request_result(advance_payload()),
        ), patch(
            "services.pipeline.gmail_service.send_email"
        ) as send_email, patch(
            "services.pipeline._find_existing_attachment",
            side_effect=[None, first],
        ) as find_existing:
            second = pipeline.process_resume(
                file_bytes=b"different-bytes",
                filename="different.pdf",
                source="email",
                fallback_email="other@example.com",
                fallback_name="Other Candidate",
                role=ROLE,
                role_assignment_source="gmail_recipient",
                gmail_attachment_id="attachment-race",
            )

        self.assertEqual(second.id, first.id)
        self.assertEqual(Applicant.query.count(), 1)
        self.assertEqual(second.name, "Trusted Candidate")
        self.assertEqual(second.email, "trusted@example.com")
        self.assertEqual(find_existing.call_count, 2)
        send_email.assert_not_called()


if __name__ == "__main__":
    unittest.main()
