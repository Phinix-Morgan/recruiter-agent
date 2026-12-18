"""Extensible role registry used by multi-role screening.

Built-in roles are defined below. An optional JSON overlay can be supplied via
``ROLES_FILE``; entries replace built-ins with the same slug or append new ones.
Overlay entries replace the whole role definition (there is no field-level merge).
"""

import copy
import hashlib
import json
import os
import re

from config import Config


class RoleConfigurationError(ValueError):
    """Raised when the built-in or overlay role configuration is invalid."""


_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

_REQUIRED_KEYS = {
    "slug",
    "title",
    "category",
    "summary",
    "required_skills",
    "preferred_skills",
    "experience_expectations",
    "evaluation_focus",
}
_ALLOWED_KEYS = _REQUIRED_KEYS | {"min_score_to_advance"}
_LIST_FIELDS = ("required_skills", "preferred_skills", "evaluation_focus")
_TEXT_FIELDS = ("title", "category", "summary", "experience_expectations")


def _validate_role(role, source):
    if not isinstance(role, dict):
        raise RoleConfigurationError(f"{source}: role entry must be a JSON object")

    keys = set(role)
    missing = _REQUIRED_KEYS - keys
    if missing:
        raise RoleConfigurationError(
            f"{source}: missing required field(s): {', '.join(sorted(missing))}"
        )
    extra = keys - _ALLOWED_KEYS
    if extra:
        raise RoleConfigurationError(
            f"{source}: unknown field(s): {', '.join(sorted(extra))}"
        )

    slug = role["slug"]
    if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug):
        raise RoleConfigurationError(
            f"{source}: invalid slug {slug!r}; use lowercase words separated by hyphens"
        )

    cleaned = {"slug": slug}

    for field in _TEXT_FIELDS:
        value = role[field]
        if not isinstance(value, str) or not value.strip():
            raise RoleConfigurationError(f"{source}: {field} must be a non-empty string")
        cleaned[field] = value.strip()

    for field in _LIST_FIELDS:
        value = role[field]
        if not isinstance(value, list) or not value:
            raise RoleConfigurationError(
                f"{source}: {field} must be a non-empty list of strings"
            )
        items = []
        seen = set()
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise RoleConfigurationError(
                    f"{source}: {field} must contain non-empty strings"
                )
            normalised = item.strip()
            key = normalised.casefold()
            if key in seen:
                raise RoleConfigurationError(
                    f"{source}: duplicate entry {normalised!r} in {field}"
                )
            seen.add(key)
            items.append(normalised)
        cleaned[field] = items

    if "min_score_to_advance" in role:
        threshold = role["min_score_to_advance"]
        if isinstance(threshold, bool) or not isinstance(threshold, int):
            raise RoleConfigurationError(
                f"{source}: min_score_to_advance must be an integer between 0 and 100"
            )
        if threshold < 0 or threshold > 100:
            raise RoleConfigurationError(
                f"{source}: min_score_to_advance must be between 0 and 100"
            )
        cleaned["min_score_to_advance"] = threshold

    return cleaned


