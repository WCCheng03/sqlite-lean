from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import subprocess
import tempfile
import unittest
import sys
from pathlib import Path

from scripts.lean_sqlite import sha256_file
from scripts.verify_release import VerificationReport, main, verify_release


EVIDENCE_ID = "EVID-DICTIONARYDATA-APACHE2-C71D239D"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
LICENSE_SHA256 = (
    "C71D239DF91726FC519C6EB72D318EC65820627232B2F796219E87DCF35D0AB4"
)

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
    "updated_at",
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


class VerifyReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.temp_path = Path(self.temp_dir.name)
        self.data_dir = self.temp_path / "data"
        self.data_dir.mkdir()

    def test_verify_release_accepts_valid_catalog(self) -> None:
        first = self._create_valid_database(self.data_dir / "first.db")
        second = self._create_valid_database(self.data_dir / "second.db")
        catalog_path = self._write_catalog(first, second)

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=2,
        )

        self.assertIsInstance(report, VerificationReport)
        self.assertTrue(report.ok)
        self.assertEqual(report.errors, [])

    def test_verify_release_rejects_wrong_pack_count(self) -> None:
        first = self._create_valid_database(self.data_dir / "first.db")
        second = self._create_valid_database(self.data_dir / "second.db")
        catalog_path = self._write_catalog(first, second)

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=558,
        )

        self.assertFalse(report.ok)
        self.assertTrue(any("558" in error for error in report.errors), report.errors)

    def test_verify_release_rejects_duplicate_file_names(self) -> None:
        first = self._create_valid_database(self.data_dir / "first.db")
        second = self._create_valid_database(self.data_dir / "second.db")
        catalog_path = self._write_catalog(first, first, second)

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=2,
        )

        self.assertFalse(report.ok)
        self.assertTrue(any("duplicate" in error for error in report.errors))

    def test_verify_release_rejects_non_cleared_entry(self) -> None:
        path = self._create_valid_database(self.data_dir / "pending.db")
        catalog_path = self._write_catalog(path, rights_status="pending")

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=1,
        )

        self.assertFalse(report.ok)
        self.assertTrue(any("cleared" in error for error in report.errors))

    def test_verify_release_rejects_file_hash_mismatch(self) -> None:
        path = self._create_valid_database(self.data_dir / "wrong-hash.db")
        catalog_path = self._write_catalog(path, sha256="0" * 64)

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=1,
        )

        self.assertFalse(report.ok)
        self.assertTrue(any("sha256" in error for error in report.errors))

    def test_verify_release_rejects_wrong_license(self) -> None:
        path = self._create_valid_database(self.data_dir / "wrong-license.db")
        catalog_path = self._write_catalog(path, source_license="MIT")

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=1,
        )

        self.assertFalse(report.ok)
        self.assertTrue(any("Apache-2.0" in error for error in report.errors))

    def test_verify_release_rejects_missing_file(self) -> None:
        path = self._create_valid_database(self.data_dir / "missing.db")
        path.unlink()
        catalog_path = self._write_catalog(path, sha256="0" * 64)

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=1,
        )

        self.assertFalse(report.ok)
        self.assertTrue(any("missing.db" in error for error in report.errors))

    def test_verify_release_rejects_invalid_database(self) -> None:
        path = self.data_dir / "invalid.db"
        path.write_bytes(b"this is not a sqlite database")
        catalog_path = self._write_catalog(path)

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=1,
        )

        self.assertFalse(report.ok)
        self.assertTrue(any("invalid.db" in error for error in report.errors))

    def test_verify_release_rejects_title_not_in_book_csv(self) -> None:
        first = self._create_valid_database(self.data_dir / "listed.db")
        second = self._create_valid_database(self.data_dir / "unlisted.db")
        catalog_path = self._write_catalog(first, second)
        books_path = self.temp_path / "book.csv"
        books_path.write_text("bk_name\nlisted\n", encoding="utf-8")

        report = verify_release(
            self.data_dir,
            catalog_path,
            books_path=books_path,
            expected_count=2,
        )

        self.assertFalse(report.ok)
        self.assertTrue(any("unlisted" in error for error in report.errors))

    def test_verify_release_rejects_catalog_title_mismatch(self) -> None:
        path = self._create_valid_database(self.data_dir / "mismatched-title.db")
        catalog_path = self._write_catalog(path, title="A Different Title")

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=1,
        )

        self.assertFalse(report.ok)
        self.assertTrue(
            any("title mismatch" in error for error in report.errors),
            report.errors,
        )

    def test_verify_release_rejects_catalog_source_kind_mismatch(self) -> None:
        path = self._create_valid_database(self.data_dir / "mismatched-source.db")
        catalog_path = self._write_catalog(
            path,
            source_kind="not-dictionary-data",
        )

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=1,
        )

        self.assertFalse(report.ok)
        self.assertTrue(
            any("source_kind" in error for error in report.errors),
            report.errors,
        )

    def test_verify_release_rejects_non_dictionary_database(self) -> None:
        path = self._create_valid_database(self.data_dir / "other-source.db")
        self._execute_sql(
            path,
            "UPDATE learning_packs SET source_kind = 'other-source';",
        )
        catalog_path = self._write_catalog(path)

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=1,
        )

        self.assertFalse(report.ok)
        self.assertTrue(
            any("source_kind is not dictionary-data" in error for error in report.errors),
            report.errors,
        )

    def test_verify_release_rejects_catalog_source_dataset_mismatch(self) -> None:
        path = self._create_valid_database(self.data_dir / "mismatched-dataset.db")
        catalog_path = self._write_catalog(path)
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        catalog["packs"][0]["source_dataset"] = "OtherData"
        catalog_path.write_text(
            json.dumps(catalog, ensure_ascii=False),
            encoding="utf-8",
        )

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=1,
        )

        self.assertFalse(report.ok)
        self.assertTrue(
            any("source_dataset" in error for error in report.errors),
            report.errors,
        )

    def test_verify_release_skips_book_check_when_books_path_omitted(self) -> None:
        path = self._create_valid_database(self.data_dir / "first.db")
        catalog_path = self._write_catalog(path)

        report = verify_release(
            self.data_dir,
            catalog_path,
            expected_count=1,
        )

        self.assertTrue(report.ok, report.errors)

    def test_cli_prints_ok_for_clean_report(self) -> None:
        first = self._create_valid_database(self.data_dir / "first.db")
        second = self._create_valid_database(self.data_dir / "second.db")
        catalog_path = self._write_catalog(first, second)
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            exit_code = main(
                [
                    "--data",
                    str(self.data_dir),
                    "--catalog",
                    str(catalog_path),
                    "--expected-count",
                    "2",
                ]
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(output.getvalue(), "OK: 2 packs verified\n")

    def test_cli_reports_errors_and_fails_for_non_cleared_entry(self) -> None:
        path = self._create_valid_database(self.data_dir / "pending.db")
        catalog_path = self._write_catalog(path, rights_status="pending")
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            exit_code = main(
                [
                    "--data",
                    str(self.data_dir),
                    "--catalog",
                    str(catalog_path),
                    "--expected-count",
                    "1",
                ]
            )

        self.assertEqual(exit_code, 1)
        self.assertIn("pending.db", output.getvalue())

    def test_cli_runs_as_script(self) -> None:
        first = self._create_valid_database(self.data_dir / "first.db")
        second = self._create_valid_database(self.data_dir / "second.db")
        catalog_path = self._write_catalog(first, second)

        process = subprocess.run(
            [
                sys.executable,
                str(PROJECT_ROOT / "scripts" / "verify_release.py"),
                "--data",
                str(self.data_dir),
                "--catalog",
                str(catalog_path),
                "--expected-count",
                "2",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(process.stdout, "OK: 2 packs verified\n")

    def _create_valid_database(self, path: Path) -> Path:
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
                CREATE INDEX learning_packs_language
                    ON learning_packs (language_code, updated_at);
                CREATE INDEX source_words_pack_sort
                    ON source_words (pack_id, sort_index);
                PRAGMA user_version = 17;
                """
            )
            connection.execute(
                """
                INSERT INTO learning_packs VALUES (
                    1, 17, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    path.stem,
                    "Fixture description",
                    "en",
                    "English",
                    "English",
                    "dictionary-data",
                    "word.csv",
                    "fixture-source-sha256",
                    12,
                    1,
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

    def _write_catalog(
        self,
        *database_paths: Path,
        rights_status: str = "cleared",
        sha256: str | None = None,
        source_license: str = "Apache-2.0",
        title: str | None = None,
        source_kind: str = "dictionary-data",
    ) -> Path:
        entries = []
        for path in database_paths:
            entries.append(
                {
                    "file": path.name,
                    "title": title or path.stem,
                    "rights_status": rights_status,
                    "evidence": EVIDENCE_ID,
                    "source_license": source_license,
                    "source_license_sha256": LICENSE_SHA256,
                    "source_kind": source_kind,
                    "source_dataset": "DictionaryData",
                    "sha256": sha256 or sha256_file(path),
                }
            )
        catalog_path = self.temp_path / "catalog.json"
        catalog_path.write_text(
            json.dumps({"packs": entries}, ensure_ascii=False),
            encoding="utf-8",
        )
        return catalog_path

    def _execute_sql(self, path: Path, sql: str) -> None:
        connection = sqlite3.connect(path)
        try:
            connection.executescript(sql)
            connection.commit()
        finally:
            connection.close()
