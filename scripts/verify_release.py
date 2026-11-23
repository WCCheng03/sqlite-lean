from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.lean_sqlite import LeanPackInfo, sha256_file, verify_lean_database


EXPECTED_COUNT = 558
EVIDENCE_ID = "EVID-DICTIONARYDATA-APACHE2-C71D239D"
SOURCE_LICENSE = "Apache-2.0"
EXPECTED_LICENSE_SHA256 = (
    "C71D239DF91726FC519C6EB72D318EC65820627232B2F796219E87DCF35D0AB4"
)


@dataclass(frozen=True)
class VerificationReport:
    ok: bool
    errors: list[str]


def verify_release(
    data_dir: Path,
    catalog_path: Path,
    books_path: Path | None = None,
    expected_count: int = EXPECTED_COUNT,
) -> VerificationReport:
    errors: list[str] = []
    data_path = Path(data_dir)
    catalog = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
    entries = catalog.get("packs", [])
    database_paths = sorted(data_path.glob("*.db"))

    if len(database_paths) != expected_count:
        errors.append(
            "database pack count mismatch: "
            f"expected {expected_count}, got {len(database_paths)}"
        )
    if len(entries) != expected_count:
        errors.append(
            "catalog pack count mismatch: "
            f"expected {expected_count}, got {len(entries)}"
        )

    verified_databases: dict[str, LeanPackInfo] = {}
    for database_path in database_paths:
        try:
            verified_databases[database_path.name] = verify_lean_database(database_path)
        except ValueError as error:
            errors.append(f"invalid database {database_path.name}: {error}")

    seen_files: dict[str, None] = {}
    for entry in entries:
        file_name = entry.get("file")
        if file_name in seen_files:
            errors.append(f"duplicate catalog file: {file_name}")
            continue
        seen_files[file_name] = None

        path = data_path / file_name
        if not path.is_file():
            errors.append(f"missing database file: {file_name}")
            continue

        expected_sha256 = entry.get("sha256")
        actual_sha256 = sha256_file(path)
        if expected_sha256 != actual_sha256:
            errors.append(
                f"sha256 mismatch for {file_name}: "
                f"expected {expected_sha256}, got {actual_sha256}"
            )

        if entry.get("rights_status") != "cleared":
            errors.append(
                f"rights_status is not cleared for {file_name}: "
                f"{entry.get('rights_status')!r}"
            )
        if entry.get("evidence") != EVIDENCE_ID:
            errors.append(
                f"unexpected evidence for {file_name}: {entry.get('evidence')!r}"
            )
        if entry.get("source_license") != SOURCE_LICENSE:
            errors.append(
                f"unexpected source_license for {file_name}: "
                f"expected {SOURCE_LICENSE}, got {entry.get('source_license')!r}"
            )
        if entry.get("source_license_sha256") != EXPECTED_LICENSE_SHA256:
            errors.append(
                f"unexpected source_license_sha256 for {file_name}: "
                f"{entry.get('source_license_sha256')!r}"
            )
        info = verified_databases.get(file_name)
        if info is not None:
            if entry.get("title") != info.title:
                errors.append(
                    f"title mismatch for {file_name}: "
                    f"expected {info.title!r}, got {entry.get('title')!r}"
                )
            if entry.get("source_kind") != info.source_kind:
                errors.append(
                    f"source_kind mismatch for {file_name}: "
                    f"expected {info.source_kind!r}, got "
                    f"{entry.get('source_kind')!r}"
                )
            if info.source_kind != "dictionary-data":
                errors.append(
                    f"source_kind is not dictionary-data for {file_name}: "
                    f"{info.source_kind!r}"
                )
            if entry.get("source_dataset") != "DictionaryData":
                errors.append(
                    f"unexpected source_dataset for {file_name}: "
                    f"{entry.get('source_dataset')!r}"
                )

    if books_path is not None:
        book_titles = _read_book_titles(books_path)
        for entry in entries:
            title = entry.get("title")
            if title not in book_titles:
                errors.append(f"catalog title not found in book.csv: {title}")

    return VerificationReport(ok=not errors, errors=errors)


def _read_book_titles(books_path: Path) -> set[str]:
    with Path(books_path).open(
        "r", encoding="utf-8-sig", newline=""
    ) as books_file:
        reader = csv.DictReader(books_file, delimiter=">")
        return {
            row["bk_name"]
            for row in reader
            if row.get("bk_name") is not None
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify the sqlite-lean release catalog."
    )
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--books", type=Path)
    parser.add_argument("--expected-count", type=int, default=EXPECTED_COUNT)
    arguments = parser.parse_args(argv)

    report = verify_release(
        arguments.data,
        arguments.catalog,
        books_path=arguments.books,
        expected_count=arguments.expected_count,
    )
    if report.ok:
        print(f"OK: {arguments.expected_count} packs verified")
        return 0

    for error in report.errors:
        print(error)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
