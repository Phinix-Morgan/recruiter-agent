import unittest
from datetime import datetime

from flask import Flask
from sqlalchemy import inspect

from models import Applicant, db


class ApplicantSerializationTests(unittest.TestCase):
    def test_legacy_keys_and_values_are_preserved(self):
        created = datetime(2026, 1, 2, 3, 4, 5)
        applicant = Applicant(
            id=7,
            name="Ada Lovelace",
            email="ada@example.com",
            phone="123",
            source="upload",
            score=88,
            ai_reasoning="Strong evidence.",
            status="approved_pending",
            created_at=created,
        )

        data = applicant.to_dict()

        self.assertEqual(data["id"], 7)
        self.assertEqual(data["name"], "Ada Lovelace")
        self.assertEqual(data["email"], "ada@example.com")
        self.assertEqual(data["phone"], "123")
        self.assertEqual(data["source"], "upload")
        self.assertEqual(data["score"], 88)
        self.assertEqual(data["ai_reasoning"], "Strong evidence.")
        self.assertEqual(data["status"], "approved_pending")
        self.assertEqual(data["created_at"], "2026-01-02T03:04:05")

    def test_new_fields_serialize_without_requiring_an_app_context(self):
        assigned = datetime(2026, 2, 3, 4, 5, 6)
        evaluated = datetime(2026, 2, 3, 4, 6, 7)
        evaluation = {
            "explanation": "Evidence supports the core requirements.",
            "evidence": [{"claim": "Python", "resume_quote": "Built Python services"}],
            "strengths": ["Production Python"],
            "skill_gaps": [
                {"skill": "Kubernetes", "status": "not_evidenced", "reason": "No mention"}
            ],
            "uncertainties": [],
            "reasons_to_advance": ["Relevant delivery experience"],
            "reasons_not_to_advance": [],
        }
        applicant = Applicant(
            email="ada@example.com",
            role_slug="backend-developer",
            role_title="Backend Engineer",
            role_assignment_source="upload",
            role_assigned_at=assigned,
            role_criteria_version="abc123",
            score_threshold=70,
            recommendation="advance",
            evaluation_confidence="high",
            evaluation_model="gemini-test",
            evaluated_at=evaluated,
            resume_parse_ok=True,
            evaluation_data=evaluation,
            decision_reason="Reviewed by recruiter.",
        )

        data = applicant.to_dict()

        self.assertEqual(data["role_slug"], "backend-developer")
        self.assertEqual(data["role_title"], "Backend Engineer")
        self.assertEqual(data["role_assignment_source"], "upload")
        self.assertEqual(data["role_assigned_at"], "2026-02-03T04:05:06")
        self.assertEqual(data["role_criteria_version"], "abc123")
        self.assertEqual(data["score_threshold"], 70)
        self.assertEqual(data["recommendation"], "advance")
        self.assertEqual(data["evaluation_confidence"], "high")
        self.assertEqual(data["evaluation_model"], "gemini-test")
        self.assertEqual(data["evaluated_at"], "2026-02-03T04:06:07")
        self.assertIs(data["resume_parse_ok"], True)
        self.assertEqual(data["evaluation_data"], evaluation)
        self.assertEqual(data["decision_reason"], "Reviewed by recruiter.")

    def test_legacy_record_gets_null_new_fields(self):
        data = Applicant(email="legacy@example.com").to_dict()

        for key in (
            "role_slug",
            "role_title",
            "role_assignment_source",
            "role_assigned_at",
            "role_criteria_version",
            "score_threshold",
            "recommendation",
            "evaluation_confidence",
            "evaluation_model",
            "evaluated_at",
            "resume_parse_ok",
            "evaluation_data",
            "decision_reason",
        ):
            with self.subTest(key=key):
                self.assertIsNone(data[key])

    def test_personal_and_gmail_identifiers_are_not_serialized(self):
        data = Applicant(
            email="ada@example.com",
            resume_filename="ada.pdf",
            resume_text="Private resume text",
            gmail_message_id="message-1",
            gmail_attachment_id="attachment-1",
        ).to_dict()

        self.assertNotIn("resume_text", data)
        self.assertNotIn("resume_filename", data)
        self.assertNotIn("gmail_message_id", data)
        self.assertNotIn("gmail_attachment_id", data)


class ApplicantSchemaTests(unittest.TestCase):
    def test_create_all_includes_nullable_role_evaluation_and_dedupe_fields(self):
        app = Flask(__name__)
        app.config.update(
            SQLALCHEMY_DATABASE_URI="sqlite://",
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        db.init_app(app)

        with app.app_context():
            db.create_all()
            inspector = inspect(db.engine)
            columns = {
                column["name"]: column
                for column in inspector.get_columns("applicant")
            }
            indexes = {
                index["name"]: index
                for index in inspector.get_indexes("applicant")
            }
            db.drop_all()

        expected_new_columns = {
            "role_slug": "VARCHAR(80)",
            "role_title": "VARCHAR(200)",
            "role_assignment_source": "VARCHAR(40)",
            "role_assigned_at": "DATETIME",
            "role_criteria_version": "VARCHAR(32)",
            "score_threshold": "INTEGER",
            "recommendation": "VARCHAR(30)",
            "evaluation_confidence": "VARCHAR(20)",
            "evaluation_model": "VARCHAR(100)",
            "evaluated_at": "DATETIME",
            "resume_parse_ok": "BOOLEAN",
            "evaluation_data": "JSON",
            "decision_reason": "TEXT",
            "gmail_attachment_id": "VARCHAR(300)",
        }
        for name, expected_type in expected_new_columns.items():
            with self.subTest(column=name):
                self.assertIn(name, columns)
                self.assertTrue(columns[name]["nullable"])
                self.assertIsNone(columns[name]["default"])
                self.assertEqual(str(columns[name]["type"]), expected_type)

        self.assertFalse(columns["email"]["nullable"])
        self.assertIn("gmail_message_id", columns)

        attachment_index = indexes["uq_applicant_gmail_attachment_id"]
        self.assertTrue(attachment_index["unique"])
        self.assertEqual(attachment_index["column_names"], ["gmail_attachment_id"])


if __name__ == "__main__":
    unittest.main()
