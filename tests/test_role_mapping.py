import json
import unittest

from services import role_mapping


def mapping_text(**overrides):
    data = {
        "recipients": {
            "Backend-Jobs@Example.com": "backend-developer",
            "design-jobs@example.com": "ui-ux-designer",
        },
        "labels": {
            "Applications/Backend": "backend-developer",
            "Applications/FRONTEND": "frontend-developer",
            "Applications/Product": "product-manager",
        },
    }
    data.update(overrides)
    return json.dumps(data)


class LoadMappingTests(unittest.TestCase):
    def test_empty_configuration_is_valid_and_routes_nothing(self):
        mapping = role_mapping.load_mapping("")

        self.assertEqual(mapping["recipients"], {})
        self.assertEqual(mapping["labels"], {})
        self.assertEqual(role_mapping.mapped_labels(mapping), [])

    def test_valid_mapping_normalizes_recipients_and_labels(self):
        mapping = role_mapping.load_mapping(mapping_text())

        self.assertEqual(
            mapping["recipients"]["backend-jobs@example.com"],
            "backend-developer",
        )
        self.assertIn("applications/backend", mapping["labels"])
        self.assertEqual(
            mapping["labels"]["applications/frontend"]["name"],
            "Applications/FRONTEND",
        )
        self.assertEqual(
            role_mapping.mapped_labels(mapping),
            [
                "Applications/Backend",
                "Applications/FRONTEND",
                "Applications/Product",
            ],
        )

    def test_invalid_json_fails_clearly(self):
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "invalid GMAIL_ROLE_MAP_JSON"
        ):
            role_mapping.load_mapping("{not-json")

    def test_non_object_json_fails_clearly(self):
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "must contain a JSON object"
        ):
            role_mapping.load_mapping("[]")

    def test_unknown_top_level_key_fails_clearly(self):
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "unknown GMAIL_ROLE_MAP_JSON key"
        ):
            role_mapping.load_mapping('{"recipient": {}}')

    def test_mapping_sections_must_be_objects(self):
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "recipients must be an object"
        ):
            role_mapping.load_mapping('{"recipients": []}')
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "labels must be an object"
        ):
            role_mapping.load_mapping('{"labels": []}')

    def test_invalid_recipient_address_fails_clearly(self):
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "invalid recipient address"
        ):
            role_mapping.load_mapping(
                '{"recipients": {"Jane <jane@example.com>": "backend-developer"}}'
            )

    def test_duplicate_recipient_after_normalization_fails_clearly(self):
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "duplicate recipient mapping"
        ):
            role_mapping.load_mapping(
                '{"recipients": {'
                '"Jobs@Example.com": "backend-developer", '
                '"jobs@example.com": "frontend-developer"}}'
            )

    def test_duplicate_label_after_normalization_fails_clearly(self):
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "duplicate label mapping"
        ):
            role_mapping.load_mapping(
                '{"labels": {'
                '"Applications/Backend": "backend-developer", '
                '"applications/backend": "frontend-developer"}}'
            )

    def test_unknown_role_slugs_fail_clearly(self):
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "unknown role slug"
        ):
            role_mapping.load_mapping(
                '{"recipients": {"jobs@example.com": "not-a-role"}}'
            )
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "unknown role slug"
        ):
            role_mapping.load_mapping(
                '{"labels": {"Applications/Backend": "not-a-role"}}'
            )

    def test_unsafe_label_names_fail_clearly(self):
        with self.assertRaisesRegex(
            role_mapping.RoleMappingError, "invalid Gmail label name"
        ):
            role_mapping.load_mapping(
                '{"labels": {"Applications\\\\Backend": "backend-developer"}}'
            )


class ResolveRoleTests(unittest.TestCase):
    def setUp(self):
        self.mapping = role_mapping.load_mapping(mapping_text())

    def test_recipient_match_takes_precedence_over_label_match(self):
        role, source, reason = role_mapping.resolve_role(
            self.mapping,
            recipients=["backend-jobs@example.com"],
            labels=["Applications/Product"],
        )

        self.assertEqual(role["slug"], "backend-developer")
        self.assertEqual(source, "gmail_recipient")
        self.assertIsNone(reason)

    def test_multiple_recipients_for_same_role_are_not_ambiguous(self):
        role, source, reason = role_mapping.resolve_role(
            self.mapping,
            recipients=[
                "backend-jobs@example.com",
                "BACKEND-JOBS@example.com",
            ],
        )

        self.assertEqual(role["slug"], "backend-developer")
        self.assertEqual(source, "gmail_recipient")
        self.assertIsNone(reason)

    def test_ambiguous_recipients_do_not_fall_back_to_labels(self):
        role, source, reason = role_mapping.resolve_role(
            self.mapping,
            recipients=[
                "backend-jobs@example.com",
                "design-jobs@example.com",
            ],
            labels=["Applications/Product"],
        )

        self.assertIsNone(role)
        self.assertIsNone(source)
        self.assertIn("Ambiguous", reason)
        self.assertIn("backend-developer", reason)
        self.assertIn("ui-ux-designer", reason)

    def test_label_fallback_is_case_insensitive_and_used_when_no_recipient_matches(self):
        role, source, reason = role_mapping.resolve_role(
            self.mapping,
            recipients=["unknown@example.com"],
            labels=["applications/frontend"],
        )

        self.assertEqual(role["slug"], "frontend-developer")
        self.assertEqual(source, "gmail_label")
        self.assertIsNone(reason)

    def test_multiple_labels_for_same_role_are_not_ambiguous(self):
        role, source, reason = role_mapping.resolve_role(
            self.mapping,
            labels=["Applications/Backend", "applications/backend"],
        )

        self.assertEqual(role["slug"], "backend-developer")
        self.assertEqual(source, "gmail_label")
        self.assertIsNone(reason)

    def test_ambiguous_labels_do_not_assign_a_role(self):
        role, source, reason = role_mapping.resolve_role(
            self.mapping,
            labels=["Applications/Backend", "Applications/Product"],
        )

        self.assertIsNone(role)
        self.assertIsNone(source)
        self.assertIn("Ambiguous", reason)
        self.assertIn("Gmail labels", reason)

    def test_no_match_returns_explicit_review_reason(self):
        role, source, reason = role_mapping.resolve_role(
            self.mapping,
            recipients=["unknown@example.com"],
            labels=["Inbox"],
        )

        self.assertIsNone(role)
        self.assertIsNone(source)
        self.assertIn("No Gmail role mapping matched", reason)

    def test_empty_mapping_returns_explicit_review_reason(self):
        role, source, reason = role_mapping.resolve_role(
            role_mapping.load_mapping(""),
            recipients=["backend-jobs@example.com"],
            labels=["Applications/Backend"],
        )

        self.assertIsNone(role)
        self.assertIsNone(source)
        self.assertIn("No Gmail role mapping matched", reason)


if __name__ == "__main__":
    unittest.main()
