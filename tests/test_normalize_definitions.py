from __future__ import annotations

import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import scripts.normalize_definitions as normalize_definitions


class NormalizeDefinitionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database_path = Path(self.temp_dir.name) / "pack.db"
        connection = sqlite3.connect(self.database_path)
        try:
            connection.execute(
                "CREATE TABLE source_words (id TEXT PRIMARY KEY, definitions_json TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO source_words VALUES (?, ?)",
                (
                    "next",
                    json.dumps(
                        ["n.adj.下次的,其次的v.下一个"],
                        ensure_ascii=False,
                    ),
                ),
            )
            connection.commit()
        finally:
            connection.close()

    def test_normalize_database_splits_concatenated_pos_and_is_idempotent(
        self,
    ) -> None:
        if not hasattr(normalize_definitions, "normalize_database"):
            self.fail("normalize_database is missing")

        first = normalize_definitions.normalize_database(self.database_path)
        second = normalize_definitions.normalize_database(self.database_path)

        self.assertEqual(first.changed_words, 1)
        self.assertEqual(second.changed_words, 0)
        self.assertEqual(
            self._read_definitions("next"),
            [
                "n.下次的,其次的",
                "adj.下次的,其次的",
                "v.下一个",
            ],
        )

    def test_normalize_database_can_report_changes_without_writing(self) -> None:
        if not hasattr(normalize_definitions, "normalize_database"):
            self.fail("normalize_database is missing")

        result = normalize_definitions.normalize_database(
            self.database_path,
            write=False,
        )

        self.assertEqual(result.changed_words, 1)
        self.assertEqual(
            self._read_definitions("next"),
            ["n.adj.下次的,其次的v.下一个"],
        )

    def test_cli_defaults_to_dry_run(self) -> None:
        if not hasattr(normalize_definitions, "main"):
            self.fail("main is missing")

        output = io.StringIO()
        with redirect_stdout(output):
            exit_code = normalize_definitions.main(["--data", self.temp_dir.name])

        self.assertEqual(exit_code, 0)
        self.assertIn("dry run", output.getvalue())
        self.assertEqual(
            self._read_definitions("next"),
            ["n.adj.下次的,其次的v.下一个"],
        )

    def test_cli_runs_as_script(self) -> None:
        script_path = (
            Path(__file__).resolve().parents[1]
            / "scripts"
            / "normalize_definitions.py"
        )

        process = subprocess.run(
            [sys.executable, str(script_path), "--data", self.temp_dir.name],
            cwd=script_path.parents[1],
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("dry run", process.stdout)

    def _read_definitions(self, word_id: str) -> list[str]:
        connection = sqlite3.connect(self.database_path)
        try:
            raw = connection.execute(
                "SELECT definitions_json FROM source_words WHERE id = ?",
                (word_id,),
            ).fetchone()[0]
        finally:
            connection.close()
        return json.loads(raw)


if __name__ == "__main__":
    unittest.main()
