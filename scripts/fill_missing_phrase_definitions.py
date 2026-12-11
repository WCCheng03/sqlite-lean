"""Backfill missing definitions using a configurable translation API."""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import math
import os
import random
import shutil
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import format_datetime

try:
    import urllib3
except ImportError:  # pragma: no cover - urllib is the stdlib fallback
    urllib3 = None
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from hashlib import md5
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


PLACEHOLDER = "（暂无释义）"
DEFAULT_ENDPOINT = "http://api.fanyi.baidu.com/api/trans/vip/translate"
DEFAULT_XYGENG_ENDPOINT = "https://api.xygeng.cn/openapi/translate/v1"
DEFAULT_XFYUN_HOST = "ntrans.xfyun.cn"
DEFAULT_XFYUN_PATH = "/v2/ots"
_XFYUN_HTTP_POOL = (
    urllib3.PoolManager(num_pools=64, maxsize=64, block=False)
    if urllib3 is not None
    else None
)
_XYGENG_HTTP_POOL = (
    urllib3.PoolManager(num_pools=64, maxsize=64, block=False)
    if urllib3 is not None
    else None
)


@dataclass(frozen=True)
class DatabaseMissing:
    path: Path
    phrases: dict[str, int]


@dataclass(frozen=True)
class UpdateResult:
    changed_rows: int
    scanned_rows: int


def is_placeholder(value: str) -> bool:
    return "暂无释义" in value


def has_whitespace(value: str) -> bool:
    return any(character.isspace() for character in value)


def query_text(phrase: str) -> str:
    return phrase.strip().replace("\r", " ").replace("\n", " ")


def scan_databases(data_dir: Path, *, phrase_only: bool = True) -> list[DatabaseMissing]:
    result: list[DatabaseMissing] = []
    for path in sorted(Path(data_dir).glob("*.db")):
        uri = f"{path.resolve().as_uri()}?mode=ro"
        phrases: dict[str, int] = {}
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            rows = connection.execute(
                "SELECT headword, definitions_json FROM source_words"
            ).fetchall()
        for headword, definitions_json in rows:
            try:
                definitions = json.loads(definitions_json)
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(definitions, list):
                continue
            if not any(
                isinstance(definition, str) and is_placeholder(definition)
                for definition in definitions
            ):
                continue
            if phrase_only and not has_whitespace(headword):
                continue
            phrases[headword] = phrases.get(headword, 0) + 1
        if phrases:
            result.append(DatabaseMissing(path=path, phrases=phrases))
    return result


def scan_missing_phrases(
    data_dir: Path, *, phrase_only: bool = True
) -> dict[str, int]:
    result: dict[str, int] = {}
    for database in scan_databases(data_dir, phrase_only=phrase_only):
        for phrase, count in database.phrases.items():
            result[phrase] = result.get(phrase, 0) + count
    return result


def build_batches(
    phrases: Iterable[str], *, max_bytes: int = 6000, max_lines: int = 200
) -> list[list[str]]:
    batches: list[list[str]] = []
    current: list[str] = []
    current_bytes = 0

    for phrase in phrases:
        query = query_text(phrase)
        if not query:
            raise ValueError("phrase is empty after normalization")
        query_bytes = len(query.encode("utf-8"))
        if query_bytes > max_bytes:
            raise ValueError(f"phrase exceeds {max_bytes} bytes: {phrase!r}")
        extra_bytes = query_bytes + (1 if current else 0)
        if current and (len(current) >= max_lines or current_bytes + extra_bytes > max_bytes):
            batches.append(current)
            current = []
            current_bytes = 0
            extra_bytes = query_bytes
        current.append(phrase)
        current_bytes += extra_bytes

    if current:
        batches.append(current)
    return batches


def make_md5(value: str) -> str:
    return md5(value.encode("utf-8")).hexdigest()


