from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.generate_catalog import (
    build_catalog,
    categorize,
    parse_description,
    write_catalog,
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


class GenerateCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.temp_path = Path(self.temp_dir.name)
        self.license_path = Path(__file__).resolve().parents[1] / "LICENSE-DICTIONARYDATA"

    def test_build_catalog_populates_rights_and_source_fields(self) -> None:
        data_dir = self.temp_path / "data"
        data_dir.mkdir()
        self._create_valid_database(data_dir / "first.db", source_sha256="first-source")
        self._create_valid_database(data_dir / "second.db", source_sha256="second-source")

        catalog, provenance = build_catalog(data_dir, self.license_path)

        self.assertEqual(catalog["schema_version"], 1)
        self.assertEqual(catalog["release_version"], "1.0.0")
        self.assertIsInstance(catalog["generated_at"], str)
        self.assertTrue(catalog["generated_at"])
        self.assertEqual(len(catalog["packs"]), 2)
        self.assertEqual([pack["file"] for pack in catalog["packs"]], ["first.db", "second.db"])
        self.assertEqual(provenance["evidence"], "EVID-DICTIONARYDATA-APACHE2-C71D239D")

    def test_build_catalog_sets_attribution_for_every_pack(self) -> None:
        data_dir = self.temp_path / "data"
        data_dir.mkdir()
        self._create_valid_database(data_dir / "first.db")
        self._create_valid_database(data_dir / "second.db")

        catalog, _ = build_catalog(data_dir, self.license_path)

        self.assertEqual(
            [pack["attribution"] for pack in catalog["packs"]],
            ["DictionaryData", "DictionaryData"],
        )

        for pack in catalog["packs"]:
            with self.subTest(file=pack["file"]):
                self.assertEqual(pack["rights_status"], "cleared")
                self.assertEqual(pack["source_dataset"], "DictionaryData")
                self.assertEqual(pack["source_license"], "Apache-2.0")
                self.assertEqual(
                    pack["source_license_sha256"],
                    "C71D239DF91726FC519C6EB72D318EC65820627232B2F796219E87DCF35D0AB4",
                )
                self.assertEqual(pack["evidence"], "EVID-DICTIONARYDATA-APACHE2-C71D239D")
                self.assertEqual(pack["license_url"], "https://www.apache.org/licenses/LICENSE-2.0")
                self.assertIsNone(pack["source_url"])
                self.assertEqual(pack["description"], "Fixture description")

    def test_build_catalog_allows_null_metadata(self) -> None:
        data_dir = self.temp_path / "data"
        data_dir.mkdir()
        self._create_valid_database(
            data_dir / "null-metadata.db",
            source_sha256="",
            description="来源：DictionaryData（null-metadata）。，，",
        )

        catalog, _ = build_catalog(data_dir, self.license_path)

        self.assertEqual(len(catalog["packs"]), 1)
        pack = catalog["packs"][0]
        self.assertIsNone(pack["publisher"])
        self.assertIsNone(pack["publication"])
        self.assertIsNone(pack["source_sha256"])

    def test_parse_description_reads_real_metadata_fields(self) -> None:
        description = (
            "来源：DictionaryData（Fixture Pack）。，人民教育出版社，"
            "2003年6月第1版"
        )

        self.assertEqual(
            parse_description(description),
            ("人民教育出版社", "2003年6月第1版"),
        )
        self.assertEqual(parse_description("Fixture description"), (None, None))

    def test_categorize_uses_declared_keyword_priority(self) -> None:
        cases = {
            "小学英语词汇": "primary",
            "人教版三年级起点五年级上": "primary",
            "初中英语词汇": "middle_school",
            "高中英语词汇": "high_school",
            "四级词汇": "cet4_cet6",
            "考研英语词汇": "graduate_exam",
            "雅思词汇": "overseas_exam",
            "专八词汇": "english_major",
            "通用英语词汇": "other",
        }

        for title, expected_category in cases.items():
            with self.subTest(title=title):
                self.assertEqual(categorize(title), expected_category)

    def test_build_catalog_fails_without_upstream_license(self) -> None:
        data_dir = self.temp_path / "data"
        data_dir.mkdir()
        self._create_valid_database(data_dir / "license-gate.db")
        fake_license_path = self.temp_path / "fake-license"
        fake_license_path.write_text("different upstream license", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, r"unexpected upstream LICENSE SHA-256"):
            build_catalog(data_dir, fake_license_path)

    def test_write_catalog_writes_public_and_dev_files(self) -> None:
        data_dir = self.temp_path / "data"
        output_dir = self.temp_path / "out"
        data_dir.mkdir()
        self._create_valid_database(data_dir / "write-catalog.db")

        write_catalog(data_dir, output_dir, self.license_path)

        public_catalog = json.loads((output_dir / "catalog.json").read_text(encoding="utf-8"))
        dev_catalog = json.loads((output_dir / "catalog.dev.json").read_text(encoding="utf-8"))
        provenance = json.loads((output_dir / "provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(public_catalog, dev_catalog)
        self.assertEqual(len(public_catalog["packs"]), 1)
        self.assertEqual(provenance["evidence"], "EVID-DICTIONARYDATA-APACHE2-C71D239D")

    def _create_valid_database(
        self,
        path: Path,
        source_sha256: str = "fixture-source-sha256",
        description: str = "Fixture description",
    ) -> None:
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
                    description,
                    "en",
                    "English",
                    "English",
                    "dictionary-data",
                    "word.csv",
                    source_sha256,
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
