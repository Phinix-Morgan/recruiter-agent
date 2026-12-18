import contextlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.migrate_multi_role import (
    ATTACHMENT_INDEX,
    LEGACY_COLUMNS,
    MigrationError,
    NEW_COLUMNS,
    ROLE_INDEX,
    build_parser,
    migrate_database,
)


LEGACY_DDL = """
CREATE TABLE applicant (
    id INTEGER NOT NULL,
    name VARCHAR(200),
    email VARCHAR(200) NOT NULL,
    phone VARCHAR(50),
    resume_filename VARCHAR(300),
    resume_text TEXT,
    source VARCHAR(20),
    gmail_message_id VARCHAR(200),
    score INTEGER,
    ai_reasoning TEXT,
    status VARCHAR(30),
    created_at DATETIME,
    decided_at DATETIME,
    PRIMARY KEY (id)
)
"""

LEGACY_ORDER = tuple(LEGACY_COLUMNS)


def legacy_rows():
    return [
        (
            1,
            "Ada Lovelace",
            "ada@example.com",
            "555-0100",
            "ada.pdf",
            "Python services and SQL.",
            "upload",
            None,
            88,
            "Strong evidence.",
            "approved_pending",
            "2026-01-01 10:00:00",
            None,
        ),
        (
            2,
            "Grace Hopper",
            "grace@example.com",
            None,
            "grace.docx",
            "COBOL and compilers.",
            "email",
            "message-2",
            40,
            "Limited evidence.",
            "rejected_pending",
            "2026-01-02 11:00:00",
            "2026-01-02 12:00:00",
        ),
    ]


class MigrationTestBase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)

    def create_legacy_database(self, rows=None, name="legacy.db"):
        path = self.root / name
        connection = sqlite3.connect(str(path))
        try:
            connection.executescript(LEGACY_DDL)
            connection.executemany(
                f"INSERT INTO applicant ({', '.join(LEGACY_ORDER)}) "
                f"VALUES ({', '.join('?' for _ in LEGACY_ORDER)})",
                legacy_rows() if rows is None else rows,
            )
            connection.commit()
        finally:
            connection.close()
        return path

    def selected_rows(self, path):
        connection = sqlite3.connect(str(path))
        try:
            return connection.execute(
                f"SELECT {', '.join(LEGACY_ORDER)} FROM applicant ORDER BY id"
            ).fetchall()
        finally:
            connection.close()

    def columns(self, path):
        connection = sqlite3.connect(str(path))
        try:
            return {
                row[1]: {
                    "type": row[2],
                    "notnull": row[3],
                    "default": row[4],
                    "pk": row[5],
                }
                for row in connection.execute("PRAGMA table_info('applicant')").fetchall()
            }
        finally:
            connection.close()

    def indexes(self, path):
        connection = sqlite3.connect(str(path))
        try:
            indexes = {}
            for row in connection.execute("PRAGMA index_list('applicant')").fetchall():
                indexes[row[1]] = {
                    "unique": bool(row[2]),
                    "columns": [
                        info[2]
                        for info in connection.execute(
                            f'PRAGMA index_info("{row[1]}")'
                        ).fetchall()
                    ],
                }
            return indexes
        finally:
            connection.close()

    def assert_integrity_ok(self, path):
        connection = sqlite3.connect(str(path))
        try:
            result = [row[0] for row in connection.execute("PRAGMA integrity_check")]
        finally:
            connection.close()
        self.assertEqual(result, ["ok"])


