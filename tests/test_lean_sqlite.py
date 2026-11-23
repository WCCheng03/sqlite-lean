from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.lean_sqlite import LeanPackInfo, sha256_file, verify_lean_database


LEARNING_PACK_COLUMNS = (
    "id",
    "version",
    "title",
    "description",
    "language_code",
    "language_name",
    "language_native_name",
    "source_kind",
    "source_file_name",
    "source_sha256",
    "source_page_count",
)

SOURCE_WORD_COLUMNS = (
    "pack_id",
    "id",
    "sort_index",
    "headword",
    "reading",
    "part_of_speech",
    "sense_key",
    "definitions_json",
    "examples_json",
    "forms_json",
    "questions_json",
)


class LeanSQLiteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.temp_path = Path(self.temp_dir.name)

    def test_verify_lean_database_reads_valid_fixture(self) -> None:
        path = self._create_valid_database()

        info = verify_lean_database(path)

        self.assertIsInstance(info, LeanPackInfo)
        self.assertEqual(info.file_name, path.name)
        self.assertEqual(info.title, "Fixture Pack")
        self.assertEqual(info.description, "Fixture description")
        self.assertEqual(info.language_code, "en")
        self.assertEqual(info.source_kind, "dictionary-data")
        self.assertEqual(info.source_file_name, "word.csv")
        self.assertEqual(info.source_sha256, "fixture-source-sha256")
        self.assertEqual(info.word_count, 1)
        self.assertEqual(info.question_count, 3)
        self.assertEqual(info.size_bytes, path.stat().st_size)
        self.assertEqual(info.sha256, sha256_file(path))

    def test_verify_lean_database_rejects_wrong_user_version(self) -> None:
        path = self._create_valid_database()
        self._execute_sql(path, "PRAGMA user_version = 16;")

        with self.assertRaisesRegex(
            ValueError, r"unsupported user_version: expected 17, got 16"
        ):
            verify_lean_database(path)

    def test_verify_lean_database_rejects_extra_table(self) -> None:
        path = self._create_valid_database()
        self._execute_sql(path, "CREATE TABLE extra_business_table (id INTEGER);")

        with self.assertRaisesRegex(
            ValueError,
            r"unexpected user tables: missing \[\], extra \['extra_business_table'\]",
        ):
            verify_lean_database(path)

    def test_verify_lean_database_rejects_missing_column(self) -> None:
        path = self._create_valid_database()
        self._execute_sql(path, "ALTER TABLE source_words DROP COLUMN reading;")

        with self.assertRaisesRegex(
            ValueError, r"missing required columns for source_words: \['reading'\]"
        ):
            verify_lean_database(path)

    def test_verify_lean_database_rejects_corrupt_file(self) -> None:
        path = self.temp_path / "corrupt.db"
        path.write_bytes(b"this is not a sqlite database")

        with self.assertRaisesRegex(ValueError, r"invalid SQLite database"):
            verify_lean_database(path)

    def test_verify_lean_database_rejects_malformed_questions_json(self) -> None:
        path = self._create_valid_database()
        self._execute_sql(
            path,
            "UPDATE source_words SET questions_json = '{\"not\": \"an array\"}';",
        )

        with self.assertRaisesRegex(
            ValueError,
            r"invalid questions_json for source_words.id=10: expected a JSON array",
        ):
            verify_lean_database(path)

    def test_verify_lean_database_requires_exactly_one_pack_row(self) -> None:
        empty_path = self._create_valid_database("empty-pack.db")
        self._execute_sql(empty_path, "DELETE FROM learning_packs;")
        duplicate_path = self._create_valid_database("duplicate-pack.db")
        self._execute_sql(
            duplicate_path,
            "INSERT INTO learning_packs SELECT * FROM learning_packs;",
        )

        for path in (empty_path, duplicate_path):
            with self.subTest(path=path.name):
                with self.assertRaisesRegex(
                    ValueError, r"learning_packs must contain exactly one row"
                ):
                    verify_lean_database(path)

    def _create_valid_database(self, name: str = "valid-pack.db") -> Path:
        path = self.temp_path / name
        connection = sqlite3.connect(path)
        try:
            connection.executescript(
                f"""
                CREATE TABLE learning_packs (
                    {", ".join(LEARNING_PACK_COLUMNS)}
                );
                CREATE TABLE source_words (
                    {", ".join(SOURCE_WORD_COLUMNS)}
                );
                PRAGMA user_version = 17;
                """
            )
            connection.execute(
                """
                INSERT INTO learning_packs VALUES (
                    1, 17, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    "Fixture Pack",
                    "Fixture description",
                    "en",
                    "English",
                    "English",
                    "dictionary-data",
                    "word.csv",
                    "fixture-source-sha256",
                    12,
                ),
            )
            connection.execute(
                """
                INSERT INTO source_words VALUES (
                    1, 10, 0, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    "fixture",
                    "/fixture/",
                    "noun",
                    "fixture-sense",
                    json.dumps({"noun": ["fixture definition"]}),
                    json.dumps([]),
                    json.dumps({}),
                    json.dumps([{"id": 1}, {"id": 2}, {"id": 3}]),
                ),
            )
            connection.commit()
        finally:
            connection.close()
        return path

    def _execute_sql(self, path: Path, sql: str) -> None:
        connection = sqlite3.connect(path)
        try:
            connection.executescript(sql)
            connection.commit()
        finally:
            connection.close()
