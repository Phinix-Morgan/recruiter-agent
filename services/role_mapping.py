"""Validated Gmail recipient/label to role mapping.

The mapping is deployment configuration, not applicant data. It is parsed once
at app startup so invalid configuration fails fast instead of silently
disabling automatic role assignment.
"""

import json
from email.utils import parseaddr

from services import roles


class RoleMappingError(ValueError):
    """Raised when GMAIL_ROLE_MAP_JSON is malformed or internally invalid."""


def _empty_mapping():
    return {"recipients": {}, "labels": {}, "label_names": []}


def _normalise_email(value):
    if not isinstance(value, str):
        raise RoleMappingError("recipient mapping keys must be strings")
    value = value.strip()
    if not value or any(character.isspace() for character in value):
        raise RoleMappingError(f"invalid recipient address: {value!r}")

    name, address = parseaddr(value)
    if name or address != value or address.count("@") != 1:
        raise RoleMappingError(f"invalid recipient address: {value!r}")

    local_part, domain = address.rsplit("@", 1)
    if not local_part or not domain:
        raise RoleMappingError(f"invalid recipient address: {value!r}")
    return address.lower()


def _normalise_label(value):
    if not isinstance(value, str):
        raise RoleMappingError("label mapping keys must be strings")
    value = value.strip()
    if not value:
        raise RoleMappingError("label mapping keys must not be empty")
    if '"' in value or "\\" in value or any(
        ord(character) < 32 or ord(character) == 127 for character in value
    ):
        raise RoleMappingError(
            f"invalid Gmail label name {value!r}: quotes, backslashes, and "
            "control characters are not supported"
        )
    return value


def _validate_role_slug(value, context):
    if not isinstance(value, str):
        raise RoleMappingError(f"{context} must be a role slug string")
    slug = value.strip()
    if roles.get_role(slug) is None:
        raise RoleMappingError(f"unknown role slug in {context}: {value!r}")
    return slug


def load_mapping(raw_text):
    """Parse and validate GMAIL_ROLE_MAP_JSON content.

    Returns a structure with ``recipients`` keyed by lowercase email address,
    ``labels`` keyed by casefolded label name, and ``label_names`` preserving
    configured label spelling for query construction.
    """
    mapping = _empty_mapping()
    if raw_text is None or (isinstance(raw_text, str) and not raw_text.strip()):
        return mapping
    if not isinstance(raw_text, str):
        raise RoleMappingError("GMAIL_ROLE_MAP_JSON must be a JSON string")

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise RoleMappingError(
            f"invalid GMAIL_ROLE_MAP_JSON at line {exc.lineno} "
            f"column {exc.colno}: {exc.msg}"
        ) from exc

    if not isinstance(data, dict):
        raise RoleMappingError("GMAIL_ROLE_MAP_JSON must contain a JSON object")

    unknown = set(data) - {"recipients", "labels"}
    if unknown:
        raise RoleMappingError(
            "unknown GMAIL_ROLE_MAP_JSON key(s): "
            + ", ".join(sorted(str(key) for key in unknown))
        )

    recipients = data.get("recipients", {})
    if not isinstance(recipients, dict):
        raise RoleMappingError("GMAIL_ROLE_MAP_JSON recipients must be an object")
    for raw_email, raw_slug in recipients.items():
        email = _normalise_email(raw_email)
        if email in mapping["recipients"]:
            raise RoleMappingError(
                f"duplicate recipient mapping after normalization: {email!r}"
            )
        mapping["recipients"][email] = _validate_role_slug(
            raw_slug, f"GMAIL_ROLE_MAP_JSON recipients[{raw_email!r}]"
        )

    labels = data.get("labels", {})
    if not isinstance(labels, dict):
        raise RoleMappingError("GMAIL_ROLE_MAP_JSON labels must be an object")
    for raw_label, raw_slug in labels.items():
        label = _normalise_label(raw_label)
        key = label.casefold()
        if key in mapping["labels"]:
            raise RoleMappingError(
                f"duplicate label mapping after normalization: {label!r}"
            )
        mapping["labels"][key] = {
            "name": label,
            "slug": _validate_role_slug(
                raw_slug, f"GMAIL_ROLE_MAP_JSON labels[{raw_label!r}]"
            ),
        }
        mapping["label_names"].append(label)

    return mapping


def mapped_labels(mapping):
    """Return configured label names for the Gmail search query."""
    return list(mapping.get("label_names", []))


def _match_role(slugs, source_description, assignment_source):
    if len(slugs) == 1:
        slug = next(iter(slugs))
        return roles.get_role(slug), assignment_source, None

    return (
        None,
        None,
        "Ambiguous Gmail role mapping: the "
        f"{source_description} matched multiple roles "
        f"({', '.join(sorted(slugs))}); no role was assigned. "
        "Manual review required.",
    )


def resolve_role(mapping, recipients=None, labels=None):
    """Resolve a role using recipient-first precedence.

    Returns ``(role, assignment_source, review_reason)``. Any recipient match
    prevents label fallback, including ambiguous recipient matches.
    """
    recipient_slugs = set()
    for email in recipients or []:
        if not isinstance(email, str):
            continue
        slug = mapping.get("recipients", {}).get(email.strip().lower())
        if slug:
            recipient_slugs.add(slug)

    if recipient_slugs:
        return _match_role(
            recipient_slugs, "recipient addresses", "gmail_recipient"
        )

    label_slugs = set()
    for label in labels or []:
        if not isinstance(label, str):
            continue
        entry = mapping.get("labels", {}).get(label.strip().casefold())
        if entry:
            label_slugs.add(entry["slug"])

    if label_slugs:
        return _match_role(label_slugs, "Gmail labels", "gmail_label")

    return (
        None,
        None,
        "No Gmail role mapping matched the recipient addresses or Gmail "
        "labels; no role was assigned. Manual review required.",
    )
