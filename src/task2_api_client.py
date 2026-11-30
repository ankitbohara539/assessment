"""Part 2: Fetch posts from a public REST API and turn them into documents."""

from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

DEFAULT_URL = "https://jsonplaceholder.typicode.com/posts"
DEFAULT_LIMIT = 5
DEFAULT_TIMEOUT = 10  # seconds
URL_ENV_VAR = "POSTS_API_URL"

DEFAULT_RETRIES = 2
DEFAULT_BACKOFF_FACTOR = 0.5  # sleeps 0s, 1s, 2s, ... between attempts
MAX_RETRIES = 5
RETRY_AFTER_MAX = 10  # seconds; urllib3's default cap is 6 hours
RETRY_STATUS_CODES = frozenset({429, 500, 502, 503, 504})  # temporary errors only

REQUIRED_POST_FIELDS = ("id", "title", "body")

# Mock posts in the API's shape, so the fallback uses the same transform.
_MOCK_POSTS: tuple[dict[str, Any], ...] = (
    {
        "id": 1,
        "title": "Fallback document: service unavailable",
        "body": "The posts API could not be reached.\nThis is placeholder content.",
    },
    {
        "id": 2,
        "title": "Fallback document: try again later",
        "body": "Live data will be used automatically\nonce the API is reachable again.",
    },
)


class APIResponseError(Exception):
    """Raised when the API returns invalid JSON or an unexpected structure."""


@dataclass(frozen=True)
class FetchResult:
    """The result of a fetch attempt, whether live or fallback."""

    documents: list[dict[str, Any]]
    is_fallback: bool = False
    error: str | None = None


def transform_post(post: Any) -> dict[str, Any]:
    """Validate a single post and transform it into a document."""
    if not isinstance(post, Mapping):
        raise APIResponseError(f"Expected each post to be an object, got {type(post).__name__}")

    missing = [field for field in REQUIRED_POST_FIELDS if field not in post]
    if missing:
        raise APIResponseError(f"Post is missing required field(s): {', '.join(missing)}")

    post_id, title, body = post["id"], post["title"], post["body"]
    if isinstance(post_id, bool) or not isinstance(post_id, int):
        raise APIResponseError(f"Post id must be an integer, got {post_id!r}")
    if not isinstance(title, str) or not isinstance(body, str):
        raise APIResponseError(f"Post {post_id} has a non-string title or body")

    return {
        "doc_id": post_id,
        "title": title.strip(),
        "content": body.replace("\n", " ").strip(),
        "word_count": len(body.split()),
    }


def transform_posts(payload: Any, limit: int = DEFAULT_LIMIT) -> list[dict[str, Any]]:
    """Validate the API payload and transform its first ``limit`` posts."""
    if not isinstance(payload, list):
        raise APIResponseError(f"Expected a JSON list of posts, got {type(payload).__name__}")
    return [transform_post(post) for post in payload[:limit]]


def get_fallback_documents() -> list[dict[str, Any]]:
    """Return two mock documents (a fresh list on every call)."""
    return [transform_post(post) for post in _MOCK_POSTS]


