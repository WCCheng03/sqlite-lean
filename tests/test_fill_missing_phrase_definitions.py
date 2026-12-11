from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import scripts.fill_missing_phrase_definitions as filler


PLACEHOLDER = "\uff08\u6682\u65e0\u91ca\u4e49\uff09"


def create_pack(directory: Path, name: str, rows: list[tuple[str, str, str]]) -> Path:
    path = directory / name
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE source_words ("
            "id TEXT PRIMARY KEY, headword TEXT NOT NULL, "
            "definitions_json TEXT NOT NULL, questions_json TEXT NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO source_words VALUES (?, ?, ?, ?)",
            [
                (f"w{i}", headword, definitions, questions)
                for i, (headword, definitions, questions) in enumerate(rows)
            ],
        )
        connection.commit()
    finally:
        connection.close()
    return path


class FillMissingPhraseDefinitionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.data_dir = Path(self.temp_dir.name)

    def test_scan_missing_phrases_only_collects_whitespace_headwords_with_placeholder(self) -> None:
        create_pack(
            self.data_dir,
            "a.db",
            [
                ("make up", json.dumps([PLACEHOLDER], ensure_ascii=False), "[]"),
                ("make up", json.dumps([PLACEHOLDER], ensure_ascii=False), "[]"),
                ("word", json.dumps([PLACEHOLDER], ensure_ascii=False), "[]"),
                ("real phrase", json.dumps(["n.\u771f\u5b9e"], ensure_ascii=False), "[]"),
            ],
        )

        result = filler.scan_missing_phrases(self.data_dir)

        self.assertEqual(result, {"make up": 2})

    def test_scan_missing_phrases_can_include_single_word_entries(self) -> None:
        create_pack(
            self.data_dir,
            "all.db",
            [
                ("make up", json.dumps([PLACEHOLDER], ensure_ascii=False), "[]"),
                ("word", json.dumps([PLACEHOLDER], ensure_ascii=False), "[]"),
            ],
        )

        result = filler.scan_missing_phrases(self.data_dir, phrase_only=False)

        self.assertEqual(result, {"make up": 1, "word": 1})

    def test_build_batches_splits_by_byte_limit_without_splitting_phrases(self) -> None:
        phrases = ["a a", "bb bb", "ccc ccc"]

        batches = filler.build_batches(phrases, max_bytes=12, max_lines=2)

        self.assertEqual(batches, [["a a", "bb bb"], ["ccc ccc"]])

    def test_parse_translation_response_maps_each_source_line_to_translation(self) -> None:
        phrases = ["make up", "look up"]
        response = {
            "from": "en",
            "to": "zh",
            "trans_result": [
                {"src": "make up", "dst": "\u6784\u6210"},
                {"src": "look up", "dst": "\u67e5\u9605"},
            ],
        }

        result = filler.parse_translation_response(phrases, response)

        self.assertEqual(result, {"make up": "\u6784\u6210", "look up": "\u67e5\u9605"})

    def test_parse_translation_response_rejects_mismatched_result_count(self) -> None:
        response = {
            "trans_result": [{"src": "make up", "dst": "\u6784\u6210"}]
        }

        with self.assertRaises(ValueError):
            filler.parse_translation_response(["make up", "look up"], response)

    def test_parse_xfyun_response_returns_translation(self) -> None:
        response = {
            "code": 0,
            "message": "success",
            "sid": "ots-test",
            "data": {
                "result": {
                    "from": "en",
                    "to": "zh",
                    "trans_result": {
                        "dst": "\u6784\u6210",
                        "src": "make up",
                    },
                }
            },
        }

        self.assertEqual(filler.parse_xfyun_response(response), "\u6784\u6210")

    def test_parse_xfyun_response_rejects_nonzero_code(self) -> None:
        response = {"code": 10163, "message": "invalid app_id"}

        with self.assertRaises(ValueError):
            filler.parse_xfyun_response(response)

    def test_translate_phrases_xfyun_uses_cache_and_injected_requester(self) -> None:
        cache_path = self.data_dir / "xfyun-cache.json"
        requests: list[str] = []

        def fake_request(phrase: str, **kwargs: object) -> str:
            requests.append(phrase)
            return phrase + "-zh"

        result = filler.translate_phrases_xfyun(
            ["make up", "look up", "make up"],
            cache_path=cache_path,
            appid="app",
            apikey="key",
            apisecret="secret",
            qps=1000,
            request=fake_request,
        )

        self.assertEqual(result, {"make up": "make up-zh", "look up": "look up-zh"})
        self.assertEqual(requests, ["make up", "look up"])
        self.assertEqual(json.loads(cache_path.read_text(encoding="utf-8")), result)

    def test_rate_limiter_spaces_requests_at_the_configured_qps(self) -> None:
        clock_values = iter([0.0, 0.0, 0.05, 0.05, 0.1, 0.1])
        sleeps: list[float] = []
        limiter = filler.RateLimiter(
            10,
            clock=lambda: next(clock_values),
            sleep=sleeps.append,
        )

        for _ in range(3):
            limiter.acquire()

        self.assertEqual(sleeps, [0.05, 0.1])

    def test_parse_xygeng_response_returns_translation(self) -> None:
        response = {
            "code": 200,
            "data": {
                "text": "make up",
                "source": "en",
                "target": "zh",
                "result": "\u6784\u6210",
            },
            "error": None,
            "requestId": "id-1",
        }

        self.assertEqual(filler.parse_xygeng_response(response), "\u6784\u6210")

    def test_parse_xygeng_response_rejects_failed_code(self) -> None:
        response = {
            "code": "TICKET_AUTH_FAILED",
            "data": None,
            "error": None,
            "userMsg": "\u65e0\u6548ticket",
        }

        with self.assertRaises(ValueError):
            filler.parse_xygeng_response(response)

    def test_translate_phrases_xygeng_uses_cache_and_injected_requester(self) -> None:
        cache_path = self.data_dir / "cache.json"
        requests: list[str] = []

        def fake_request(phrase: str, **kwargs: object) -> str:
            requests.append(phrase)
            return phrase + "-zh"

        result = filler.translate_phrases_xygeng(
            ["a a", "b b", "a a"],
            cache_path=cache_path,
            qps=1000,
            request=fake_request,
        )

        self.assertEqual(result, {"a a": "a a-zh", "b b": "b b-zh"})
        self.assertEqual(requests, ["a a", "b b"])
        self.assertEqual(json.loads(cache_path.read_text(encoding="utf-8")), result)

    def test_apply_translations_updates_definitions_and_questions(self) -> None:
        questions = json.dumps(
            [
                {
                    "id": "q1",
                    "type": "choice",
                    "options": [PLACEHOLDER, "n.\u5176\u4ed6"],
                    "answers": [PLACEHOLDER],
                }
            ],
            ensure_ascii=False,
        )
        path = create_pack(
            self.data_dir,
            "b.db",
            [
                ("make up", json.dumps([PLACEHOLDER], ensure_ascii=False), questions),
                ("word", json.dumps([PLACEHOLDER], ensure_ascii=False), "[]"),
            ],
        )

        result = filler.apply_translations_to_database(
            path, {"make up": "\u6784\u6210"}, write=True
        )

        self.assertEqual(result.changed_rows, 1)
        connection = sqlite3.connect(path)
        try:
            rows = connection.execute(
                "SELECT definitions_json, questions_json FROM source_words ORDER BY id"
            ).fetchall()
        finally:
            connection.close()
        self.assertEqual(json.loads(rows[0][0]), ["\u6784\u6210"])
        self.assertEqual(
            json.loads(rows[0][1])[0]["options"],
            ["\u6784\u6210", "n.\u5176\u4ed6"],
        )
        self.assertEqual(json.loads(rows[0][1])[0]["answers"], ["\u6784\u6210"])
        self.assertEqual(json.loads(rows[1][0]), [PLACEHOLDER])

    def test_apply_translations_can_report_changes_without_writing(self) -> None:
        path = create_pack(
            self.data_dir,
            "c.db",
            [("make up", json.dumps([PLACEHOLDER], ensure_ascii=False), "[]")],
        )

        result = filler.apply_translations_to_database(
            path, {"make up": "\u6784\u6210"}, write=False
        )

        self.assertEqual(result.changed_rows, 1)
        connection = sqlite3.connect(path)
        try:
            raw = connection.execute("SELECT definitions_json FROM source_words").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(json.loads(raw), [PLACEHOLDER])

    def test_cli_dry_run_reports_missing_phrase_count(self) -> None:
        if not hasattr(filler, "main"):
            self.fail("main is missing")

        create_pack(
            self.data_dir,
            "d.db",
            [
                ("make up", json.dumps([PLACEHOLDER], ensure_ascii=False), "[]"),
                ("word", json.dumps([PLACEHOLDER], ensure_ascii=False), "[]"),
            ],
        )

        exit_code = filler.main(["--data", str(self.data_dir), "--dry-run"])

        self.assertEqual(exit_code, 0)


if __name__ == "__main__":
    unittest.main()
