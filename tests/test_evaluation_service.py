import unittest
from datetime import datetime
from unittest.mock import patch

from flask import Flask

from config import Config
from models import Applicant, db
from services import evaluation_service, roles


RESUME_TEXT = (
    "Built Python REST APIs with SQL and automated tests. "
    "I have no Kubernetes experience."
)

ROLE = roles.get_role("backend-developer")


def evaluation_payload(**overrides):
    payload = {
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
                "reason": "Not mentioned as a deployed skill.",
                "resume_quote": None,
            }
        ],
        "uncertainties": [],
        "informational_notes": ["No location information."],
        "reasons_to_advance": ["Relevant API and SQL delivery."],
        "reasons_not_to_advance": [],
    }
    payload.update(overrides)
    return payload


def request_result(payload):
    return {
        "data": payload,
        "response_parse_ok": True,
        "error": None,
        "error_code": None,
    }


def rejection_payload(**overrides):
    payload = evaluation_payload(
        score=20,
        recommendation="do_not_advance",
        confidence="medium",
        explanation="The resume explicitly establishes a required gap.",
        evidence=[],
        skill_gaps=[
            {
                "skill": "Kubernetes",
                "status": "demonstrated_absence",
                "reason": "Explicitly states no Kubernetes experience.",
                "resume_quote": "I have no Kubernetes experience.",
            }
        ],
        reasons_to_advance=[],
        reasons_not_to_advance=["Explicitly no Kubernetes experience."],
    )
    payload.update(overrides)
    return payload


class EvaluationTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = Flask(__name__)
        cls.app.config.update(
            SQLALCHEMY_DATABASE_URI="sqlite://",
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        db.init_app(cls.app)

    def setUp(self):
        with self.app.app_context():
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()


class ThresholdTests(EvaluationTestCase):
    def test_role_threshold_is_used_when_present(self):
        role = dict(ROLE)
        role["min_score_to_advance"] = 42

        info = evaluation_service.resolve_threshold(role)

        self.assertEqual(info, {"value": 42, "source": "role"})

    def test_explicit_zero_role_threshold_is_not_treated_as_missing(self):
        role = dict(ROLE)
        role["min_score_to_advance"] = 0

        info = evaluation_service.resolve_threshold(role)

        self.assertEqual(info, {"value": 0, "source": "role"})

    def test_config_threshold_is_used_when_role_has_none(self):
        with patch.object(evaluation_service.Config, "MIN_SCORE_TO_ADVANCE", 70):
            info = evaluation_service.resolve_threshold(ROLE)

        self.assertEqual(info, {"value": 70, "source": "config"})

    def test_invalid_role_threshold_falls_back_to_config(self):
        role = dict(ROLE)
        role["min_score_to_advance"] = 101

        with patch.object(evaluation_service.Config, "MIN_SCORE_TO_ADVANCE", 65):
            info = evaluation_service.resolve_threshold(role)

        self.assertEqual(info, {"value": 65, "source": "config"})


class ValidationTests(EvaluationTestCase):
    def test_evidence_quote_matching_normalises_case_and_whitespace(self):
        payload = evaluation_payload(
            evidence=[
                {
                    "claim": "Python API delivery",
                    "resume_quote": "  built   PYTHON rest apis ",
                }
            ]
        )

        evaluation = evaluation_service.validate_evaluation(payload, RESUME_TEXT)

        self.assertTrue(evaluation["evidence"][0]["verified"])
        self.assertNotIn("unverified_evidence", evaluation["review_flags"])

    def test_unverified_quote_is_marked_and_flagged(self):
        payload = evaluation_payload(
            evidence=[
                {
                    "claim": "Python API delivery",
                    "resume_quote": "Built Python REST APIs",
                },
                {
                    "claim": "Kubernetes delivery",
                    "resume_quote": "Deployed Kubernetes clusters",
                },
            ]
        )

        evaluation = evaluation_service.validate_evaluation(payload, RESUME_TEXT)

        self.assertTrue(evaluation["evidence"][0]["verified"])
        self.assertFalse(evaluation["evidence"][1]["verified"])
        self.assertIn("unverified_evidence", evaluation["review_flags"])

    def test_verified_absence_quote_is_accepted(self):
        payload = evaluation_payload(
            recommendation="do_not_advance",
            score=20,
            confidence="medium",
            evidence=[],
            skill_gaps=[
                {
                    "skill": "Kubernetes",
                    "status": "demonstrated_absence",
                    "reason": "Explicitly states no Kubernetes experience.",
                    "resume_quote": "I have no Kubernetes experience.",
                }
            ],
            reasons_to_advance=[],
            reasons_not_to_advance=["Explicitly no Kubernetes experience."],
        )

        evaluation = evaluation_service.validate_evaluation(payload, RESUME_TEXT)

        gap = evaluation["skill_gaps"][0]
        self.assertEqual(gap["status"], "demonstrated_absence")
        self.assertTrue(gap["verified"])
        self.assertNotIn(
            "unverified_demonstrated_absence", evaluation["review_flags"]
        )

    def test_keyword_quote_alone_cannot_support_demonstrated_absence(self):
        resume = "Kubernetes is listed in my toolkit."
        payload = evaluation_payload(
            skill_gaps=[
                {
                    "skill": "Kubernetes",
                    "status": "demonstrated_absence",
                    "reason": "Claims a gap.",
                    "resume_quote": "Kubernetes is listed in my toolkit.",
                }
            ]
        )

        evaluation = evaluation_service.validate_evaluation(payload, resume)

        gap = evaluation["skill_gaps"][0]
        self.assertEqual(gap["status"], "not_evidenced")
        self.assertFalse(gap["verified"])
        self.assertIn(
            "unverified_demonstrated_absence", evaluation["review_flags"]
        )

    def test_generic_negation_does_not_support_demonstrated_absence(self):
        resume = "I do not enjoy Kubernetes."
        payload = evaluation_payload(
            skill_gaps=[
                {
                    "skill": "Kubernetes",
                    "status": "demonstrated_absence",
                    "reason": "Claims a gap.",
                    "resume_quote": "I do not enjoy Kubernetes.",
                }
            ]
        )

        evaluation = evaluation_service.validate_evaluation(payload, resume)

        gap = evaluation["skill_gaps"][0]
        self.assertEqual(gap["status"], "not_evidenced")
        self.assertFalse(gap["verified"])
        self.assertIn(
            "unverified_demonstrated_absence", evaluation["review_flags"]
        )

    def test_absence_quote_must_mention_the_specific_skill(self):
        resume = "I have no experience with Docker."
        payload = evaluation_payload(
            skill_gaps=[
                {
                    "skill": "Kubernetes",
                    "status": "demonstrated_absence",
                    "reason": "Claims a gap.",
                    "resume_quote": "I have no experience with Docker.",
                }
            ]
        )

        evaluation = evaluation_service.validate_evaluation(payload, resume)

        gap = evaluation["skill_gaps"][0]
        self.assertEqual(gap["status"], "not_evidenced")
        self.assertFalse(gap["verified"])
        self.assertIn(
            "unverified_demonstrated_absence", evaluation["review_flags"]
        )

    def test_skill_only_quote_does_not_support_demonstrated_absence(self):
        payload = evaluation_payload(
            skill_gaps=[
                {
                    "skill": "Kubernetes",
                    "status": "demonstrated_absence",
                    "reason": "Claims a gap.",
                    "resume_quote": "Kubernetes",
                }
            ]
        )

        evaluation = evaluation_service.validate_evaluation(payload, "Kubernetes")

        gap = evaluation["skill_gaps"][0]
        self.assertEqual(gap["status"], "not_evidenced")
        self.assertFalse(gap["verified"])
        self.assertIn(
            "unverified_demonstrated_absence", evaluation["review_flags"]
        )

    def test_clearly_supported_absence_statement_is_accepted(self):
        resume = "I have never used Kubernetes."
        payload = evaluation_payload(
            skill_gaps=[
                {
                    "skill": "Kubernetes",
                    "status": "demonstrated_absence",
                    "reason": "Explicitly states no Kubernetes use.",
                    "resume_quote": "I have never used Kubernetes.",
                }
            ]
        )

        evaluation = evaluation_service.validate_evaluation(payload, resume)

        gap = evaluation["skill_gaps"][0]
        self.assertEqual(gap["status"], "demonstrated_absence")
        self.assertTrue(gap["verified"])
        self.assertNotIn(
            "unverified_demonstrated_absence", evaluation["review_flags"]
        )

    def test_absence_quote_must_exist_in_resume(self):
        payload = evaluation_payload(
            skill_gaps=[
                {
                    "skill": "Kubernetes",
                    "status": "demonstrated_absence",
                    "reason": "Claims a gap.",
                    "resume_quote": "I have no Kubernetes experience.",
                }
            ]
        )

        evaluation = evaluation_service.validate_evaluation(
            payload, "Built Python REST APIs."
        )

        gap = evaluation["skill_gaps"][0]
        self.assertEqual(gap["status"], "not_evidenced")
        self.assertFalse(gap["verified"])
        self.assertIn(
            "unverified_demonstrated_absence", evaluation["review_flags"]
        )

    def test_invalid_fields_are_flagged_and_cannot_be_trusted(self):
        payload = evaluation_payload(
            score="high",
            recommendation="maybe",
            confidence="certain",
            explanation="",
            evidence=[{"claim": "Missing quote"}],
            strengths="not-a-list",
            skill_gaps=[{"skill": "Kubernetes", "status": "unknown", "reason": ""}],
            uncertainties="not-a-list",
            reasons_to_advance=[None],
            informational_notes="ignored-metadata",
        )

        evaluation = evaluation_service.validate_evaluation(payload, RESUME_TEXT)

        self.assertEqual(evaluation["score"], 0)
        self.assertEqual(evaluation["model_recommendation"], "needs_review")
        self.assertEqual(evaluation["confidence"], "low")
        self.assertEqual(evaluation["recommendation"], "needs_review")
        self.assertEqual(evaluation["informational_notes"], [])
        self.assertNotIn("invalid_informational_notes", evaluation["review_flags"])
        for flag in (
            "invalid_score",
            "invalid_recommendation",
            "invalid_confidence",
            "missing_explanation",
            "invalid_evidence",
            "invalid_strengths",
            "invalid_skill_gap",
            "invalid_uncertainties",
            "invalid_reasons_to_advance",
        ):
            with self.subTest(flag=flag):
                self.assertIn(flag, evaluation["review_flags"])

    def test_out_of_range_score_is_clamped_and_flagged(self):
        evaluation = evaluation_service.validate_evaluation(
            evaluation_payload(score=140), RESUME_TEXT
        )

        self.assertEqual(evaluation["score"], 100)
        self.assertIn("invalid_score", evaluation["review_flags"])

    def test_candidate_metadata_is_explicitly_unverified(self):
        evaluation = evaluation_service.validate_evaluation(
            evaluation_payload(), RESUME_TEXT
        )

        self.assertEqual(
            evaluation["unverified_candidate_metadata"],
            {
                "name": "Model Candidate",
                "email": "model@example.com",
                "verified": False,
            },
        )


class DecisionTests(EvaluationTestCase):
    def decide(self, payload, role=None, threshold_info=None):
        role = role if role is not None else ROLE
        evaluation = evaluation_service.validate_evaluation(payload, RESUME_TEXT)
        return evaluation, evaluation_service.decide_evaluation(
            evaluation, role, threshold_info
        )

    def test_safe_advance_waits_for_human_acceptance(self):
        evaluation, decision = self.decide(evaluation_payload())

        self.assertEqual(decision["recommendation"], "advance")
        self.assertEqual(decision["status"], "approved_pending")
        self.assertFalse(decision["review_required"])
        self.assertEqual(evaluation["recommendation"], "advance")
        self.assertEqual(evaluation["model_recommendation"], "advance")

    def test_safe_advance_uses_explicit_zero_role_threshold(self):
        role = dict(ROLE)
        role["min_score_to_advance"] = 0
        payload = evaluation_payload(score=0)

        _, decision = self.decide(payload, role=role)

        self.assertEqual(decision["threshold"], 0)
        self.assertEqual(decision["threshold_source"], "role")
        self.assertEqual(decision["recommendation"], "advance")
        self.assertEqual(decision["status"], "approved_pending")

    def test_score_below_threshold_for_advance_requires_review(self):
        with patch.object(evaluation_service.Config, "MIN_SCORE_TO_ADVANCE", 70):
            _, decision = self.decide(evaluation_payload(score=69))

        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertIn("score_below_threshold_for_advance", decision["review_flags"])

    def test_advance_without_verified_evidence_requires_review(self):
        payload = evaluation_payload(
            evidence=[
                {
                    "claim": "Unsupported claim",
                    "resume_quote": "This sentence is not in the resume.",
                }
            ]
        )

        _, decision = self.decide(payload)

        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertIn("unverified_evidence", decision["review_flags"])
        self.assertIn("missing_evidence", decision["review_flags"])

    def test_advance_without_reasons_requires_review(self):
        _, decision = self.decide(evaluation_payload(reasons_to_advance=[]))

        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertIn("missing_reasons_to_advance", decision["review_flags"])

    def test_low_confidence_requires_review(self):
        _, decision = self.decide(evaluation_payload(confidence="low"))

        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertIn("low_confidence", decision["review_flags"])

    def test_material_uncertainty_requires_review(self):
        _, decision = self.decide(
            evaluation_payload(uncertainties=["Employment dates are unclear."])
        )

        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertIn("material_uncertainty", decision["review_flags"])

    def test_informational_notes_do_not_force_review(self):
        _, decision = self.decide(
            evaluation_payload(
                informational_notes=["No location information.", "No cover letter."]
            )
        )

        self.assertEqual(decision["recommendation"], "advance")
        self.assertFalse(decision["review_required"])

    def test_needs_review_recommendation_is_preserved(self):
        evaluation, decision = self.decide(
            evaluation_payload(recommendation="needs_review")
        )

        self.assertEqual(evaluation["model_recommendation"], "needs_review")
        self.assertEqual(evaluation["recommendation"], "needs_review")
        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertIn(
            "model_recommendation_needs_review", decision["review_flags"]
        )

    def test_safe_rejection_requires_verified_demonstrated_absence(self):
        evaluation, decision = self.decide(rejection_payload())

        self.assertEqual(evaluation["skill_gaps"][0]["status"], "demonstrated_absence")
        self.assertEqual(decision["recommendation"], "do_not_advance")
        self.assertFalse(decision["review_required"])

    def test_not_evidenced_gaps_alone_never_reject(self):
        payload = rejection_payload(
            skill_gaps=[
                {
                    "skill": "Kubernetes",
                    "status": "not_evidenced",
                    "reason": "Not mentioned.",
                    "resume_quote": None,
                }
            ]
        )

        _, decision = self.decide(payload)

        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertIn(
            "no_demonstrated_absence_for_rejection", decision["review_flags"]
        )

    def test_rejection_at_or_above_threshold_requires_review(self):
        payload = rejection_payload(score=90)

        _, decision = self.decide(payload)

        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertIn(
            "score_at_or_above_threshold_for_rejection",
            decision["review_flags"],
        )

    def test_rejection_without_reasons_requires_review(self):
        payload = rejection_payload(reasons_not_to_advance=[])

        _, decision = self.decide(payload)

        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertIn("missing_reasons_not_to_advance", decision["review_flags"])

    def test_rejection_respects_inverted_auto_send_semantics(self):
        with patch.object(evaluation_service.Config, "AUTO_SEND_REJECTIONS", True):
            _, sent_decision = self.decide(rejection_payload())
        with patch.object(evaluation_service.Config, "AUTO_SEND_REJECTIONS", False):
            _, queued_decision = self.decide(rejection_payload())

        self.assertEqual(sent_decision["status"], "rejected")
        self.assertEqual(queued_decision["status"], "rejected_pending")

    def test_invalid_role_slug_requires_review(self):
        role = dict(ROLE)
        role["slug"] = "not-in-registry"

        _, decision = self.decide(evaluation_payload(), role=role)

        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertIn("invalid_role", decision["review_flags"])


class EvaluateResumeTests(EvaluationTestCase):
    def test_valid_request_uses_effective_threshold(self):
        role = dict(ROLE)
        role["min_score_to_advance"] = 75
        calls = []

        def request_fn(resume_text, selected_role, threshold):
            calls.append((resume_text, selected_role, threshold))
            return request_result(evaluation_payload(score=80))

        result = evaluation_service.evaluate_resume(
            RESUME_TEXT, role, request_fn=request_fn
        )

        self.assertEqual(calls, [(RESUME_TEXT, role, 75)])
        self.assertEqual(result["decision"]["threshold"], 75)
        self.assertEqual(result["decision"]["status"], "approved_pending")
        self.assertTrue(result["model_called"])

    def test_unassigned_role_does_not_call_gemini(self):
        calls = []

        result = evaluation_service.evaluate_resume(
            RESUME_TEXT, None, request_fn=lambda *args: calls.append(args)
        )

        self.assertEqual(calls, [])
        self.assertFalse(result["model_called"])
        self.assertEqual(result["decision"]["recommendation"], "needs_review")
        self.assertIn("role_unassigned", result["decision"]["review_flags"])

    def test_invalid_role_does_not_call_gemini(self):
        calls = []
        role = dict(ROLE)
        role["slug"] = "not-in-registry"

        result = evaluation_service.evaluate_resume(
            RESUME_TEXT, role, request_fn=lambda *args: calls.append(args)
        )

        self.assertEqual(calls, [])
        self.assertFalse(result["model_called"])
        self.assertEqual(result["decision"]["recommendation"], "needs_review")
        self.assertIn("invalid_role", result["decision"]["review_flags"])

    def test_resume_parse_failure_does_not_call_gemini(self):
        calls = []

        result = evaluation_service.evaluate_resume(
            "",
            ROLE,
            resume_parse_ok=False,
            request_fn=lambda *args: calls.append(args),
        )

        self.assertEqual(calls, [])
        self.assertFalse(result["model_called"])
        self.assertFalse(result["evaluation"]["parsing"]["resume_parse_ok"])
        self.assertEqual(result["decision"]["recommendation"], "needs_review")
        self.assertIn("resume_parse_failed", result["decision"]["review_flags"])

    def test_api_error_envelope_becomes_needs_review(self):
        def request_fn(*args):
            return {
                "data": None,
                "response_parse_ok": False,
                "error": "quota exceeded",
                "error_code": "api_error",
            }

        result = evaluation_service.evaluate_resume(
            RESUME_TEXT, ROLE, request_fn=request_fn
        )

        self.assertIn("api_error", result["decision"]["review_flags"])
        self.assertTrue(result["model_called"])
        self.assertFalse(result["evaluation"]["parsing"]["response_parse_ok"])
        self.assertEqual(result["decision"]["recommendation"], "needs_review")

    def test_request_exception_becomes_needs_review(self):
        def request_fn(*args):
            raise RuntimeError("network down")

        result = evaluation_service.evaluate_resume(
            RESUME_TEXT, ROLE, request_fn=request_fn
        )

        self.assertIn("api_error", result["decision"]["review_flags"])
        self.assertTrue(result["model_called"])
        self.assertIn("network down", result["evaluation"]["explanation"])
        self.assertEqual(result["decision"]["recommendation"], "needs_review")

    def test_malformed_envelope_becomes_needs_review(self):
        result = evaluation_service.evaluate_resume(
            RESUME_TEXT, ROLE, request_fn=lambda *args: "not-an-envelope"
        )

        self.assertIn(
            "invalid_model_response", result["decision"]["review_flags"]
        )
        self.assertTrue(result["model_called"])
        self.assertEqual(result["decision"]["recommendation"], "needs_review")


class PersistenceTests(EvaluationTestCase):
    def test_apply_sets_fields_without_overwriting_trusted_identity(self):
        payload = evaluation_payload(
            candidate_name="Model Candidate",
            candidate_email="model@example.com",
        )
        evaluation = evaluation_service.validate_evaluation(payload, RESUME_TEXT)
        decision = evaluation_service.decide_evaluation(evaluation, ROLE)
        now = datetime(2026, 5, 6, 7, 8, 9)

        with self.app.app_context():
            applicant = Applicant(
                name="Trusted Candidate",
                email="trusted@example.com",
                status="pending",
            )
            db.session.add(applicant)

            result = {
                "evaluation": evaluation,
                "decision": decision,
                "model_called": True,
            }
            returned = evaluation_service.apply_evaluation(
                applicant,
                result,
                role=ROLE,
                assignment_source="upload",
                now=now,
            )

            self.assertIs(returned, applicant)
            self.assertEqual(applicant.name, "Trusted Candidate")
            self.assertEqual(applicant.email, "trusted@example.com")
            self.assertEqual(applicant.score, 80)
            self.assertEqual(applicant.ai_reasoning, evaluation["explanation"])
            self.assertEqual(applicant.recommendation, "advance")
            self.assertEqual(applicant.evaluation_confidence, "high")
            self.assertEqual(applicant.evaluation_model, Config.GEMINI_MODEL)
            self.assertEqual(applicant.evaluated_at, now)
            self.assertTrue(applicant.resume_parse_ok)
            self.assertEqual(applicant.score_threshold, Config.MIN_SCORE_TO_ADVANCE)
            self.assertEqual(applicant.status, "approved_pending")
            self.assertEqual(applicant.role_slug, ROLE["slug"])
            self.assertEqual(applicant.role_title, ROLE["title"])
            self.assertEqual(
                applicant.role_criteria_version, roles.role_version(ROLE)
            )
            self.assertEqual(applicant.role_assigned_at, now)
            self.assertEqual(applicant.role_assignment_source, "upload")
            self.assertEqual(
                applicant.evaluation_data["unverified_candidate_metadata"]["name"],
                "Model Candidate",
            )

            db.session.rollback()
            self.assertEqual(
                Applicant.query.filter_by(email="trusted@example.com").count(), 0
            )

    def test_apply_clears_model_name_when_model_not_called(self):
        evaluation = evaluation_service.validate_evaluation(
            evaluation_payload(confidence="low"), RESUME_TEXT
        )
        decision = evaluation_service.decide_evaluation(evaluation, ROLE)
        applicant = Applicant(
            email="candidate@example.com",
            evaluation_model="stale-model",
        )

        evaluation_service.apply_evaluation(
            applicant,
            {
                "evaluation": evaluation,
                "decision": decision,
                "model_called": False,
            },
            role=ROLE,
        )

        self.assertIsNone(applicant.evaluation_model)

    def test_apply_persists_final_decision_metadata_without_mutating_input(self):
        evaluation = evaluation_service.validate_evaluation(
            evaluation_payload(confidence="low"), RESUME_TEXT
        )
        decision = evaluation_service.decide_evaluation(evaluation, ROLE)
        now = datetime(2026, 5, 6, 7, 8, 9)

        self.assertEqual(decision["recommendation"], "needs_review")
        self.assertEqual(
            decision["evaluation"]["recommendation"], "needs_review"
        )
        self.assertEqual(
            decision["evaluation"]["model_recommendation"], "advance"
        )

        applicant = Applicant(email="candidate@example.com")
        evaluation_service.apply_evaluation(
            applicant,
            {
                "evaluation": evaluation,
                "decision": decision,
                "model_called": True,
            },
            role=ROLE,
            now=now,
        )

        stored = applicant.evaluation_data
        self.assertEqual(applicant.recommendation, "needs_review")
        self.assertEqual(stored["recommendation"], "needs_review")
        self.assertEqual(stored["model_recommendation"], "advance")
        self.assertEqual(stored["threshold"], Config.MIN_SCORE_TO_ADVANCE)
        self.assertEqual(stored["threshold_source"], "config")
        self.assertIn("low_confidence", stored["review_flags"])

        self.assertEqual(evaluation["recommendation"], "advance")
        self.assertNotIn("threshold", evaluation)

    def test_re_evaluation_clears_stale_decided_at_unless_rejected(self):
        now = datetime(2026, 6, 7, 8, 9, 10)
        old_decided_at = datetime(2020, 1, 1, 0, 0, 0)
        cases = (
            ("needs_review", evaluation_payload(confidence="low"), None),
            ("approved_pending", evaluation_payload(), None),
            ("rejected_pending", rejection_payload(), False),
            ("rejected", rejection_payload(), True),
        )

        for expected_status, payload, auto_send in cases:
            with self.subTest(status=expected_status):
                evaluation = evaluation_service.validate_evaluation(
                    payload, RESUME_TEXT
                )
                if auto_send is None:
                    decision = evaluation_service.decide_evaluation(
                        evaluation, ROLE
                    )
                else:
                    with patch.object(
                        evaluation_service.Config,
                        "AUTO_SEND_REJECTIONS",
                        auto_send,
                    ):
                        decision = evaluation_service.decide_evaluation(
                            evaluation, ROLE
                        )

                applicant = Applicant(
                    email="candidate@example.com",
                    status="rejected",
                    decided_at=old_decided_at,
                )
                evaluation_service.apply_evaluation(
                    applicant,
                    {
                        "evaluation": evaluation,
                        "decision": decision,
                        "model_called": True,
                    },
                    role=ROLE,
                    now=now,
                )

                self.assertEqual(applicant.status, expected_status)
                if expected_status == "rejected":
                    self.assertEqual(applicant.decided_at, now)
                else:
                    self.assertIsNone(applicant.decided_at)

    def test_apply_sets_decided_at_only_for_sent_rejection(self):
        evaluation = evaluation_service.validate_evaluation(
            rejection_payload(), RESUME_TEXT
        )
        now = datetime(2026, 6, 7, 8, 9, 10)

        for auto_send, expected_status in ((True, "rejected"), (False, "rejected_pending")):
            with self.subTest(auto_send=auto_send):
                with patch.object(
                    evaluation_service.Config,
                    "AUTO_SEND_REJECTIONS",
                    auto_send,
                ):
                    decision = evaluation_service.decide_evaluation(
                        evaluation, ROLE
                    )
                applicant = Applicant(email="candidate@example.com")
                evaluation_service.apply_evaluation(
                    applicant,
                    {
                        "evaluation": evaluation,
                        "decision": decision,
                        "model_called": True,
                    },
                    role=ROLE,
                    now=now,
                )

                self.assertEqual(applicant.status, expected_status)
                self.assertEqual(
                    applicant.decided_at,
                    now if auto_send else None,
                )


if __name__ == "__main__":
    unittest.main()
