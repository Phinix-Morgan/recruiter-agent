import base64
import unittest
from unittest.mock import patch

from config import Config
from services import gmail_service


def encoded(data):
    return base64.urlsafe_b64encode(data).decode()


class FakeRequest:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class FakeAttachments:
    def __init__(self, data):
        self.data = data

    def get(self, **kwargs):
        return FakeRequest({"data": self.data[kwargs["id"]]})


class FakeMessages:
    def __init__(self, messages, attachment_data):
        self.listed = [{"id": message_id} for message_id in messages]
        self.messages = messages
        self.attachment_data = attachment_data
        self.list_kwargs = None
        self.get_calls = []

    def list(self, **kwargs):
        self.list_kwargs = kwargs
        return FakeRequest({"messages": self.listed})

    def get(self, **kwargs):
        self.get_calls.append(kwargs)
        return FakeRequest(self.messages[kwargs["id"]])

    def attachments(self):
        return FakeAttachments(self.attachment_data)


class FakeLabels:
    def __init__(self, labels):
        self.labels = labels

    def list(self, **kwargs):
        return FakeRequest({"labels": self.labels})


class FakeUsers:
    def __init__(self, messages, labels):
        self._messages = messages
        self._labels = FakeLabels(labels)

    def messages(self):
        return self._messages

    def labels(self):
        return self._labels


class FakeService:
    def __init__(self, messages, attachments, labels):
        self.users_api = FakeUsers(FakeMessages(messages, attachments), labels)

    def users(self):
        return self.users_api


def header(name, value):
    return {"name": name, "value": value}


def message(
    message_id="message-1",
    *,
    headers=None,
    parts=None,
    label_ids=None,
):
    return {
        "id": message_id,
        "labelIds": label_ids or [],
        "payload": {
            "headers": headers
            or [
                header("From", "Jane Doe <jane@example.com>"),
                header("Subject", "Application"),
            ],
            "parts": parts or [],
        },
    }


def part(filename, *, attachment_id=None, data=None, nested_parts=None):
    body = {}
    if attachment_id:
        body["attachmentId"] = attachment_id
    elif data is not None:
        body["data"] = encoded(data)
    value = {"filename": filename, "body": body}
    if nested_parts is not None:
        value["parts"] = nested_parts
    return value


def fetch_with(service, **kwargs):
    with patch(
        "services.gmail_service.get_service", return_value=service
    ):
        return gmail_service.fetch_resume_emails(**kwargs)


class GmailQueryTests(unittest.TestCase):
    def setUp(self):
        self.original_label = Config.GMAIL_LABEL
        Config.GMAIL_LABEL = "Applications"

    def tearDown(self):
        Config.GMAIL_LABEL = self.original_label

    def test_existing_query_is_preserved_without_extra_labels(self):
        service = FakeService(
            {"message-1": message(parts=[part("resume.pdf", data=b"pdf")])},
            {},
            [],
        )

        fetch_with(service)

        self.assertEqual(
            service.users().messages().list_kwargs["q"],
            "is:unread has:attachment label:Applications",
        )

    def test_extra_labels_expand_query_with_deduplication(self):
        service = FakeService(
            {"message-1": message(parts=[part("resume.pdf", data=b"pdf")])},
            {},
            [],
        )

        fetch_with(
            service,
            extra_labels=[
                "Applications/Backend",
                "applications/backend",
                "Applications/Product",
                "Applications",
            ],
        )

        self.assertEqual(
            service.users().messages().list_kwargs["q"],
            "is:unread has:attachment "
            '(label:"Applications" OR label:"Applications/Backend" '
            'OR label:"Applications/Product")',
        )


