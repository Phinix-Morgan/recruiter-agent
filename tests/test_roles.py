import copy
import json
import os
import tempfile
import unittest

from services import roles


EXPECTED_SLUGS = [
    "software-engineer",
    "systems-engineer",
    "embedded-systems-engineer",
    "frontend-developer",
    "backend-developer",
    "full-stack-developer",
    "mobile-app-developer",
    "ai-engineer",
    "machine-learning-engineer",
    "data-scientist",
    "data-engineer",
    "data-analyst",
    "nlp-engineer",
    "computer-vision-engineer",
    "mlops-engineer",
    "devops-engineer",
    "cloud-engineer",
    "site-reliability-engineer",
    "database-administrator",
    "database-engineer",
    "qa-automation-engineer",
    "cybersecurity-engineer",
    "technical-support-engineer",
    "product-manager",
    "business-analyst",
    "ui-ux-designer",
]

REQUIRED_ROLE_TITLES = {
    "software-engineer": "Software Engineer",
    "backend-developer": "Backend Engineer",
    "frontend-developer": "Frontend Engineer",
    "full-stack-developer": "Full-Stack Engineer",
    "mobile-app-developer": "Mobile Application Developer",
    "devops-engineer": "DevOps Engineer",
    "qa-automation-engineer": "QA / Test Automation Engineer",
    "machine-learning-engineer": "Machine Learning Engineer",
    "ai-engineer": "AI Engineer",
    "data-scientist": "Data Scientist",
    "data-engineer": "Data Engineer",
    "database-engineer": "Database Engineer",
    "mlops-engineer": "MLOps Engineer",
    "cloud-engineer": "Cloud Engineer",
    "cybersecurity-engineer": "Cybersecurity Engineer",
    "systems-engineer": "Systems Engineer",
    "embedded-systems-engineer": "Embedded Systems Engineer",
    "ui-ux-designer": "UI/UX Designer",
    "product-manager": "Product Manager",
    "business-analyst": "Business Analyst",
    "technical-support-engineer": "Technical Support Engineer",
}

REQUIRED_KEYS = {
    "slug",
    "title",
    "category",
    "summary",
    "required_skills",
    "preferred_skills",
    "experience_expectations",
    "evaluation_focus",
}


def make_role(slug="technical-writer", **overrides):
    role = {
        "slug": slug,
        "title": "Technical Writer",
        "category": "Documentation",
        "summary": "Writes clear technical documentation for engineering teams.",
        "required_skills": ["Technical writing", "Documentation"],
        "preferred_skills": ["Developer tooling"],
        "experience_expectations": "Typically 2+ years writing technical documentation.",
        "evaluation_focus": ["Documentation quality", "Developer audience"],
    }
    role.update(overrides)
    return role


