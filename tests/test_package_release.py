from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.package_release import build_archives, write_sha256sums


class PackageReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.temp_path = Path(self.temp_dir.name)
        self.data_dir = self.temp_path / "data"
        self.dist_dir = self.temp_path / "dist"
        self.catalog_path = self.temp_path / "catalog.json"

    def test_build_archives_writes_manifest(self) -> None:
        self._write_data_file("alpha.db", b"alpha database")
        self._write_data_file("beta.db", b"beta database")
        alpha_entry = self._catalog_entry("alpha.db", "primary")
        beta_entry = self._catalog_entry("beta.db", "cet4_cet6")
        self._write_catalog([alpha_entry, beta_entry])

        archive_paths = build_archives(self.data_dir, self.catalog_path, self.dist_dir)

        self.assertEqual(
            [path.name for path in archive_paths],
            [
                "sqlite-lean-1.0.0-cet4_cet6.zip",
                "sqlite-lean-1.0.0-primary.zip",
            ],
        )
        for category, entry in (("primary", alpha_entry), ("cet4_cet6", beta_entry)):
            archive_path = self.dist_dir / f"sqlite-lean-1.0.0-{category}.zip"
            with zipfile.ZipFile(archive_path) as archive:
                self.assertEqual(
                    archive.namelist(),
                    [entry["file"], f"{category}-manifest.json"],
                )
                manifest = json.loads(
                    archive.read(f"{category}-manifest.json").decode("utf-8")
                )
            self.assertEqual(manifest["category"], category)
            self.assertEqual(manifest["release_version"], "1.0.0")
            self.assertEqual(manifest["packs"], [entry])

    def test_build_archives_fails_for_pending_pack(self) -> None:
        self._write_data_file("cleared.db", b"cleared database")
        self._write_data_file("pending.db", b"pending database")
        cleared_entry = self._catalog_entry("cleared.db", "other")
        pending_entry = {
            **self._catalog_entry("pending.db", "other"),
            "rights_status": "pending",
        }
        self._write_catalog([cleared_entry, pending_entry])

        with self.assertRaisesRegex(ValueError, r"pending entry with rights_status"):
            build_archives(self.data_dir, self.catalog_path, self.dist_dir)

        self.assertFalse(self.dist_dir.exists())

    def test_build_archives_rejects_non_plain_basename_file(self) -> None:
        self._write_data_file("alpha.db", b"alpha database")
        entry = self._catalog_entry("alpha.db", "other")
        self._write_catalog([{**entry, "file": "../alpha.db"}])

        with self.assertRaisesRegex(ValueError, r"plain basename"):
            build_archives(self.data_dir, self.catalog_path, self.dist_dir)

    def test_write_sha256sums_matches_files(self) -> None:
        first_path = self.temp_path / "first.bin"
        second_path = self.temp_path / "second.bin"
        first_path.write_bytes(b"first file payload")
        second_path.write_bytes(b"second file payload")
        output_path = self.temp_path / "SHA256SUMS.txt"

        write_sha256sums([first_path, second_path], output_path)

        lines = output_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        for path, line in zip((first_path, second_path), lines):
            expected_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(line, f"{expected_hash}  {path.name}")

    def _write_data_file(self, name: str, payload: bytes) -> None:
        self.data_dir.mkdir(exist_ok=True)
        (self.data_dir / name).write_bytes(payload)

    def _catalog_entry(self, file_name: str, category: str) -> dict:
        return {
            "file": file_name,
            "title": Path(file_name).stem,
            "category": category,
            "sha256": "0" * 64,
            "rights_status": "cleared",
        }

    def _write_catalog(self, packs: list[dict]) -> None:
        catalog = {
            "schema_version": 1,
            "release_version": "1.0.0",
            "generated_at": "2026-11-23T00:00:00Z",
            "packs": packs,
        }
        self.catalog_path.write_text(
            json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8"
        )


if __name__ == "__main__":
    unittest.main()