def request_translation(
    batch: list[str],
    *,
    appid: str,
    appkey: str,
    endpoint: str,
    from_lang: str,
    to_lang: str,
    timeout: float,
    max_retries: int,
) -> dict[str, Any]:
    query = "\n".join(query_text(phrase) for phrase in batch)

    for attempt in range(max_retries + 1):
        payload: dict[str, str] = {
            "appid": appid,
            "q": query,
            "from": from_lang,
            "to": to_lang,
            "salt": str(random.randint(32768, 65536)),
        }
        payload["sign"] = make_md5(appid + query + payload["salt"] + appkey)
        request = urllib.request.Request(
            endpoint,
            data=urllib.parse.urlencode(payload).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
            if "error_code" in result:
                raise RuntimeError(
                    f"Baidu translation error {result['error_code']}: "
                    f"{result.get('error_msg', '')}"
                )
            return result
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            if attempt >= max_retries:
                raise RuntimeError(f"Baidu translation request failed: {error}") from error
            time.sleep(2**attempt)

    raise RuntimeError("unreachable")


def parse_translation_response(
    phrases: list[str], response: Mapping[str, Any]
) -> dict[str, str]:
    results = response.get("trans_result")
    if not isinstance(results, list) or len(results) != len(phrases):
        raise ValueError(
            "Baidu translation returned an unexpected number of results: "
            f"expected {len(phrases)}, got "
            f"{len(results) if isinstance(results, list) else 'unknown'}"
        )

    translations: dict[str, str] = {}
    for phrase, item in zip(phrases, results):
        if not isinstance(item, Mapping) or not isinstance(item.get("dst"), str):
            raise ValueError(f"Baidu translation returned an invalid result for {phrase!r}")
        translation = item["dst"].strip()
        if not translation or is_placeholder(translation):
            raise ValueError(f"Baidu translation returned no translation for {phrase!r}")
        translations[phrase] = translation
    return translations


def load_cache(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as source:
        value = json.load(source)
    if not isinstance(value, dict):
        raise ValueError(f"invalid translation cache: {path}")
    return {str(key): str(result) for key, result in value.items()}


def save_cache(path: Path, cache: Mapping[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as output:
        json.dump(cache, output, ensure_ascii=False, indent=2, sort_keys=True)
        output.write("\n")
    temporary.replace(path)


def translate_phrases_baidu(
    phrases: Iterable[str],
    *,
    appid: str,
    appkey: str,
    cache_path: Path,
    endpoint: str = DEFAULT_ENDPOINT,
    from_lang: str = "en",
    to_lang: str = "zh",
    max_bytes: int = 6000,
    delay: float = 1.0,
    timeout: float = 30.0,
    max_retries: int = 3,
) -> dict[str, str]:
    cache = load_cache(cache_path)
    todo = [phrase for phrase in phrases if phrase not in cache]
    batches = build_batches(todo, max_bytes=max_bytes)

    for index, batch in enumerate(batches, start=1):
        response = request_translation(
            batch,
            appid=appid,
            appkey=appkey,
            endpoint=endpoint,
            from_lang=from_lang,
            to_lang=to_lang,
            timeout=timeout,
            max_retries=max_retries,
        )
        cache.update(parse_translation_response(batch, response))
        save_cache(cache_path, cache)
        print(f"translated batch {index}/{len(batches)} ({len(batch)} phrases)")
        if index < len(batches) and delay > 0:
            time.sleep(delay)

    return cache




def _xygeng_retryable_errors() -> tuple[type[Exception], ...]:
    errors: tuple[type[Exception], ...] = (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
    )
    if urllib3 is not None:
        errors += (urllib3.exceptions.HTTPError,)
    return errors

def parse_xygeng_response(response: Mapping[str, Any]) -> str:
    if response.get("code") != 200:
        code = response.get("code")
        user_message = response.get("userMsg") or response.get("error") or ""
        raise ValueError(f"XY-API translation failed: {code} {user_message}".strip())
    data = response.get("data")
    if not isinstance(data, Mapping):
        raise ValueError("XY-API translation returned no data")
    result = data.get("result")
    if not isinstance(result, str):
        raise ValueError("XY-API translation returned no result")
    translation = result.strip()
    if not translation or is_placeholder(translation):
        raise ValueError("XY-API translation returned an empty result")
    return translation


def request_xygeng_translation(
    phrase: str,
    *,
    endpoint: str = DEFAULT_XYGENG_ENDPOINT,
    from_lang: str = "en",
    to_lang: str = "zh",
    timeout: float = 30.0,
    max_retries: int = 3,
) -> str:
    payload = {
        "text": query_text(phrase),
        "source": from_lang,
        "target": to_lang,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    for attempt in range(max_retries + 1):
        try:
            if urllib3 is not None:
                response = _XYGENG_HTTP_POOL.request(
                    "POST",
                    endpoint,
                    body=body,
                    headers=headers,
                    timeout=urllib3.Timeout(total=timeout),
                    retries=False,
                )
                result = json.loads(response.data.decode("utf-8"))
            else:
                request = urllib.request.Request(
                    endpoint,
                    data=body,
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    result = json.loads(response.read().decode("utf-8"))
            return parse_xygeng_response(result)
        except _xygeng_retryable_errors() as error:
            if attempt >= max_retries:
                raise RuntimeError(f"XY-API translation request failed: {error}") from error
            time.sleep(2**attempt)

    raise RuntimeError("unreachable")


def parse_xfyun_response(response: Mapping[str, Any]) -> str:
    if response.get("code") != 0:
        message = response.get("message") or ""
        raise ValueError(f"XFYUN translation failed: {response.get('code')} {message}".strip())
    try:
        result = response["data"]["result"]["trans_result"]
    except (KeyError, TypeError):
        raise ValueError("XFYUN translation returned no result") from None
    if not isinstance(result, Mapping) or not isinstance(result.get("dst"), str):
        raise ValueError("XFYUN translation returned an invalid result")
    translation = result["dst"].strip()
    if not translation or is_placeholder(translation):
        raise ValueError("XFYUN translation returned an empty result")
    return translation


def build_xfyun_body(
    text: str, appid: str, from_lang: str, to_lang: str
) -> bytes:
    payload = {
        "common": {"app_id": appid},
        "business": {"from": from_lang, "to": to_lang},
        "data": {
            "text": base64.b64encode(query_text(text).encode("utf-8")).decode("utf-8")
        },
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def build_xfyun_headers(
    body: bytes, *, host: str, apikey: str, apisecret: str
) -> dict[str, str]:
    date = format_datetime(datetime.now(timezone.utc), usegmt=True)
    digest = "SHA-256=" + base64.b64encode(hashlib.sha256(body).digest()).decode("utf-8")
    signature_text = (
        f"host: {host}\n"
        f"date: {date}\n"
        f"POST {DEFAULT_XFYUN_PATH} HTTP/1.1\n"
        f"digest: {digest}"
    )
    signature = base64.b64encode(
        hmac.new(
            apisecret.encode("utf-8"),
            signature_text.encode("utf-8"),
            digestmod=hashlib.sha256,
        ).digest()
    ).decode("utf-8")
    authorization = (
        f'api_key="{apikey}", algorithm="hmac-sha256", '
        f'headers="host date request-line digest", signature="{signature}"'
    )
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Host": host,
        "Date": date,
        "Digest": digest,
        "Authorization": authorization,
    }


def request_xfyun_translation(
    phrase: str,
    *,
    appid: str,
    apikey: str,
    apisecret: str,
    host: str = DEFAULT_XFYUN_HOST,
    from_lang: str = "en",
    to_lang: str = "zh",
    timeout: float = 30.0,
    max_retries: int = 3,
) -> str:
    body = build_xfyun_body(phrase, appid, from_lang, to_lang)
    url = f"https://{host}{DEFAULT_XFYUN_PATH}"
    for attempt in range(max_retries + 1):
        headers = build_xfyun_headers(
            body, host=host, apikey=apikey, apisecret=apisecret
        )
        try:
            if _XFYUN_HTTP_POOL is not None:
                response = _XFYUN_HTTP_POOL.request(
                    "POST",
                    url,
                    body=body,
                    headers=headers,
                    timeout=urllib3.Timeout(total=timeout),
                    retries=False,
                )
                result = json.loads(response.data.decode("utf-8"))
            else:
                request = urllib.request.Request(
                    url, data=body, headers=headers, method="POST"
                )
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    result = json.loads(response.read().decode("utf-8"))
            return parse_xfyun_response(result)
        except _retryable_errors() as error:
            if attempt >= max_retries:
                raise RuntimeError(f"XFYUN translation request failed: {error}") from error
            time.sleep(2**attempt)

    raise RuntimeError("unreachable")


def translate_phrases_xfyun(
    phrases: Iterable[str],
    *,
    cache_path: Path,
    appid: str,
    apikey: str,
    apisecret: str,
    host: str = DEFAULT_XFYUN_HOST,
    from_lang: str = "en",
    to_lang: str = "zh",
    qps: float = 10.0,
    timeout: float = 30.0,
    max_retries: int = 3,
    request: Callable[..., str] | None = None,
) -> dict[str, str]:
    cache = load_cache(cache_path)
    todo = list(dict.fromkeys(phrase for phrase in phrases if phrase not in cache))
    if not todo:
        return cache

    requester = request or request_xfyun_translation
    limiter = RateLimiter(qps)
    worker_count = min(len(todo), max(16, math.ceil(qps) * 4))
    completed = 0
    save_every = 100

    def translate_one(phrase: str) -> tuple[str, str]:
        limiter.acquire()
        return phrase, requester(
            phrase,
            appid=appid,
            apikey=apikey,
            apisecret=apisecret,
            host=host,
            from_lang=from_lang,
            to_lang=to_lang,
            timeout=timeout,
            max_retries=max_retries,
        )

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [executor.submit(translate_one, phrase) for phrase in todo]
        for future in as_completed(futures):
            phrase, translation = future.result()
            translation = translation.strip()
            if not translation or is_placeholder(translation):
                raise ValueError(f"XFYUN translation returned nothing for {phrase!r}")
            cache[phrase] = translation
            completed += 1
            if completed % save_every == 0 or completed == len(todo):
                save_cache(cache_path, cache)
                print(f"translated {completed}/{len(todo)} phrases")

    return cache


class RateLimiter:
    def __init__(
        self,
        qps: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if qps <= 0:
            raise ValueError("qps must be greater than zero")
        self.interval = 1.0 / qps
        self.clock = clock
        self.sleep = sleep
        self.lock = threading.Lock()
        self.next_available = 0.0

    def acquire(self) -> None:
        with self.lock:
            now = self.clock()
            start = max(now, self.next_available)
            self.next_available = start + self.interval
        delay = start - self.clock()
        if delay > 0:
            self.sleep(delay)


def translate_phrases_xygeng(
    phrases: Iterable[str],
    *,
    cache_path: Path,
    endpoint: str = DEFAULT_XYGENG_ENDPOINT,
    from_lang: str = "en",
    to_lang: str = "zh",
    qps: float = 10.0,
    timeout: float = 30.0,
    max_retries: int = 3,
    request: Callable[..., str] | None = None,
) -> dict[str, str]:
    cache = load_cache(cache_path)
    todo = list(dict.fromkeys(phrase for phrase in phrases if phrase not in cache))
    if not todo:
        return cache

    requester = request or request_xygeng_translation
    limiter = RateLimiter(qps)
    worker_count = min(len(todo), max(16, math.ceil(qps) * 4))
    completed = 0
    save_every = 100

    def translate_one(phrase: str) -> tuple[str, str]:
        limiter.acquire()
        return phrase, requester(
            phrase,
            endpoint=endpoint,
            from_lang=from_lang,
            to_lang=to_lang,
            timeout=timeout,
            max_retries=max_retries,
        )

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [executor.submit(translate_one, phrase) for phrase in todo]
        for future in as_completed(futures):
            phrase, translation = future.result()
            translation = translation.strip()
            if not translation or is_placeholder(translation):
                raise ValueError(f"XY-API translation returned nothing for {phrase!r}")
            cache[phrase] = translation
            completed += 1
            if completed % save_every == 0 or completed == len(todo):
                save_cache(cache_path, cache)
                print(f"translated {completed}/{len(todo)} phrases")

    return cache


def translate_phrases(
    phrases: Iterable[str],
    *,
    provider: str,
    cache_path: Path,
    appid: str | None = None,
    appkey: str | None = None,
    xfyun_apikey: str | None = None,
    xfyun_apisecret: str | None = None,
    xfyun_host: str = DEFAULT_XFYUN_HOST,
    endpoint: str = DEFAULT_ENDPOINT,
    xygeng_endpoint: str = DEFAULT_XYGENG_ENDPOINT,
    from_lang: str = "en",
    to_lang: str = "zh",
    max_bytes: int = 6000,
    delay: float = 1.0,
    qps: float = 10.0,
    timeout: float = 30.0,
    max_retries: int = 3,
) -> dict[str, str]:
    if provider == "xfyun":
        if not appid or not xfyun_apikey or not xfyun_apisecret:
            raise ValueError("XFYUN translation requires appid, apikey and apisecret")
        return translate_phrases_xfyun(
            phrases,
            cache_path=cache_path,
            appid=appid,
            apikey=xfyun_apikey,
            apisecret=xfyun_apisecret,
            host=xfyun_host,
            from_lang=from_lang,
            to_lang=to_lang,
            qps=qps,
            timeout=timeout,
            max_retries=max_retries,
        )
    if provider == "xygeng":
        return translate_phrases_xygeng(
            phrases,
            cache_path=cache_path,
            endpoint=xygeng_endpoint,
            from_lang=from_lang,
            to_lang=to_lang,
            qps=qps,
            timeout=timeout,
            max_retries=max_retries,
        )
    if provider == "baidu":
        if not appid or not appkey:
            raise ValueError("Baidu translation requires appid and appkey")
        return translate_phrases_baidu(
            phrases,
            appid=appid,
            appkey=appkey,
            cache_path=cache_path,
            endpoint=endpoint,
            from_lang=from_lang,
            to_lang=to_lang,
            max_bytes=max_bytes,
            delay=delay,
            timeout=timeout,
            max_retries=max_retries,
        )
    raise ValueError(f"unknown translation provider: {provider}")

def replace_placeholder(value: Any, translation: str) -> Any:
    if isinstance(value, str):
        return value.replace("（暂无释义）", translation).replace("暂无释义", translation)
    if isinstance(value, list):
        return [replace_placeholder(item, translation) for item in value]
    if isinstance(value, dict):
        return {key: replace_placeholder(item, translation) for key, item in value.items()}
    return value


def apply_translations_to_database(
    path: Path, translations: Mapping[str, str], *, write: bool = True
) -> UpdateResult:
    updates: list[tuple[str, str, str]] = []
    changed_rows = 0
    scanned_rows = 0

    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute(
            "SELECT id, headword, definitions_json, questions_json FROM source_words"
        ).fetchall()
        for word_id, headword, definitions_json, questions_json in rows:
            scanned_rows += 1
            translation = translations.get(headword)
            if translation is None:
                continue
            try:
                definitions = json.loads(definitions_json)
                questions = json.loads(questions_json)
            except (TypeError, json.JSONDecodeError) as error:
                raise ValueError(f"invalid JSON in source_words.id={word_id}") from error
            if not isinstance(definitions, list) or not isinstance(questions, list):
                raise ValueError(f"invalid JSON arrays in source_words.id={word_id}")

            new_definitions = [
                translation if isinstance(definition, str) and is_placeholder(definition) else definition
                for definition in definitions
            ]
            if new_definitions == definitions:
                continue
            new_definitions_json = json.dumps(
                new_definitions, ensure_ascii=False, separators=(",", ":")
            )
            new_questions_json = json.dumps(
                replace_placeholder(questions, translation),
                ensure_ascii=False,
                separators=(",", ":"),
            )
            changed_rows += 1
            if write:
                updates.append((new_definitions_json, new_questions_json, word_id))

        if updates:
            connection.executemany(
                "UPDATE source_words SET definitions_json = ?, questions_json = ? WHERE id = ?",
                updates,
            )
            connection.commit()

    return UpdateResult(changed_rows=changed_rows, scanned_rows=scanned_rows)


def backup_database(path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    destination = backup_dir / path.name
    shutil.copy2(path, destination)
    return destination


def main(argv: list[str] | None = None) -> int:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Backfill placeholder definitions using XFYUN, XY-API or Baidu translation."
    )
    parser.add_argument("--data", type=Path, default=project_root / "data")
    parser.add_argument(
        "--cache",
        type=Path,
        default=project_root / "data" / "translation_cache.json",
    )
    parser.add_argument(
        "--appid",
        default=os.environ.get("XFYUN_APPID")
        or os.environ.get("BAIDU_TRANSLATE_APPID"),
    )
    parser.add_argument(
        "--appkey", default=os.environ.get("BAIDU_TRANSLATE_APPKEY")
    )
    parser.add_argument("--apikey", default=os.environ.get("XFYUN_APIKEY"))
    parser.add_argument(
        "--apisecret", default=os.environ.get("XFYUN_APISECRET")
    )
    parser.add_argument(
        "--provider",
        choices=("xfyun", "xygeng", "baidu"),
        default="xfyun",
    )
    parser.add_argument("--xfyun-host", default=DEFAULT_XFYUN_HOST)
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--xygeng-endpoint", default=DEFAULT_XYGENG_ENDPOINT)
    parser.add_argument("--from-lang", default="en")
    parser.add_argument("--to-lang", default="zh")
    parser.add_argument("--max-bytes", type=int, default=6000)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--qps", type=float, default=10.0)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--max-retries", type=int, default=3)
    parser.add_argument(
        "--all-missing",
        action="store_true",
        help="include single-word entries as well as phrases",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-backup", action="store_true")
    parser.add_argument("--no-refresh-catalog", action="store_true")
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=project_root
        / "backups"
        / datetime.now().strftime("%Y%m%d-%H%M%S"),
    )
    arguments = parser.parse_args(argv)

    databases = scan_databases(arguments.data, phrase_only=not arguments.all_missing)
    all_phrases = sorted(
        {phrase for database in databases for phrase in database.phrases}
    )
    affected_rows = sum(
        sum(database.phrases.values()) for database in databases
    )
    print(
        f"found {len(all_phrases)} unique entries in {affected_rows} rows "
        f"across {len(databases)} databases"
    )
    if arguments.dry_run:
        print("dry run: no translation request or database update was made")
        return 0

    if arguments.provider == "xfyun" and (
        not arguments.appid or not arguments.apikey or not arguments.apisecret
    ):
        parser.error(
            "set XFYUN_APPID, XFYUN_APIKEY and XFYUN_APISECRET, "
            "or pass --appid, --apikey and --apisecret"
        )

    if arguments.provider == "baidu" and (
        not arguments.appid or not arguments.appkey
    ):
        parser.error(
            "set BAIDU_TRANSLATE_APPID and BAIDU_TRANSLATE_APPKEY, "
            "or pass --appid and --appkey"
        )

    translations = translate_phrases(
        all_phrases,
        provider=arguments.provider,
        appid=arguments.appid,
        appkey=arguments.appkey,
        xfyun_apikey=arguments.apikey,
        xfyun_apisecret=arguments.apisecret,
        xfyun_host=arguments.xfyun_host,
        cache_path=arguments.cache,
        endpoint=arguments.endpoint,
        xygeng_endpoint=arguments.xygeng_endpoint,
        from_lang=arguments.from_lang,
        to_lang=arguments.to_lang,
        max_bytes=arguments.max_bytes,
        delay=arguments.delay,
        qps=arguments.qps,
        timeout=arguments.timeout,
        max_retries=arguments.max_retries,
    )

    total_changed = 0
    for database in databases:
        if not arguments.no_backup:
            backup_database(database.path, arguments.backup_dir)
        result = apply_translations_to_database(
            database.path, translations, write=True
        )
        total_changed += result.changed_rows
        print(f"{database.path.name}: {result.changed_rows} rows updated")

    print(f"updated {total_changed} rows across {len(databases)} databases")

    if not arguments.no_refresh_catalog:
        from scripts.generate_catalog import write_catalog

        write_catalog(
            arguments.data,
            project_root,
            project_root / "LICENSE-DICTIONARYDATA",
        )
        print("refreshed catalog.json, catalog.dev.json and provenance.json")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
