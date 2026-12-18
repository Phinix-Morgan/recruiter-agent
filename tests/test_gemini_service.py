import json
import unittest
from unittest.mock import patch

from config import Config
from services import gemini_service, roles


RESUME_TEXT = "Built Python services with SQL and Git. Automated tests."


class FakeResponse:
    def __init__(self, text):
        self.text = text


class FakeModels:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return FakeResponse(self.response)


class FakeClient:
    def __init__(self, response=None, error=None):
        self.models = FakeModels(response=response, error=error)


def valid_payload():
    return {
        "candidate_name": "Model Name",
        "candidate_email": "model@example.com",
        "score": 80,
        "recommendation": "advance",
        "confidence": "high",
        "explanation": "The resume shows relevant backend experience.",
        "evidence": [
            {"claim": "Python delivery", "resume_quote": "Built Python services"}
        ],
        "strengths": ["Python"],
        "skill_gaps": [
            {
                "skill": "Kubernetes",
                "status": "not_evidenced",
                "reason": "Not mentioned.",
                "resume_quote": None,
            }
        ],
        "uncertainties": [],
        "informational_notes": ["No location information."],
        "reasons_to_advance": ["Relevant backend delivery."],
        "reasons_not_to_advance": [],
    }


class RoleEvaluationRequestTests(unittest.TestCase):
    def setUp(self):
        self.role = roles.get_role("backend-developer")

    def test_prompt_contains_role_criteria_and_safety_rules(self):
        client = FakeClient(response=json.dumps(valid_payload()))
        with patch("services.gemini_service._get_client", return_value=client):
            result = gemini_service.request_role_evaluation(RESUME_TEXT, self.role, 70)

        self.assertTrue(result["response_parse_ok"])
        prompt = client.models.calls[0]["contents"]
        self.assertIn("Backend Engineer", prompt)
        self.assertIn("REST APIs", prompt)
        self.assertIn("Flask or Django", prompt)
        self.assertIn(self.role["experience_expectations"], prompt)
        self.assertIn("production debugging", prompt)
        self.assertIn("EFFECTIVE SCORE THRESHOLD: 70", prompt)
        self.assertIn("not_evidenced", prompt)
        self.assertIn("demonstrated_absence", prompt)
        self.assertIn("not a calibrated probability", prompt)
        self.assertIn("Do not treat a missing keyword as proof", prompt)
        self.assertIn(RESUME_TEXT, prompt)

    def test_request_uses_expected_model_configuration(self):
        client = FakeClient(response=json.dumps(valid_payload()))
        with patch("services.gemini_service._get_client", return_value=client):
            gemini_service.request_role_evaluation(RESUME_TEXT, self.role, 70)

        call = client.models.calls[0]
        self.assertEqual(call["model"], Config.GEMINI_MODEL)
        self.assertEqual(call["config"]["response_mime_type"], "application/json")
        self.assertIs(
            call["config"]["response_schema"],
            gemini_service.ROLE_EVALUATION_SCHEMA,
        )
        self.assertEqual(call["config"]["temperature"], 0.2)
        self.assertEqual(call["config"]["max_output_tokens"], 2048)

    def test_valid_json_is_returned_without_normalisation(self):
        payload = valid_payload()
        client = FakeClient(response=json.dumps(payload))
        with patch("services.gemini_service._get_client", return_value=client):
            result = gemini_service.request_role_evaluation(RESUME_TEXT, self.role, 70)

        self.assertEqual(result["data"], payload)
        self.assertIsNone(result["error"])
        self.assertIsNone(result["error_code"])

    def test_malformed_json_returns_safe_failure(self):
        client = FakeClient(response="this is not json")
        with patch("services.gemini_service._get_client", return_value=client):
            result = gemini_service.request_role_evaluation(RESUME_TEXT, self.role, 70)

        self.assertFalse(result["response_parse_ok"])
        self.assertIsNone(result["data"])
        self.assertEqual(result["error_code"], "invalid_json")
        self.assertIn("unreadable", result["error"])

    def test_non_object_json_returns_safe_failure(self):
        client = FakeClient(response='["not", "an", "object"]')
        with patch("services.gemini_service._get_client", return_value=client):
            result = gemini_service.request_role_evaluation(RESUME_TEXT, self.role, 70)

        self.assertFalse(result["response_parse_ok"])
        self.assertIsNone(result["data"])
        self.assertEqual(result["error_code"], "invalid_json")

    def test_api_exception_returns_safe_failure(self):
        client = FakeClient(error=RuntimeError("quota exceeded"))
        with patch("services.gemini_service._get_client", return_value=client):
            result = gemini_service.request_role_evaluation(RESUME_TEXT, self.role, 70)

        self.assertFalse(result["response_parse_ok"])
        self.assertIsNone(result["data"])
        self.assertEqual(result["error_code"], "api_error")
        self.assertIn("quota exceeded", result["error"])


class LegacyScreenResumeTests(unittest.TestCase):
    def test_screen_resume_behavior_is_preserved(self):
        payload = {
            "candidate_name": None,
            "candidate_email": None,
            "score": 72,
            "reasoning": "Relevant experience.",
        }
        client = FakeClient(response=json.dumps(payload))
        with patch("services.gemini_service._get_client", return_value=client):
            result = gemini_service.screen_resume(RESUME_TEXT)

        self.assertEqual(result["score"], 72)
        self.assertEqual(result["reasoning"], "Relevant experience.")
        self.assertEqual(result["candidate_name"], None)
        self.assertEqual(result["candidate_email"], None)

        call = client.models.calls[0]
        self.assertIn(Config.JOB_TITLE, call["contents"])
        self.assertEqual(call["config"]["max_output_tokens"], 1024)
        self.assertIs(call["config"]["response_schema"], gemini_service.RESPONSE_SCHEMA)


if __name__ == "__main__":
    unittest.main()