class BuiltinRegistryTests(unittest.TestCase):
    def test_has_all_26_approved_roles(self):
        registered = roles.all_roles()
        self.assertEqual(len(registered), 26)
        self.assertEqual([role["slug"] for role in registered], EXPECTED_SLUGS)

    def test_required_role_titles_are_present(self):
        titles = {role["slug"]: role["title"] for role in roles.all_roles()}
        for slug, title in REQUIRED_ROLE_TITLES.items():
            with self.subTest(slug=slug):
                self.assertEqual(titles[slug], title)

    def test_slugs_are_unique(self):
        slugs = [role["slug"] for role in roles.all_roles()]
        self.assertEqual(len(slugs), len(set(slugs)))

    def test_roles_are_well_formed(self):
        for role in roles.all_roles():
            with self.subTest(slug=role["slug"]):
                self.assertTrue(REQUIRED_KEYS.issubset(role))
                for field in ("slug", "title", "category", "summary", "experience_expectations"):
                    self.assertIsInstance(role[field], str)
                    self.assertTrue(role[field].strip())
                for field in ("required_skills", "preferred_skills", "evaluation_focus"):
                    self.assertIsInstance(role[field], list)
                    self.assertTrue(role[field])
                    for item in role[field]:
                        self.assertIsInstance(item, str)
                        self.assertTrue(item.strip())
                if "min_score_to_advance" in role:
                    self.assertIsInstance(role["min_score_to_advance"], int)
                    self.assertFalse(isinstance(role["min_score_to_advance"], bool))
                    self.assertGreaterEqual(role["min_score_to_advance"], 0)
                    self.assertLessEqual(role["min_score_to_advance"], 100)

    def test_grouping_covers_every_role_once(self):
        grouped = roles.grouped_roles()
        self.assertEqual(
            set(grouped),
            {"Software Engineering", "AI & Data", "Platform & Security", "Product & Design"},
        )
        self.assertEqual(len(grouped["Software Engineering"]), 7)
        self.assertEqual(len(grouped["AI & Data"]), 8)
        self.assertEqual(len(grouped["Platform & Security"]), 8)
        self.assertEqual(len(grouped["Product & Design"]), 3)

        flattened = [role for group in grouped.values() for role in group]
        self.assertEqual(len(flattened), 26)
        self.assertEqual({role["slug"] for role in flattened}, set(EXPECTED_SLUGS))
        for category, group in grouped.items():
            for role in group:
                self.assertEqual(role["category"], category)

    def test_lookup_and_validation(self):
        role = roles.get_role("software-engineer")
        self.assertIsNotNone(role)
        self.assertEqual(role["title"], "Software Engineer")
        self.assertTrue(roles.is_valid_slug("software-engineer"))
        self.assertIsNone(roles.get_role("not-a-role"))
        self.assertFalse(roles.is_valid_slug("not-a-role"))
        self.assertIsNone(roles.get_role(None))
        self.assertFalse(roles.is_valid_slug(None))
        self.assertFalse(roles.is_valid_slug("Software Engineer"))

    def test_helpers_return_copies(self):
        first = roles.all_roles()
        first[0]["required_skills"].append("Injected skill")
        self.assertNotIn("Injected skill", roles.get_role("software-engineer")["required_skills"])

        role = roles.get_role("software-engineer")
        role["title"] = "Mutated"
        self.assertEqual(roles.get_role("software-engineer")["title"], "Software Engineer")

        grouped = roles.grouped_roles()
        grouped["Software Engineering"][0]["summary"] = "Mutated"
        self.assertNotEqual(roles.get_role("software-engineer")["summary"], "Mutated")

    def test_role_version_is_stable_and_order_insensitive(self):
        role = roles.get_role("software-engineer")
        first = roles.role_version(role)
        second = roles.role_version(roles.get_role("software-engineer"))
        self.assertEqual(first, second)

        reordered = copy.deepcopy(role)
        reordered["required_skills"] = list(reversed(reordered["required_skills"]))
        reordered["evaluation_focus"] = list(reversed(reordered["evaluation_focus"]))
        self.assertEqual(first, roles.role_version(reordered))

    def test_role_version_changes_with_criteria(self):
        role = roles.get_role("software-engineer")
        baseline = roles.role_version(role)

        changed_summary = copy.deepcopy(role)
        changed_summary["summary"] = "Different summary."
        self.assertNotEqual(baseline, roles.role_version(changed_summary))

        changed_threshold = copy.deepcopy(role)
        changed_threshold["min_score_to_advance"] = 80
        self.assertNotEqual(baseline, roles.role_version(changed_threshold))

        self.assertNotEqual(baseline, roles.role_version(roles.get_role("frontend-developer")))

    def test_role_version_requires_a_dict(self):
        with self.assertRaises(TypeError):
            roles.role_version("software-engineer")


class OverlayTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)

    def write_overlay(self, payload, name="roles.json"):
        path = os.path.join(self.tempdir.name, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        return path

    def test_override_and_append(self):
        override = make_role(
            slug="software-engineer",
            title="Software Engineer",
            category="Software Engineering",
            summary="Overridden summary.",
        )
        added = make_role()
        path = self.write_overlay([override, added])

        merged = roles.load_roles(path)
        self.assertEqual(len(merged), 27)
        slugs = [role["slug"] for role in merged]
        self.assertEqual(len(slugs), len(set(slugs)))
        self.assertEqual(slugs.count("software-engineer"), 1)
        self.assertIn("technical-writer", slugs)
        overridden = merged[slugs.index("software-engineer")]
        self.assertEqual(overridden["summary"], "Overridden summary.")
        self.assertEqual(overridden["slug"], "software-engineer")

    def test_dict_wrapper_is_supported(self):
        path = self.write_overlay({"roles": [make_role()]})
        merged = roles.load_roles(path)
        self.assertEqual(len(merged), 27)
        self.assertIn("technical-writer", [role["slug"] for role in merged])

    def test_empty_string_uses_builtins(self):
        merged = roles.load_roles("")
        self.assertEqual(len(merged), 26)

    def test_missing_file_fails_clearly(self):
        missing = os.path.join(self.tempdir.name, "missing.json")
        with self.assertRaises(roles.RoleConfigurationError) as ctx:
            roles.load_roles(missing)
        self.assertIn("not found", str(ctx.exception))

    def test_invalid_json_fails(self):
        path = os.path.join(self.tempdir.name, "broken.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with self.assertRaises(roles.RoleConfigurationError) as ctx:
            roles.load_roles(path)
        self.assertIn("Invalid JSON", str(ctx.exception))

    def test_invalid_top_level_fails(self):
        path = self.write_overlay("not-a-list")
        with self.assertRaises(roles.RoleConfigurationError):
            roles.load_roles(path)

    def test_dict_wrapper_requires_roles_list(self):
        path = self.write_overlay({"roles": "nope"})
        with self.assertRaises(roles.RoleConfigurationError):
            roles.load_roles(path)

    def test_unknown_top_level_key_fails(self):
        path = self.write_overlay({"roles": [], "extra": True})
        with self.assertRaises(roles.RoleConfigurationError):
            roles.load_roles(path)

    def test_entry_must_be_object(self):
        path = self.write_overlay(["not-an-object"])
        with self.assertRaises(roles.RoleConfigurationError):
            roles.load_roles(path)

    def test_duplicate_slugs_in_overlay_fail(self):
        path = self.write_overlay([make_role(), make_role()])
        with self.assertRaises(roles.RoleConfigurationError) as ctx:
            roles.load_roles(path)
        self.assertIn("duplicate slug", str(ctx.exception).lower())

    def test_missing_required_field_fails(self):
        role = make_role()
        del role["summary"]
        path = self.write_overlay([role])
        with self.assertRaises(roles.RoleConfigurationError) as ctx:
            roles.load_roles(path)
        self.assertIn("missing required field", str(ctx.exception))

    def test_unknown_field_fails(self):
        role = make_role(unexpected="value")
        path = self.write_overlay([role])
        with self.assertRaises(roles.RoleConfigurationError) as ctx:
            roles.load_roles(path)
        self.assertIn("unknown field", str(ctx.exception))

    def test_invalid_slug_fails(self):
        for bad_slug in ("Technical Writer", "Technical_Writer", "-writer", "writer-", ""):
            with self.subTest(slug=bad_slug):
                path = self.write_overlay([make_role(slug=bad_slug)])
                with self.assertRaises(roles.RoleConfigurationError) as ctx:
                    roles.load_roles(path)
                self.assertIn("invalid slug", str(ctx.exception))

    def test_empty_or_malformed_criteria_fails(self):
        cases = {
            "empty required skills": {"required_skills": []},
            "empty preferred skills": {"preferred_skills": []},
            "empty evaluation focus": {"evaluation_focus": []},
            "non-list skills": {"required_skills": "Technical writing"},
            "non-string skill": {"required_skills": ["Technical writing", 42]},
            "blank skill": {"required_skills": ["Technical writing", "  "]},
            "duplicate skill": {"required_skills": ["Technical writing", "technical writing"]},
            "blank summary": {"summary": "  "},
        }
        for label, overrides in cases.items():
            with self.subTest(case=label):
                path = self.write_overlay([make_role(**overrides)], name=f"{label}.json")
                with self.assertRaises(roles.RoleConfigurationError):
                    roles.load_roles(path)

    def test_invalid_thresholds_fail(self):
        for threshold in (True, False, "70", 101, -1, 65.5):
            with self.subTest(threshold=threshold):
                path = self.write_overlay(
                    [make_role(min_score_to_advance=threshold)],
                    name=f"threshold-{threshold}.json",
                )
                with self.assertRaises(roles.RoleConfigurationError):
                    roles.load_roles(path)

    def test_valid_thresholds_are_accepted(self):
        path = self.write_overlay([
            make_role(slug="technical-writer", min_score_to_advance=0),
            make_role(slug="documentation-lead", min_score_to_advance=100),
        ])
        merged = roles.load_roles(path)
        thresholds = {role["slug"]: role.get("min_score_to_advance") for role in merged}
        self.assertEqual(thresholds["technical-writer"], 0)
        self.assertEqual(thresholds["documentation-lead"], 100)
        self.assertIsNone(thresholds["software-engineer"])


if __name__ == "__main__":
    unittest.main()