class GmailParsingTests(unittest.TestCase):
    def setUp(self):
        self.original_label = Config.GMAIL_LABEL
        Config.GMAIL_LABEL = "Applications"

    def tearDown(self):
        Config.GMAIL_LABEL = self.original_label

    def test_recipients_come_from_delivery_headers_and_exclude_from(self):
        full_message = message(
            headers=[
                header("From", "Sender <sender@example.com>"),
                header(
                    "To",
                    "Jane <JANE@example.com>, jobs@example.com",
                ),
                header("Cc", "CC@example.com, jane@example.com"),
                header("Delivered-To", "delivered@example.com"),
                header("X-Original-To", "original@example.com"),
                header("Subject", "Application"),
            ],
            parts=[part("resume.pdf", data=b"pdf")],
        )
        service = FakeService({"message-1": full_message}, {}, [])

        items = fetch_with(service)

        self.assertEqual(
            items[0]["recipients"],
            [
                "jane@example.com",
                "jobs@example.com",
                "cc@example.com",
                "delivered@example.com",
                "original@example.com",
            ],
        )
        self.assertNotIn("sender@example.com", items[0]["recipients"])

    def test_label_ids_are_translated_to_names_and_unknown_ids_are_ignored(self):
        full_message = message(
            parts=[part("resume.pdf", data=b"pdf")],
            label_ids=["Label_1", "Label_2", "Label_Missing", "Label_1"],
        )
        labels = [
            {"id": "Label_1", "name": "Applications/Backend"},
            {"id": "Label_2", "name": "Applications/Product"},
        ]
        service = FakeService({"message-1": full_message}, {}, labels)

        items = fetch_with(service)

        self.assertEqual(
            items[0]["labels"],
            ["Applications/Backend", "Applications/Product"],
        )

    def test_multiple_attachments_keep_distinct_api_ids_and_keys(self):
        full_message = message(
            parts=[
                part("first.pdf", attachment_id="attachment-1"),
                part("second.docx", attachment_id="attachment-2"),
                part("photo.png", attachment_id="attachment-3"),
            ]
        )
        service = FakeService(
            {"message-1": full_message},
            {
                "attachment-1": encoded(b"first"),
                "attachment-2": encoded(b"second"),
                "attachment-3": encoded(b"photo"),
            },
            [],
        )

        items = fetch_with(service)
        attachments = items[0]["attachments"]

        self.assertEqual([item["filename"] for item in attachments], [
            "first.pdf",
            "second.docx",
        ])
        self.assertEqual(
            [item["attachment_id"] for item in attachments],
            ["attachment-1", "attachment-2"],
        )
        self.assertEqual(
            [item["attachment_key"] for item in attachments],
            ["attachment-1", "attachment-2"],
        )
        self.assertEqual(
            [item["file_bytes"] for item in attachments], [b"first", b"second"]
        )

    def test_missing_attachment_ids_use_stable_distinct_fallback_keys(self):
        full_message = message(
            parts=[
                part("first.pdf", data=b"identical"),
                part("second.pdf", data=b"identical"),
            ]
        )
        service = FakeService({"message-1": full_message}, {}, [])

        first_fetch = fetch_with(service)
        second_fetch = fetch_with(service)

        first_keys = [
            item["attachment_key"]
            for item in first_fetch[0]["attachments"]
        ]
        second_keys = [
            item["attachment_key"]
            for item in second_fetch[0]["attachments"]
        ]
        self.assertEqual(first_keys, second_keys)
        self.assertNotEqual(first_keys[0], first_keys[1])
        self.assertTrue(first_keys[0].startswith("fallback:message-1:0:"))
        self.assertTrue(first_keys[1].startswith("fallback:message-1:1:"))
        self.assertTrue(
            all(item["attachment_id"] is None for item in first_fetch[0]["attachments"])
        )

    def test_nested_mime_attachments_are_not_claimed_as_supported(self):
        full_message = message(
            parts=[
                part(
                    "",
                    nested_parts=[part("nested.pdf", data=b"nested")],
                )
            ]
        )
        service = FakeService({"message-1": full_message}, {}, [])

        self.assertEqual(fetch_with(service), [])

    def test_message_without_supported_top_level_attachment_is_skipped(self):
        full_message = message(parts=[part("photo.png", data=b"photo")])
        service = FakeService({"message-1": full_message}, {}, [])

        self.assertEqual(fetch_with(service), [])


if __name__ == "__main__":
    unittest.main()
