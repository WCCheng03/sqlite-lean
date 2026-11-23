from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from scripts.lean_sqlite import LeanPackInfo, sha256_file, verify_lean_database


SCHEMA_VERSION = 1
RELEASE_VERSION = "1.0.0"

EXPECTED_LICENSE_SHA256 = (
    "C71D239DF91726FC519C6EB72D318EC65820627232B2F796219E87DCF35D0AB4"
)
EVIDENCE_ID = "EVID-DICTIONARYDATA-APACHE2-C71D239D"
LICENSE_URL = "https://www.apache.org/licenses/LICENSE-2.0"

CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "primary",
        (
            "小学",
            "一年级",
            "二年级",
            "三年级起点",
            "四年级",
            "五年级",
            "六年级",
            "1A",
            "1B",
            "2A",
            "2B",
        ),
    ),
    ("middle_school", ("初中", "中考", "七年级", "八年级", "九年级")),
    ("high_school", ("高中", "高考", "高一", "高二", "高三")),
    ("cet4_cet6", ("四级", "六级", "CET")),
    ("graduate_exam", ("考研", "研究生", "MBA")),
    (
        "overseas_exam",
        ("GRE", "GMAT", "托福", "雅思", "TOEFL", "TOEIC", "SAT", "ACT", "BEC"),
    ),
    ("english_major", ("专四", "专八", "英语专业")),
)


def categorize(title: str) -> str:
    for category, keywords in CATEGORY_RULES:
        for keyword in keywords:
            if keyword in title:
                return category
    return "other"


def parse_description(description: str) -> tuple[str | None, str | None]:
    match = re.match(
        r"^来源：DictionaryData（.*）。，(?P<publisher>.*)，(?P<publication>.*)$",
        description,
    )
    if not match:
        return (None, None)
    return (match.group("publisher"), match.group("publication"))


def build_catalog(data_dir: Path, license_path: Path) -> tuple[dict, dict]:
    actual_license_sha256 = sha256_file(license_path)
    if actual_license_sha256.upper() != EXPECTED_LICENSE_SHA256:
        raise ValueError(
            "unexpected upstream LICENSE SHA-256: "
            f"expected {EXPECTED_LICENSE_SHA256}, got {actual_license_sha256}"
        )

    database_paths = sorted(Path(data_dir).glob("*.db"))
    packs = [verify_lean_database(path) for path in database_paths]
    packs.sort(key=lambda pack: pack.file_name)

    catalog_packs = [_catalog_pack(pack) for pack in packs]
    generated_at = _generated_at()
    catalog = {
        "schema_version": SCHEMA_VERSION,
        "release_version": RELEASE_VERSION,
        "generated_at": generated_at,
        "packs": catalog_packs,
    }
    provenance = {
        "schema_version": SCHEMA_VERSION,
        "evidence": EVIDENCE_ID,
        "source_dataset": "DictionaryData",
        "source_license": "Apache-2.0",
        "source_license_sha256": EXPECTED_LICENSE_SHA256,
        "source_license_file": license_path.name,
        "license_url": LICENSE_URL,
        "source_url": None,
        "pack_count": len(catalog_packs),
        "generated_at": generated_at,
    }
    return catalog, provenance


def write_catalog(data_dir: Path, output_dir: Path, license_path: Path) -> None:
    catalog, provenance = build_catalog(data_dir, license_path)
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    _write_json(output_path / "catalog.json", catalog)
    _write_json(output_path / "catalog.dev.json", catalog)
    _write_json(output_path / "provenance.json", provenance)


def _catalog_pack(pack: LeanPackInfo) -> dict:
    publisher, publication = parse_description(pack.description)
    return {
        "file": pack.file_name,
        "title": pack.title,
        "attribution": "DictionaryData",
        "description": pack.description,
        "language_code": pack.language_code,
        "category": categorize(pack.title),
        "word_count": pack.word_count,
        "question_count": pack.question_count,
        "size_bytes": pack.size_bytes,
        "sha256": pack.sha256,
        "publisher": publisher or None,
        "publication": publication or None,
        "rights_status": "cleared",
        "source_kind": pack.source_kind,
        "source_file_name": pack.source_file_name,
        "source_sha256": pack.source_sha256 or None,
        "source_dataset": "DictionaryData",
        "source_license": "Apache-2.0",
        "source_license_sha256": EXPECTED_LICENSE_SHA256,
        "evidence": EVIDENCE_ID,
        "license_url": LICENSE_URL,
        "source_url": None,
    }


def _generated_at() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def _write_json(path: Path, value: dict) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as output:
        json.dump(value, output, ensure_ascii=False, indent=2)
        output.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the lean SQLite catalog.")
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--license", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args()
    write_catalog(arguments.data, arguments.out, arguments.license)


if __name__ == "__main__":
    main()