def _read_overlay(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError as exc:
        raise RoleConfigurationError(f"ROLES_FILE not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RoleConfigurationError(f"Invalid JSON in ROLES_FILE {path}: {exc}") from exc
    except OSError as exc:
        raise RoleConfigurationError(f"Could not read ROLES_FILE {path}: {exc}") from exc

    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        extra = set(data) - {"roles"}
        if extra:
            raise RoleConfigurationError(
                f"ROLES_FILE {path}: unknown top-level key(s): {', '.join(sorted(extra))}"
            )
        entries = data.get("roles")
        if not isinstance(entries, list):
            raise RoleConfigurationError(
                f"ROLES_FILE {path}: 'roles' must be a list of role objects"
            )
    else:
        raise RoleConfigurationError(
            f"ROLES_FILE {path}: expected a list or an object with a 'roles' list"
        )

    validated = []
    seen = set()
    for index, entry in enumerate(entries):
        role = _validate_role(entry, f"ROLES_FILE {path} roles[{index}]")
        slug = role["slug"]
        if slug in seen:
            raise RoleConfigurationError(
                f"ROLES_FILE {path}: duplicate slug {slug!r}"
            )
        seen.add(slug)
        validated.append(role)
    return validated


def load_roles(roles_file=None):
    """Return validated roles, optionally merged with a JSON overlay.

    ``roles_file=None`` uses ``Config.ROLES_FILE``; pass ``""`` to force
    built-ins only. Overlay roles replace built-ins with the same slug.
    """
    merged = copy.deepcopy(_BUILTIN_ROLES)
    path = Config.ROLES_FILE if roles_file is None else roles_file
    path = (path or "").strip()

    if path:
        overlay = _read_overlay(path)
        index = {role["slug"]: position for position, role in enumerate(merged)}
        for role in overlay:
            slug = role["slug"]
            if slug in index:
                merged[index[slug]] = role
            else:
                index[slug] = len(merged)
                merged.append(role)

    final = []
    seen = set()
    for position, role in enumerate(merged):
        validated = _validate_role(role, f"merged roles[{position}]")
        slug = validated["slug"]
        if slug in seen:
            raise RoleConfigurationError(f"Duplicate role slug: {slug!r}")
        seen.add(slug)
        final.append(validated)
    return final


def all_roles():
    """Return a deep copy of all roles in registry order."""
    return copy.deepcopy(_ROLES)


def grouped_roles():
    """Return roles grouped by category, preserving first-seen category order."""
    groups = {}
    for role in _ROLES:
        groups.setdefault(role["category"], []).append(copy.deepcopy(role))
    return groups


def get_role(slug):
    """Return a deep copy of the role with ``slug``, or None."""
    if not isinstance(slug, str):
        return None
    for role in _ROLES:
        if role["slug"] == slug:
            return copy.deepcopy(role)
    return None


def is_valid_slug(slug):
    """True when ``slug`` exists in the effective registry."""
    return get_role(slug) is not None


def role_version(role):
    """Return a stable short hash of a role's criteria.

    Skills and focus lists are sorted before hashing so reordering them does
    not change the version.
    """
    if not isinstance(role, dict):
        raise TypeError("role must be a dict")
    canonical = {
        "slug": role.get("slug"),
        "title": role.get("title"),
        "category": role.get("category"),
        "summary": role.get("summary"),
        "required_skills": sorted(role.get("required_skills") or []),
        "preferred_skills": sorted(role.get("preferred_skills") or []),
        "experience_expectations": role.get("experience_expectations"),
        "evaluation_focus": sorted(role.get("evaluation_focus") or []),
        "min_score_to_advance": role.get("min_score_to_advance"),
    }
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


_BUILTIN_ROLES = [
    {
        "slug": "software-engineer",
        "title": "Software Engineer",
        "category": "Software Engineering",
        "summary": "Builds and maintains reliable software systems and product features.",
        "required_skills": ["Python", "Data structures", "Algorithms", "Git", "Automated testing", "SQL"],
        "preferred_skills": ["TypeScript", "Docker", "Cloud platforms", "CI/CD", "System design"],
        "experience_expectations": "Typically 2+ years building production software with strong fundamentals and code review experience.",
        "evaluation_focus": [
            "Production software delivery",
            "Code quality and automated testing",
            "Debugging and problem solving",
            "Collaboration in a version-controlled codebase",
        ],
    },
    {
        "slug": "systems-engineer",
        "title": "Systems Engineer",
        "category": "Software Engineering",
        "summary": "Designs and integrates reliable systems across software, infrastructure, and operational constraints.",
        "required_skills": ["Systems design", "Linux", "Scripting", "Networking", "Requirements analysis", "Automation"],
        "preferred_skills": ["Configuration management", "Containers", "Monitoring", "Infrastructure as code", "Security hardening"],
        "experience_expectations": "Typically 2+ years designing or integrating production systems across software and infrastructure.",
        "evaluation_focus": [
            "Systems design and integration",
            "Requirements and engineering trade-offs",
            "Reliability and operations",
            "Cross-team troubleshooting",
        ],
    },
    {
        "slug": "embedded-systems-engineer",
        "title": "Embedded Systems Engineer",
        "category": "Software Engineering",
        "summary": "Develops firmware and software for constrained, hardware-connected devices.",
        "required_skills": ["C or C++", "Microcontrollers", "RTOS", "Embedded Linux", "Hardware debugging", "Communication protocols"],
        "preferred_skills": ["Firmware development", "Device drivers", "IoT connectivity", "Power optimisation", "Automated hardware testing"],
        "experience_expectations": "Typically 2+ years developing embedded firmware or device software in production environments.",
        "evaluation_focus": [
            "Firmware and embedded software development",
            "Hardware-software integration",
            "Real-time and resource constraints",
            "Debugging and device testing",
        ],
    },
    {
        "slug": "frontend-developer",
        "title": "Frontend Engineer",
        "category": "Software Engineering",
        "summary": "Creates accessible, responsive web interfaces and frontend systems.",
        "required_skills": ["JavaScript", "HTML", "CSS", "React or similar UI framework", "Responsive design", "Accessibility", "Git"],
        "preferred_skills": ["TypeScript", "Design systems", "Web performance", "Frontend testing", "Figma"],
        "experience_expectations": "Typically 2+ years shipping responsive web interfaces in a production environment.",
        "evaluation_focus": [
            "Component architecture",
            "Accessible and responsive interfaces",
            "Browser performance",
            "Collaboration with product and design",
        ],
    },
    {
        "slug": "backend-developer",
        "title": "Backend Engineer",
        "category": "Software Engineering",
        "summary": "Designs and operates APIs, services, and data-backed systems.",
        "required_skills": ["Python or Java or Go", "REST APIs", "SQL", "Database design", "Authentication", "Automated testing"],
        "preferred_skills": ["Flask or Django", "Caching", "Message queues", "Docker", "Observability"],
        "experience_expectations": "Typically 2+ years building APIs or backend services with production debugging experience.",
        "evaluation_focus": [
            "API and service design",
            "Data modelling",
            "Reliability and security",
            "Performance and production debugging",
        ],
    },
    {
        "slug": "full-stack-developer",
        "title": "Full-Stack Engineer",
        "category": "Software Engineering",
        "summary": "Delivers features across frontend and backend layers.",
        "required_skills": ["JavaScript or TypeScript", "React or similar UI framework", "Server-side language", "REST APIs", "SQL", "Git"],
        "preferred_skills": ["Next.js", "Docker", "Cloud platforms", "CI/CD", "End-to-end testing"],
        "experience_expectations": "Typically 2+ years delivering end-to-end product features across the stack.",
        "evaluation_focus": [
            "End-to-end feature delivery",
            "Frontend and backend integration",
            "Data modelling",
            "Testing across layers",
        ],
    },
    {
        "slug": "mobile-app-developer",
        "title": "Mobile Application Developer",
        "category": "Software Engineering",
        "summary": "Builds and ships mobile applications for iOS or Android.",
        "required_skills": ["Swift or Kotlin or React Native or Flutter", "Mobile UI development", "REST APIs", "App store deployment", "Git"],
        "preferred_skills": ["Native iOS or Android", "Offline storage", "Performance profiling", "Mobile CI/CD"],
        "experience_expectations": "Typically 2+ years shipping mobile applications to production stores.",
        "evaluation_focus": [
            "Mobile user experience",
            "Platform APIs and performance",
            "Offline and network handling",
            "Release and app store process",
        ],
    },
    {
        "slug": "ai-engineer",
        "title": "AI Engineer",
        "category": "AI & Data",
        "summary": "Builds production applications powered by language and ML models.",
        "required_skills": ["Python", "Machine learning fundamentals", "LLM APIs", "Prompt engineering", "Vector databases", "API integration"],
        "preferred_skills": ["Retrieval-augmented generation", "Evaluation pipelines", "FastAPI", "Docker", "Model serving"],
        "experience_expectations": "Typically 2+ years building AI-powered applications or model-backed services.",
        "evaluation_focus": [
            "LLM integration and prompt design",
            "Retrieval and grounding",
            "Evaluation and quality measurement",
            "Production reliability and guardrails",
        ],
    },
    {
        "slug": "machine-learning-engineer",
        "title": "Machine Learning Engineer",
        "category": "AI & Data",
        "summary": "Trains, evaluates, and deploys machine learning models.",
        "required_skills": ["Python", "Machine learning algorithms", "PyTorch or TensorFlow", "Feature engineering", "Model evaluation", "SQL"],
        "preferred_skills": ["Distributed training", "MLOps", "Cloud ML platforms", "NLP or computer vision"],
        "experience_expectations": "Typically 2+ years developing and evaluating machine learning models.",
        "evaluation_focus": [
            "Model development",
            "Evaluation methodology",
            "Experiment tracking",
            "Deployment readiness",
        ],
    },
    {
        "slug": "data-scientist",
        "title": "Data Scientist",
        "category": "AI & Data",
        "summary": "Turns data into measurable product and business decisions.",
        "required_skills": ["Python or R", "Statistics", "SQL", "Data visualisation", "Experiment design", "Machine learning"],
        "preferred_skills": ["A/B testing", "Causal inference", "pandas", "Predictive modelling"],
        "experience_expectations": "Typically 2+ years applying statistics and modelling to business problems.",
        "evaluation_focus": [
            "Statistical rigour",
            "Experiment design and analysis",
            "Communicating insights",
            "Measurable business impact",
        ],
    },
    {
        "slug": "data-engineer",
        "title": "Data Engineer",
        "category": "AI & Data",
        "summary": "Builds reliable pipelines and data models for analytics and ML.",
        "required_skills": ["SQL", "Python", "ETL or ELT", "Data modelling", "Orchestration", "Cloud data warehouses"],
        "preferred_skills": ["Airflow", "Spark", "dbt", "Kafka", "Data quality frameworks"],
        "experience_expectations": "Typically 2+ years building and operating production data pipelines.",
        "evaluation_focus": [
            "Pipeline reliability",
            "Data modelling",
            "Scale and performance",
            "Data quality and observability",
        ],
    },
    {
        "slug": "data-analyst",
        "title": "Data Analyst",
        "category": "AI & Data",
        "summary": "Analyzes data and builds reporting to support decisions.",
        "required_skills": ["SQL", "Spreadsheets", "Data visualisation", "Statistics", "Stakeholder communication"],
        "preferred_skills": ["Python or R", "BI tools", "Dashboarding", "Experimentation"],
        "experience_expectations": "Typically 1-3 years in analytics, reporting, or business intelligence.",
        "evaluation_focus": [
            "SQL analysis",
            "Dashboards and reporting",
            "Insight communication",
            "Data quality checks",
        ],
    },
    {
        "slug": "nlp-engineer",
        "title": "NLP Engineer",
        "category": "AI & Data",
        "summary": "Builds systems that understand, retrieve, and generate text.",
        "required_skills": ["Python", "NLP fundamentals", "Transformers", "Text preprocessing", "Model evaluation", "ML frameworks"],
        "preferred_skills": ["LLMs", "Embeddings", "Named entity recognition", "Information retrieval", "Hugging Face"],
        "experience_expectations": "Typically 2+ years building NLP or text-processing systems.",
        "evaluation_focus": [
            "NLP modelling",
            "Text pipeline design",
            "Evaluation and error analysis",
            "LLM and retrieval applications",
        ],
    },
    {
        "slug": "computer-vision-engineer",
        "title": "Computer Vision Engineer",
        "category": "AI & Data",
        "summary": "Builds models and pipelines that interpret images and video.",
        "required_skills": ["Python", "Computer vision fundamentals", "PyTorch or TensorFlow", "Image processing", "Model evaluation", "OpenCV"],
        "preferred_skills": ["Object detection", "Segmentation", "Model deployment", "Edge inference", "3D vision"],
        "experience_expectations": "Typically 2+ years developing computer vision models or pipelines.",
        "evaluation_focus": [
            "Computer vision modelling",
            "Dataset and annotation quality",
            "Evaluation methodology",
            "Deployment and inference performance",
        ],
    },
    {
        "slug": "mlops-engineer",
        "title": "MLOps Engineer",
        "category": "AI & Data",
        "summary": "Operationalizes machine learning models and pipelines.",
        "required_skills": ["Python", "Docker", "CI/CD", "ML pipelines", "Model serving", "Cloud platforms"],
        "preferred_skills": ["Kubernetes", "MLflow", "Monitoring", "Feature stores", "Terraform"],
        "experience_expectations": "Typically 2+ years deploying and operating ML systems in production.",
        "evaluation_focus": [
            "Reproducible training and deployment",
            "Model monitoring",
            "Pipeline automation",
            "Production reliability",
        ],
    },
    {
        "slug": "devops-engineer",
        "title": "DevOps Engineer",
        "category": "Platform & Security",
        "summary": "Automates software delivery and infrastructure operations.",
        "required_skills": ["Linux", "Docker", "CI/CD", "Infrastructure as code", "Cloud platforms", "Scripting"],
        "preferred_skills": ["Kubernetes", "Terraform", "Observability", "Security automation", "GitOps"],
        "experience_expectations": "Typically 2+ years automating delivery pipelines or infrastructure.",
        "evaluation_focus": [
            "Delivery automation",
            "Infrastructure reliability",
            "Observability",
            "Security and access management",
        ],
    },
    {
        "slug": "cloud-engineer",
        "title": "Cloud Engineer",
        "category": "Platform & Security",
        "summary": "Designs and operates scalable cloud infrastructure.",
        "required_skills": ["AWS or Azure or GCP", "Networking", "IAM", "Infrastructure as code", "Linux"],
        "preferred_skills": ["Kubernetes", "Serverless", "Cost optimisation", "Cloud security", "Terraform"],
        "experience_expectations": "Typically 2+ years designing or operating cloud infrastructure.",
        "evaluation_focus": [
            "Cloud architecture",
            "Security and identity",
            "Scalability",
            "Cost and reliability trade-offs",
        ],
    },
    {
        "slug": "site-reliability-engineer",
        "title": "Site Reliability Engineer",
        "category": "Platform & Security",
        "summary": "Keeps production systems reliable, observable, and scalable.",
        "required_skills": ["Linux", "Scripting", "Monitoring", "Incident response", "Distributed systems", "CI/CD"],
        "preferred_skills": ["Kubernetes", "SLOs", "Terraform", "Go or Python", "Observability platforms"],
        "experience_expectations": "Typically 2+ years operating production systems and responding to incidents.",
        "evaluation_focus": [
            "Reliability engineering",
            "Incident response",
            "Observability",
            "Automation and capacity planning",
        ],
    },
    {
        "slug": "database-administrator",
        "title": "Database Administrator",
        "category": "Platform & Security",
        "summary": "Maintains secure, available, and performant databases.",
        "required_skills": ["SQL", "Database administration", "Backup and recovery", "Performance tuning", "Database security", "Linux"],
        "preferred_skills": ["PostgreSQL or MySQL", "Replication", "Cloud databases", "Automation", "NoSQL"],
        "experience_expectations": "Typically 2+ years administering production databases.",
        "evaluation_focus": [
            "Availability and recovery",
            "Backup strategy",
            "Query and schema performance",
            "Access control and security",
        ],
    },
    {
        "slug": "database-engineer",
        "title": "Database Engineer",
        "category": "Platform & Security",
        "summary": "Designs, builds, and maintains reliable database systems and data access paths.",
        "required_skills": ["SQL", "Database design", "Performance tuning", "Backup and recovery", "Database security", "Scripting"],
        "preferred_skills": ["PostgreSQL or MySQL", "Replication", "Cloud databases", "Automation", "Data migration"],
        "experience_expectations": "Typically 2+ years designing or operating production database systems.",
        "evaluation_focus": [
            "Schema and query design",
            "Availability and recovery",
            "Database performance",
            "Security and access control",
        ],
    },
    {
        "slug": "qa-automation-engineer",
        "title": "QA / Test Automation Engineer",
        "category": "Platform & Security",
        "summary": "Builds automated test coverage for reliable software delivery.",
        "required_skills": ["Test automation", "Python or JavaScript", "Selenium or Playwright", "API testing", "CI/CD", "Git"],
        "preferred_skills": ["Performance testing", "Mobile testing", "Test frameworks", "Docker"],
        "experience_expectations": "Typically 2+ years building and maintaining automated test suites.",
        "evaluation_focus": [
            "Test coverage strategy",
            "Reliable automation",
            "Defect detection",
            "CI integration",
        ],
    },
    {
        "slug": "cybersecurity-engineer",
        "title": "Cybersecurity Engineer",
        "category": "Platform & Security",
        "summary": "Protects systems, identities, and data from security threats.",
        "required_skills": ["Security fundamentals", "Networking", "Vulnerability assessment", "Linux", "Scripting", "Incident response"],
        "preferred_skills": ["SIEM", "Cloud security", "Penetration testing", "Compliance", "IAM"],
        "experience_expectations": "Typically 2+ years in security engineering or security operations.",
        "evaluation_focus": [
            "Threat detection",
            "Vulnerability management",
            "Secure system design",
            "Incident response",
        ],
    },
    {
        "slug": "technical-support-engineer",
        "title": "Technical Support Engineer",
        "category": "Platform & Security",
        "summary": "Diagnoses and resolves customer technical issues across products and integrations.",
        "required_skills": ["Troubleshooting", "Customer communication", "Linux", "Networking", "Log analysis", "Ticketing systems"],
        "preferred_skills": ["Scripting", "SQL", "Cloud platforms", "API debugging", "Knowledge base writing"],
        "experience_expectations": "Typically 2+ years supporting technical products or debugging customer-facing systems.",
        "evaluation_focus": [
            "Structured troubleshooting",
            "Customer communication",
            "Log and system analysis",
            "Ownership through resolution",
        ],
    },
    {
        "slug": "product-manager",
        "title": "Product Manager",
        "category": "Product & Design",
        "summary": "Defines and delivers product outcomes for users and the business.",
        "required_skills": ["Product discovery", "Roadmapping", "Stakeholder communication", "Analytics", "Prioritisation", "User research"],
        "preferred_skills": ["SQL", "A/B testing", "Agile delivery", "Technical background", "Go-to-market planning"],
        "experience_expectations": "Typically 2+ years managing a product lifecycle with cross-functional teams.",
        "evaluation_focus": [
            "Problem framing",
            "Prioritisation",
            "Cross-functional execution",
            "Measurable outcomes",
        ],
    },
    {
        "slug": "business-analyst",
        "title": "Business Analyst",
        "category": "Product & Design",
        "summary": "Connects business needs to technical delivery through analysis and clear requirements.",
        "required_skills": ["Requirements gathering", "Process analysis", "Stakeholder communication", "Data analysis", "Documentation", "Business process modelling"],
        "preferred_skills": ["SQL", "Agile delivery", "User stories", "Wireframing", "Domain expertise"],
        "experience_expectations": "Typically 2+ years analysing business processes or delivering requirements for technical teams.",
        "evaluation_focus": [
            "Problem definition",
            "Requirements quality",
            "Stakeholder alignment",
            "Measurable business impact",
        ],
    },
    {
        "slug": "ui-ux-designer",
        "title": "UI/UX Designer",
        "category": "Product & Design",
        "summary": "Designs usable, accessible, and visually coherent product experiences.",
        "required_skills": ["UI design", "UX research", "Prototyping", "Design systems", "Figma", "Accessibility"],
        "preferred_skills": ["Usability testing", "Interaction design", "HTML and CSS", "Motion design", "Content design"],
        "experience_expectations": "Typically a portfolio of shipped digital products with end-to-end design work.",
        "evaluation_focus": [
            "User research",
            "Interaction and visual design",
            "Design system consistency",
            "Accessibility",
        ],
    },
]


_ROLES = load_roles()