class FullMigrationTests(MigrationTestBase):
    def test_migration_is_additive_and_preserves_data(self):
        path = self.create_legacy_database()
        before_rows = self.selected_rows(path)

        result = migrate_database(path)

        self.assertTrue(result["changed"])
        self.assertEqual(result["columns_added"], [name for name, _ in NEW_COLUMNS])
        self.assertEqual(result["indexes_added"], [ROLE_INDEX, ATTACHMENT_INDEX])
        self.assertEqual(result["rows"], len(before_rows))
        self.assertEqual(result["database"], str(path.resolve()))

        self.assert_integrity_ok(path)
        self.assertEqual(self.selected_rows(path), before_rows)

        columns = self.columns(path)
        self.assertTrue(set(LEGACY_COLUMNS).issubset(columns))
        for name, sql_type in NEW_COLUMNS:
            with self.subTest(column=name):
                column = columns[name]
                self.assertEqual(column["type"], sql_type)
                self.assertEqual(column["notnull"], 0)
                self.assertIsNone(column["default"])
                self.assertEqual(column["pk"], 0)

        indexes = self.indexes(path)
        self.assertEqual(indexes[ROLE_INDEX]["columns"], ["role_slug"])
        self.assertFalse(indexes[ROLE_INDEX]["unique"])
        self.assertEqual(indexes[ATTACHMENT_INDEX]["columns"], ["gmail_attachment_id"])
        self.assertTrue(indexes[ATTACHMENT_INDEX]["unique"])

    def test_backup_is_timestamped_and_matches_pre_migration_database(self):
        path = self.create_legacy_database()
        before_rows = self.selected_rows(path)

        result = migrate_database(path)
        backup = Path(result["backup"])

        self.assertTrue(backup.exists())
        self.assertRegex(backup.name, r"^legacy\.db\.\d{8}T\d{12}Z\.bak$")
        self.assertEqual(backup.parent, path.parent / "backups")
        self.assertEqual(self.selected_rows(backup), before_rows)
        self.assertEqual(set(self.columns(backup)), set(LEGACY_COLUMNS))
        self.assert_integrity_ok(backup)

    def test_custom_backup_directory_is_used(self):
        path = self.create_legacy_database()
        backup_dir = self.root / "custom-backups"

        result = migrate_database(path, backup_dir=backup_dir)

        self.assertEqual(Path(result["backup"]).parent, backup_dir.resolve())

    def test_idempotent_rerun_changes_nothing_and_adds_no_backup(self):
        path = self.create_legacy_database()
        migrate_database(path)
        backup_dir = path.parent / "backups"
        backups_before = sorted(item.name for item in backup_dir.iterdir())
        columns_before = self.columns(path)
        rows_before = self.selected_rows(path)

        result = migrate_database(path)

        self.assertFalse(result["changed"])
        self.assertIsNone(result["backup"])
        self.assertEqual(result["columns_added"], [])
        self.assertEqual(result["indexes_added"], [])
        self.assertEqual(sorted(item.name for item in backup_dir.iterdir()), backups_before)
        self.assertEqual(self.columns(path), columns_before)
        self.assertEqual(self.selected_rows(path), rows_before)

    def test_partial_schema_only_adds_missing_pieces(self):
        path = self.create_legacy_database()
        connection = sqlite3.connect(str(path))
        try:
            connection.execute('ALTER TABLE applicant ADD COLUMN "role_slug" VARCHAR(80)')
            connection.commit()
        finally:
            connection.close()

        result = migrate_database(path)

        self.assertNotIn("role_slug", result["columns_added"])
        self.assertEqual(len(result["columns_added"]), len(NEW_COLUMNS) - 1)
        self.assertEqual(result["indexes_added"], [ROLE_INDEX, ATTACHMENT_INDEX])
        self.assertTrue({name for name, _ in NEW_COLUMNS}.issubset(self.columns(path)))


class SafetyTests(MigrationTestBase):
    def test_missing_database_is_rejected_without_creating_anything(self):
        missing = self.root / "missing.db"

        with self.assertRaises(MigrationError):
            migrate_database(missing)

        self.assertFalse(missing.exists())
        self.assertFalse((self.root / "backups").exists())

    def test_database_without_applicant_table_is_rejected(self):
        path = self.root / "empty.db"
        connection = sqlite3.connect(str(path))
        try:
            connection.execute("CREATE TABLE other (id INTEGER PRIMARY KEY)")
            connection.commit()
        finally:
            connection.close()

        with self.assertRaises(MigrationError) as ctx:
            migrate_database(path)

        self.assertIn("no 'applicant' table", str(ctx.exception))
        self.assertFalse((self.root / "backups").exists())

    def test_duplicate_non_null_attachment_ids_fail_before_creating_index_or_backup(self):
        path = self.create_legacy_database()
        connection = sqlite3.connect(str(path))
        try:
            connection.execute(
                'ALTER TABLE applicant ADD COLUMN "gmail_attachment_id" VARCHAR(300)'
            )
            connection.execute(
                "UPDATE applicant SET gmail_attachment_id = 'duplicate-value'"
            )
            connection.commit()
        finally:
            connection.close()

        with self.assertRaises(MigrationError) as ctx:
            migrate_database(path)

        self.assertIn("duplicate non-null gmail_attachment_id", str(ctx.exception))
        self.assertNotIn("role_slug", self.columns(path))
        self.assertFalse((self.root / "backups").exists())

    def test_multiple_nulls_are_allowed_and_duplicate_non_nulls_are_rejected(self):
        path = self.create_legacy_database()
        migrate_database(path)

        connection = sqlite3.connect(str(path))
        try:
            connection.execute(
                "INSERT INTO applicant (email, gmail_attachment_id) VALUES (?, ?)",
                ("null-one@example.com", None),
            )
            connection.execute(
                "INSERT INTO applicant (email, gmail_attachment_id) VALUES (?, ?)",
                ("null-two@example.com", None),
            )
            connection.execute(
                "INSERT INTO applicant (email, gmail_attachment_id) VALUES (?, ?)",
                ("first@example.com", "attachment-1"),
            )
            connection.commit()

            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO applicant (email, gmail_attachment_id) VALUES (?, ?)",
                    ("second@example.com", "attachment-1"),
                )
        finally:
            connection.close()


class CliTests(unittest.TestCase):
    def test_database_argument_is_required(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                build_parser().parse_args([])


if __name__ == "__main__":
    unittest.main()
