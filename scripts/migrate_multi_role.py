"""Additive migration for the multi-role applicant schema.

Usage:
    python scripts/migrate_multi_role.py --database /path/to/recruitment.db

The database path is always explicit: this script never defaults to the
application's instance database. It only adds nullable columns and indexes.
Run it while the application is stopped.
"""

import argparse
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path


LEGACY_COLUMNS = {
    "id": "INTEGER",
    "name": "VARCHAR(200)",
    "email": "VARCHAR(200)",
    "phone": "VARCHAR(50)",
    "resume_filename": "VARCHAR(300)",
    "resume_text": "TEXT",
    "source": "VARCHAR(20)",
    "gmail_message_id": "VARCHAR(200)",
    "score": "INTEGER",
    "ai_reasoning": "TEXT",
    "status": "VARCHAR(30)",
    "created_at": "DATETIME",
    "decided_at": "DATETIME",
}

NEW_COLUMNS = (
    ("role_slug", "VARCHAR(80)"),
    ("role_title", "VARCHAR(200)"),
    ("role_assignment_source", "VARCHAR(40)"),
    ("role_assigned_at", "DATETIME"),
    ("role_criteria_version", "VARCHAR(32)"),
    ("score_threshold", "INTEGER"),
    ("recommendation", "VARCHAR(30)"),
    ("evaluation_confidence", "VARCHAR(20)"),
    ("evaluation_model", "VARCHAR(100)"),
    ("evaluated_at", "DATETIME"),
    ("resume_parse_ok", "BOOLEAN"),
    ("evaluation_data", "JSON"),
    ("decision_reason", "TEXT"),
    ("gmail_attachment_id", "VARCHAR(300)"),
)

ROLE_INDEX = "ix_applicant_role_slug"
ATTACHMENT_INDEX = "uq_applicant_gmail_attachment_id"


class MigrationError(RuntimeError):
    """Raised when the database cannot be migrated safely."""


def _connect(path):
    connection = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _normalise_type(value):
    return " ".join((value or "").upper().split())


def _table_exists(connection):
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'applicant'"
    ).fetchone()
    return row is not None


def _columns(connection):
    if not _table_exists(connection):
        raise MigrationError("Database has no 'applicant' table; refusing to migrate.")

    columns = {}
    for row in connection.execute("PRAGMA table_info('applicant')").fetchall():
        columns[row[1]] = {
            "type": row[2],
            "notnull": row[3],
            "default": row[4],
            "pk": row[5],
        }
    return columns


def _row_count(connection):
    return connection.execute("SELECT COUNT(*) FROM applicant").fetchone()[0]


def _integrity_check(connection, label):
    results = [row[0] for row in connection.execute("PRAGMA integrity_check").fetchall()]
    if results != ["ok"]:
        raise MigrationError(f"{label} failed integrity check: {'; '.join(results)}")


def _indexes(connection):
    indexes = {}
    for row in connection.execute("PRAGMA index_list('applicant')").fetchall():
        name = row[1]
        columns = [
            info[2]
            for info in connection.execute(f'PRAGMA index_info("{name}")').fetchall()
        ]
        indexes[name] = {"unique": bool(row[2]), "columns": columns}
    return indexes


def _legacy_columns(columns):
    missing = [name for name in LEGACY_COLUMNS if name not in columns]
    if missing:
        raise MigrationError(
            "Refusing to migrate: legacy column(s) missing: " + ", ".join(missing)
        )

    for name, expected_type in LEGACY_COLUMNS.items():
        actual_type = _normalise_type(columns[name]["type"])
        if actual_type != _normalise_type(expected_type):
            raise MigrationError(
                f"Refusing to migrate: legacy column {name} has type "
                f"{columns[name]['type']!r}, expected {expected_type!r}."
            )

    if columns["id"]["pk"] != 1:
        raise MigrationError("Refusing to migrate: 'id' is not the legacy primary key.")
    if columns["email"]["notnull"] != 1:
        raise MigrationError("Refusing to migrate: legacy email column is not NOT NULL.")


def _duplicate_attachment_ids(connection):
    columns = _columns(connection)
    if "gmail_attachment_id" not in columns:
        return []

    return connection.execute(
        """
        SELECT gmail_attachment_id, COUNT(*)
        FROM applicant
        WHERE gmail_attachment_id IS NOT NULL
        GROUP BY gmail_attachment_id
        HAVING COUNT(*) > 1
        ORDER BY gmail_attachment_id
        """
    ).fetchall()


def _verify_schema(connection, expected_rows=None):
    columns = _columns(connection)
    _legacy_columns(columns)

    for name, expected_type in NEW_COLUMNS:
        if name not in columns:
            raise MigrationError(f"Schema verification failed: missing column {name}.")
        column = columns[name]
        if _normalise_type(column["type"]) != _normalise_type(expected_type):
            raise MigrationError(
                f"Schema verification failed: column {name} has type "
                f"{column['type']!r}, expected {expected_type!r}."
            )
        if column["notnull"] != 0:
            raise MigrationError(
                f"Schema verification failed: column {name} must be nullable."
            )
        if column["default"] is not None:
            raise MigrationError(
                f"Schema verification failed: column {name} must not have a default."
            )
        if column["pk"] != 0:
            raise MigrationError(
                f"Schema verification failed: column {name} must not be a primary key."
            )

    indexes = _indexes(connection)
    role_index = indexes.get(ROLE_INDEX)
    if not role_index or role_index["columns"] != ["role_slug"]:
        raise MigrationError(
            f"Schema verification failed: missing index {ROLE_INDEX} on role_slug."
        )

    attachment_index = indexes.get(ATTACHMENT_INDEX)
    if (
        not attachment_index
        or not attachment_index["unique"]
        or attachment_index["columns"] != ["gmail_attachment_id"]
    ):
        raise MigrationError(
            "Schema verification failed: missing unique index "
            f"{ATTACHMENT_INDEX} on gmail_attachment_id."
        )

    _integrity_check(connection, "Schema verification")

    if expected_rows is not None:
        actual_rows = _row_count(connection)
        if actual_rows != expected_rows:
            raise MigrationError(
                "Schema verification failed: row count changed from "
                f"{expected_rows} to {actual_rows}."
            )


