from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path


EXPECTED_USER_VERSION: int = 17
MAX_DATABASE_BYTES = 64 * 1024 * 1024
EXPECTED_TABLES: tuple[str, str] = ("learning_packs", "source_words")
REQUIRED_INDEXES: dict[str, tuple[str, tuple[str, ...]]] = {
    "learning_packs_language": (
        "learning_packs",
        ("language_code", "updated_at"),
    ),
    "source_words_pack_sort": (
        "source_words",
        ("pack_id", "sort_index"),
    ),
}
REQUIRED_COLUMNS: dict[str, set[str]] = {
    "learning_packs": {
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
    },
    "source_words": {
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
    },
}

_PART_OF_SPEECH_MARKER = re.compile(
    r"(?<![A-Za-z(])(?:(?i:modalv|adj|adv|prep|conj|pron|pro|num|art|int|vbl|vt|vi|n|v|rt)\.|a\.)"
)


@dataclass(frozen=True)
class LeanPackInfo:
    file_name: str
    title: str
    description: str
    language_code: str
    source_kind: str
    source_file_name: str
    source_sha256: str
    word_count: int
    question_count: int
    size_bytes: int
    sha256: str


def split_definition_text(source: str) -> list[str]:
    """Splits concatenated dictionary definitions at part-of-speech markers."""
    matches = list(_PART_OF_SPEECH_MARKER.finditer(source))
    if len(matches) < 2:
        return [source] if source else []

    runs: list[list[re.Match[str]]] = [[matches[0]]]
    for match in matches[1:]:
        if match.start() == runs[-1][-1].end():
            runs[-1].append(match)
        else:
            runs.append([match])

    entries: list[str] = []
    first_start = runs[0][0].start()
    if first_start > 0:
        prefix = source[:first_start].strip().rstrip(";").rstrip()
        if prefix:
            entries.append(prefix)

    for index, run in enumerate(runs):
        next_start = runs[index + 1][0].start() if index + 1 < len(runs) else len(source)
        content = source[run[-1].end() : next_start].strip().rstrip(";").rstrip()
        for marker in run:
            entry = f"{marker.group(0)}{content}".strip()
            if entry and entry not in entries:
                entries.append(entry)

    return entries or [source]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_lean_database(path: Path) -> LeanPackInfo:
    database_path = Path(path)
    size_bytes = database_path.stat().st_size
    if size_bytes >= MAX_DATABASE_BYTES:
        raise ValueError(
            f"database size exceeds limit: {MAX_DATABASE_BYTES} bytes; "
            f"got {size_bytes} bytes"
        )
    uri = f"{database_path.resolve().as_uri()}?mode=ro"

    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
            if integrity_rows != [("ok",)]:
                details = "; ".join(str(row[0]) for row in integrity_rows)
                raise ValueError(f"database integrity check failed: {details}")

            user_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if user_version != EXPECTED_USER_VERSION:
                raise ValueError(
                    "unsupported user_version: "
                    f"expected {EXPECTED_USER_VERSION}, got {user_version}"
                )

            actual_tables = {
                row[0]
                for row in connection.execute(
                    """
                    SELECT name
                    FROM sqlite_master
                    WHERE type = 'table'
                      AND name NOT LIKE 'sqlite_%'
                    """
                )
            }
            expected_tables = set(EXPECTED_TABLES)
            if actual_tables != expected_tables:
                missing = sorted(expected_tables - actual_tables)
                extra = sorted(actual_tables - expected_tables)
                raise ValueError(
                    f"unexpected user tables: missing {missing}, extra {extra}"
                )

            for table_name in EXPECTED_TABLES:
                actual_columns = {
                    row[1]
                    for row in connection.execute(
                        f'PRAGMA table_info("{table_name}")'
                    )
                }
                missing_columns = sorted(
                    REQUIRED_COLUMNS[table_name] - actual_columns
                )
                if missing_columns:
                    raise ValueError(
                        f"missing required columns for {table_name}: {missing_columns}"
                    )

            for index_name, (
                table_name,
                expected_columns,
            ) in REQUIRED_INDEXES.items():
                index_names = {
                    row[1]
                    for row in connection.execute(f'PRAGMA index_list("{table_name}")')
                }
                if index_name not in index_names:
                    raise ValueError(
                        f"missing required index {index_name} on {table_name}: "
                        f"expected columns ({', '.join(expected_columns)})"
                    )
                actual_columns = tuple(
                    row[2]
                    for row in connection.execute(f'PRAGMA index_info("{index_name}")')
                )
                if actual_columns != expected_columns:
                    raise ValueError(
                        f"invalid required index {index_name} on {table_name}: "
                        f"expected columns ({', '.join(expected_columns)}), "
                        f"got ({', '.join(actual_columns)})"
                    )

            pack_rows = connection.execute(
                """
                SELECT
                    title,
                    description,
                    language_code,
                    source_kind,
                    source_file_name,
                    source_sha256
                FROM learning_packs
                """
            ).fetchmany(2)
            if len(pack_rows) != 1:
                raise ValueError("learning_packs must contain exactly one row")
            pack_row = pack_rows[0]

            (
                title,
                description,
                language_code,
                source_kind,
                source_file_name,
                source_sha256,
            ) = pack_row

            word_count = connection.execute(
                "SELECT COUNT(*) FROM source_words"
            ).fetchone()[0]
            question_count = 0
            for word_id, definitions_json, questions_json in connection.execute(
                "SELECT id, definitions_json, questions_json FROM source_words"
            ):
                definitions_message = (
                    f"invalid definitions_json for source_words.id={word_id}: "
                    "expected a JSON array of non-empty strings with at most one "
                    "part of speech per definition"
                )
                try:
                    definitions = json.loads(definitions_json)
                except (TypeError, json.JSONDecodeError):
                    raise ValueError(definitions_message) from None
                if (
                    not isinstance(definitions, list)
                    or not definitions
                    or any(
                        not isinstance(definition, str) or not definition.strip()
                        for definition in definitions
                    )
                ):
                    raise ValueError(definitions_message)
                for definition in definitions:
                    if len(split_definition_text(definition)) > 1:
                        raise ValueError(
                            f"invalid definitions_json for source_words.id={word_id}: "
                            "each definition must contain at most one part of speech"
                        )

                message = (
                    f"invalid questions_json for source_words.id={word_id}: "
                    "expected a JSON array"
                )
                try:
                    questions = json.loads(questions_json)
                except (TypeError, json.JSONDecodeError):
                    raise ValueError(message) from None
                if not isinstance(questions, list):
                    raise ValueError(message)
                question_count += len(questions)
    except sqlite3.DatabaseError as error:
        raise ValueError(f"invalid SQLite database: {error}") from error

    return LeanPackInfo(
        file_name=database_path.name,
        title=title,
        description=description,
        language_code=language_code,
        source_kind=source_kind,
        source_file_name=source_file_name,
        source_sha256=source_sha256,
        word_count=word_count,
        question_count=question_count,
        size_bytes=size_bytes,
        sha256=sha256_file(database_path),
    )
