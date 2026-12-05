"""Normalize definition arrays in lean SQLite databases."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.lean_sqlite import split_definition_text


@dataclass(frozen=True)
class NormalizationResult:
    changed_words: int
    scanned_words: int


def normalize_database(path: Path, *, write: bool = True) -> NormalizationResult:
    database_path = Path(path)
    connection = sqlite3.connect(database_path)
    changed_words = 0
    scanned_words = 0
    try:
        with connection:
            connection.execute("PRAGMA synchronous = OFF")
            connection.execute("PRAGMA temp_store = MEMORY")
            connection.execute("PRAGMA cache_size = -65536")
            rows = connection.execute(
                "SELECT id, definitions_json FROM source_words ORDER BY id"
            ).fetchall()
            updates: list[tuple[str, str]] = []
            for word_id, definitions_json in rows:
                scanned_words += 1
                try:
                    definitions = json.loads(definitions_json)
                except (TypeError, json.JSONDecodeError):
                    definitions = None
                if not isinstance(definitions, list) or any(
                    not isinstance(definition, str) or not definition.strip()
                    for definition in definitions
                ):
                    raise ValueError(
                        f"invalid definitions_json for source_words.id={word_id}"
                    )

                normalized: list[str] = []
                for definition in definitions:
                    for part in split_definition_text(definition):
                        if part not in normalized:
                            normalized.append(part)
                if normalized == definitions:
                    continue

                if not write:
                    changed_words += 1
                    continue

                updates.append(
                    (
                        json.dumps(
                            normalized,
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                        word_id,
                    )
                )
                changed_words += 1
            if updates:
                connection.executemany(
                    "UPDATE source_words SET definitions_json = ? WHERE id = ?",
                    updates,
                )
    finally:
        connection.close()

    return NormalizationResult(
        changed_words=changed_words,
        scanned_words=scanned_words,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Split concatenated parts of speech in definitions_json."
    )
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument(
        "--write",
        action="store_true",
        help="update database files; without this flag the command is a dry run",
    )
    arguments = parser.parse_args(argv)

    database_paths = sorted(Path(arguments.data).glob("*.db"))
    total_changed = 0
    total_scanned = 0
    for database_path in database_paths:
        result = normalize_database(database_path, write=arguments.write)
        total_changed += result.changed_words
        total_scanned += result.scanned_words
        print(
            f"{database_path.name}: {result.changed_words} of "
            f"{result.scanned_words} words changed"
        )

    mode = "updated" if arguments.write else "dry run"
    print(
        f"{mode}: {len(database_paths)} databases, {total_scanned} words scanned, "
        f"{total_changed} words changed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