def _validate_arguments(url: Any, limit: Any, timeout: Any,
                        retries: Any, backoff_factor: Any) -> None:
    """Raise ValueError for caller bugs (these are not network failures)."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("url must be a non-empty string")
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"url must start with http:// or https://, got {url!r}")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError(f"limit must be a positive integer, got {limit!r}")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError(f"timeout must be a positive number of seconds, got {timeout!r}")
    if (isinstance(retries, bool) or not isinstance(retries, int)
            or not 0 <= retries <= MAX_RETRIES):
        raise ValueError(f"retries must be an integer from 0 to {MAX_RETRIES}, got {retries!r}")
    if (isinstance(backoff_factor, bool) or not isinstance(backoff_factor, (int, float))
            or backoff_factor < 0):
        raise ValueError(f"backoff_factor must be a non-negative number, got {backoff_factor!r}")


def build_session(retries: int = DEFAULT_RETRIES,
                  backoff_factor: float = DEFAULT_BACKOFF_FACTOR) -> requests.Session:
    """Return a requests Session with a bounded retry policy for GET."""
    retry_policy = Retry(
        total=retries,
        backoff_factor=backoff_factor,
        status_forcelist=RETRY_STATUS_CODES,
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,  # let raise_for_status() report the final status
        retry_after_max=RETRY_AFTER_MAX,
    )
    adapter = HTTPAdapter(max_retries=retry_policy)
    session = requests.Session()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _request_json(session: requests.Session, url: str, timeout: float) -> Any:
    """Perform a GET request and return the decoded JSON body."""
    response = session.get(url, timeout=timeout, headers={"Accept": "application/json"})
    response.raise_for_status()
    try:
        return response.json()
    except ValueError as exc:  # requests' JSONDecodeError subclasses ValueError
        raise APIResponseError(f"Response body is not valid JSON: {exc}") from exc


def fetch_posts_with_status(url: str = DEFAULT_URL,
                            limit: int = DEFAULT_LIMIT,
                            timeout: float = DEFAULT_TIMEOUT,
                            retries: int = DEFAULT_RETRIES,
                            backoff_factor: float = DEFAULT_BACKOFF_FACTOR) -> FetchResult:
    """Fetch posts and report whether live or fallback data was returned.

    Raises:
        ValueError: If the arguments are invalid.
    """
    _validate_arguments(url, limit, timeout, retries, backoff_factor)
    logger.info("Fetching up to %d posts from %s (timeout=%ss, retries=%d)",
                limit, url, timeout, retries)

    # Specific exceptions first: they all subclass RequestException.
    try:
        with build_session(retries, backoff_factor) as session:
            payload = _request_json(session, url, timeout)
        documents = transform_posts(payload, limit)
    except requests.exceptions.Timeout:
        error = f"Request to {url} timed out after {timeout}s"
    except requests.exceptions.ConnectionError as exc:
        error = f"Could not connect to {url}: {exc}"
    except requests.exceptions.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "unknown"
        error = f"HTTP error from {url} (status {status}): {exc}"
    except requests.exceptions.RequestException as exc:
        error = f"Request to {url} failed: {exc}"
    except APIResponseError as exc:
        error = f"Unexpected response from {url}: {exc}"
    else:
        logger.info("Fetched %d documents from the API", len(documents))
        return FetchResult(documents=documents)

    logger.error("%s", error)
    logger.warning("Using %d fallback documents instead of live data", len(_MOCK_POSTS))
    return FetchResult(documents=get_fallback_documents(), is_fallback=True, error=error)


def fetch_posts(url: str = DEFAULT_URL,
                limit: int = DEFAULT_LIMIT,
                timeout: float = DEFAULT_TIMEOUT,
                retries: int = DEFAULT_RETRIES,
                backoff_factor: float = DEFAULT_BACKOFF_FACTOR) -> list[dict[str, Any]]:
    """Fetch posts and return them as a list of documents (live or fallback)."""
    return fetch_posts_with_status(url=url, limit=limit, timeout=timeout,
                                   retries=retries,
                                   backoff_factor=backoff_factor).documents


def main() -> int:
    """Print documents as JSON on stdout; logs and source go to stderr."""
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    url = os.environ.get(URL_ENV_VAR) or DEFAULT_URL  # empty value -> default
    try:
        result = fetch_posts_with_status(url=url)
    except ValueError as exc:  # bad POSTS_API_URL, e.g. "ftp://..."
        logger.error("Invalid configuration: %s", exc)
        return 1
    source = f"FALLBACK data ({result.error})" if result.is_fallback else "live API"
    print(f"Source: {source}", file=sys.stderr)
    print(json.dumps(result.documents, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