def _backup_path(database_path, backup_dir):
    directory = Path(backup_dir).expanduser().resolve() if backup_dir else (
        database_path.parent / "backups"
    )
    directory.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    candidate = directory / f"{database_path.name}.{timestamp}.bak"
    suffix = 1
    while candidate.exists():
        candidate = directory / f"{database_path.name}.{timestamp}-{suffix}.bak"
        suffix += 1
    return candidate


def _create_backup(database_path, backup_dir, expected_rows):
    backup_path = _backup_path(database_path, backup_dir)

    source = _connect(database_path)
    destination = sqlite3.connect(str(backup_path))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()

    shutil.copymode(database_path, backup_path)

    connection = _connect(backup_path)
    try:
        _integrity_check(connection, "Backup")
        backup_rows = _row_count(connection)
    finally:
        connection.close()

    if backup_rows != expected_rows:
        raise MigrationError(
            f"Backup verification failed: expected {expected_rows} rows, found {backup_rows}."
        )

    return backup_path


def migrate_database(database_path, backup_dir=None):
    """Apply the additive multi-role schema and return a summary dictionary."""
    path = Path(database_path).expanduser().resolve()
    if not path.exists():
        raise MigrationError(f"Database not found: {path}")
    if not path.is_file():
        raise MigrationError(f"Database path is not a file: {path}")

    connection = _connect(path)
    try:
        columns = _columns(connection)
        _legacy_columns(columns)

        missing_columns = [name for name, _ in NEW_COLUMNS if name not in columns]
        indexes = _indexes(connection)
        missing_indexes = [
            name for name in (ROLE_INDEX, ATTACHMENT_INDEX) if name not in indexes
        ]

        if not missing_columns and not missing_indexes:
            _verify_schema(connection)
            return {
                "database": str(path),
                "changed": False,
                "backup": None,
                "columns_added": [],
                "indexes_added": [],
                "rows": _row_count(connection),
            }

        if ATTACHMENT_INDEX in missing_indexes:
            duplicates = _duplicate_attachment_ids(connection)
            if duplicates:
                details = ", ".join(
                    f"{value!r} ({count} rows)" for value, count in duplicates
                )
                raise MigrationError(
                    "Cannot create unique index "
                    f"{ATTACHMENT_INDEX}: duplicate non-null gmail_attachment_id "
                    f"value(s): {details}. Resolve duplicates and rerun."
                )

        rows_before = _row_count(connection)
        backup_path = _create_backup(path, backup_dir, rows_before)

        added_columns = list(missing_columns)
        added_indexes = list(missing_indexes)

        try:
            connection.execute("BEGIN IMMEDIATE")
            for name, sql_type in NEW_COLUMNS:
                if name not in columns:
                    connection.execute(
                        f'ALTER TABLE applicant ADD COLUMN "{name}" {sql_type}'
                    )

            if ROLE_INDEX in added_indexes:
                connection.execute(
                    f'CREATE INDEX IF NOT EXISTS "{ROLE_INDEX}" '
                    'ON applicant ("role_slug")'
                )

            if ATTACHMENT_INDEX in added_indexes:
                connection.execute(
                    f'CREATE UNIQUE INDEX IF NOT EXISTS "{ATTACHMENT_INDEX}" '
                    'ON applicant ("gmail_attachment_id")'
                )

            _verify_schema(connection, expected_rows=rows_before)
            connection.execute("COMMIT")
        except Exception:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

        _verify_schema(connection, expected_rows=rows_before)

        return {
            "database": str(path),
            "changed": True,
            "backup": str(backup_path),
            "columns_added": added_columns,
            "indexes_added": added_indexes,
            "rows": rows_before,
        }
    finally:
        connection.close()


def build_parser():
    parser = argparse.ArgumentParser(
        description=(
            "Add the nullable multi-role columns and indexes to an existing "
            "SQLite applicant database. The database path is required."
        )
    )
    parser.add_argument(
        "--database",
        required=True,
        help="Explicit path to the SQLite database to migrate.",
    )
    parser.add_argument(
        "--backup-dir",
        default=None,
        help="Directory for the timestamped backup (default: <database dir>/backups).",
    )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        result = migrate_database(args.database, backup_dir=args.backup_dir)
    except (MigrationError, sqlite3.Error) as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        return 1

    if result["changed"]:
        print(f"Migrated: {result['database']}")
        print(f"Backup: {result['backup']}")
        print(f"Columns added: {', '.join(result['columns_added']) or 'none'}")
        print(f"Indexes added: {', '.join(result['indexes_added']) or 'none'}")
        print(f"Rows preserved: {result['rows']}")
    else:
        print(f"No changes needed: {result['database']}")
        print(f"Schema already current; rows preserved: {result['rows']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
