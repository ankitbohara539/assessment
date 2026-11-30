"""Unit tests for src/task2_api_client.py.

Most tests mock ``requests.Session.get``. A mock replaces the whole call, so it
also skips urllib3's retry logic. ``TestRetriesAgainstLocalServer`` therefore
uses a throwaway HTTP server on 127.0.0.1 to exercise real retries. No test
ever contacts an external host.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock, patch

import pytest
import requests

from src.task2_api_client import (
    DEFAULT_URL,
    MAX_RETRIES,
    RETRY_AFTER_MAX,
    RETRY_STATUS_CODES,
    URL_ENV_VAR,
    APIResponseError,
    build_session,
    fetch_posts,
    fetch_posts_with_status,
    get_fallback_documents,
    main,
    transform_post,
    transform_posts,
)

# Patch where it is looked up: the client calls session.get.
REQUESTS_GET = "src.task2_api_client.requests.Session.get"

SAMPLE_POSTS = [
    {"userId": 1, "id": i, "title": f"  Title {i}  ",
     "body": f"line one of post {i}\nline two"}
    for i in range(1, 8)
]


def mock_response(json_data=None, status_code=200, json_error=None) -> MagicMock:
    """Build a fake ``requests.Response``."""
    response = MagicMock(spec=requests.Response)
    response.status_code = status_code
    if status_code >= 400:
        response.raise_for_status.side_effect = requests.exceptions.HTTPError(
            f"{status_code} Error", response=response)
    if json_error is not None:
        response.json.side_effect = json_error
    else:
        response.json.return_value = json_data
    return response


class TestTransform:
    def test_transform_post_schema_and_values(self):
        post = {"id": 7, "title": "  Hello  ", "body": "foo bar\nbaz qux\n"}
        assert transform_post(post) == {
            "doc_id": 7,
            "title": "Hello",
            "content": "foo bar baz qux",
            "word_count": 4,
        }

    def test_transform_posts_respects_limit(self):
        assert [d["doc_id"] for d in transform_posts(SAMPLE_POSTS, limit=3)] == [1, 2, 3]

    def test_transform_posts_rejects_non_list(self):
        with pytest.raises(APIResponseError):
            transform_posts({"id": 1, "title": "t", "body": "b"})

    @pytest.mark.parametrize("bad_post", [
        "not a dict",
        {"id": 1, "title": "missing body"},
        {"id": "1", "title": "t", "body": "b"},
        {"id": True, "title": "t", "body": "b"},
        {"id": 1, "title": None, "body": "b"},
    ])
    def test_transform_post_rejects_malformed_posts(self, bad_post):
        with pytest.raises(APIResponseError):
            transform_post(bad_post)


class TestFetchPostsSuccess:
    def test_returns_first_five_transformed_posts(self):
        with patch(REQUESTS_GET, return_value=mock_response(SAMPLE_POSTS)) as mock_get:
            documents = fetch_posts()

        mock_get.assert_called_once()
        args, kwargs = mock_get.call_args
        assert args[0] == DEFAULT_URL
        assert kwargs["timeout"] == 10

        assert len(documents) == 5
        assert documents[0] == {
            "doc_id": 1,
            "title": "Title 1",
            "content": "line one of post 1 line two",
            "word_count": 7,
        }

    def test_custom_url_limit_and_timeout(self):
        url = "https://example.test/posts"
        with patch(REQUESTS_GET, return_value=mock_response(SAMPLE_POSTS)) as mock_get:
            documents = fetch_posts(url=url, limit=2, timeout=3)
        assert mock_get.call_args.args[0] == url
        assert mock_get.call_args.kwargs["timeout"] == 3
        assert len(documents) == 2

    def test_fewer_posts_than_limit(self):
        with patch(REQUESTS_GET, return_value=mock_response(SAMPLE_POSTS[:2])):
            assert len(fetch_posts(limit=5)) == 2


class TestFetchPostsFallback:
    @pytest.mark.parametrize("patch_kwargs, expected_reason", [
        ({"side_effect": requests.exceptions.Timeout()}, "timed out after 10s"),
        ({"side_effect": requests.exceptions.ConnectionError("no route")},
         "Could not connect"),
        ({"side_effect": requests.exceptions.TooManyRedirects("loop")}, "failed: loop"),
        ({"return_value": mock_response(status_code=500)}, "status 500"),
        ({"return_value": mock_response(json_error=requests.exceptions.JSONDecodeError(
            "Expecting value", "<html>", 0))}, "not valid JSON"),
        ({"return_value": mock_response({"posts": []})}, "Expected a JSON list"),
    ], ids=["timeout", "connection-error", "other-request-error", "http-error",
            "invalid-json", "unexpected-structure"])
    def test_failure_returns_flagged_fallback_and_logs_reason(
            self, patch_kwargs, expected_reason, caplog):
        with patch(REQUESTS_GET, **patch_kwargs):
            result = fetch_posts_with_status()
        assert result.documents == get_fallback_documents()
        assert result.is_fallback is True
        assert expected_reason in result.error
        assert expected_reason in caplog.text          # logged, not swallowed
        assert "fallback" in caplog.text.lower()

    @pytest.mark.parametrize("payload", [
        None,                                # JSON null
        [{"id": 1, "title": "no body"}],     # item missing a field
        ["just a string"],                   # item not an object
    ])
    def test_other_unexpected_structures_fall_back(self, payload, caplog):
        with patch(REQUESTS_GET, return_value=mock_response(payload)):
            documents = fetch_posts()
        assert documents == get_fallback_documents()
        assert "Unexpected response" in caplog.text

    def test_success_is_flagged_as_live(self):
        with patch(REQUESTS_GET, return_value=mock_response(SAMPLE_POSTS)):
            result = fetch_posts_with_status()
            plain_documents = fetch_posts()
        assert result.is_fallback is False
        assert result.error is None
        assert result.documents == plain_documents  # wrapper returns the same data


class TestFallbackAndValidation:
    def test_fallback_has_two_documents_with_correct_schema(self):
        documents = get_fallback_documents()
        assert len(documents) == 2
        for document in documents:
            assert set(document) == {"doc_id", "title", "content", "word_count"}
            assert isinstance(document["doc_id"], int)
            assert "\n" not in document["content"]
            assert document["word_count"] == len(document["content"].split())

    def test_fallback_returns_independent_copies(self):
        first = get_fallback_documents()
        first[0]["title"] = "mutated"
        assert get_fallback_documents()[0]["title"] != "mutated"

    @pytest.mark.parametrize("kwargs", [
        {"url": ""}, {"url": None}, {"url": "ftp://example.com"},
        {"limit": 0}, {"limit": -1}, {"limit": "5"}, {"limit": True},
        {"timeout": 0}, {"timeout": -5}, {"timeout": "10"},
        {"retries": -1}, {"retries": MAX_RETRIES + 1}, {"retries": "2"},
        {"retries": True}, {"retries": 1.5},
        {"backoff_factor": -0.1}, {"backoff_factor": "fast"}, {"backoff_factor": True},
    ])
    def test_invalid_arguments_raise_without_network_call(self, kwargs):
        with patch(REQUESTS_GET) as mock_get, pytest.raises(ValueError):
            fetch_posts(**kwargs)
        mock_get.assert_not_called()


class TestMain:
    @pytest.fixture(autouse=True)
    def _default_url(self, monkeypatch):
        """Ignore any POSTS_API_URL set in the developer's shell."""
        monkeypatch.delenv(URL_ENV_VAR, raising=False)

    def test_live_run_prints_json_on_stdout_and_source_on_stderr(self, capsys):
        with patch(REQUESTS_GET, return_value=mock_response(SAMPLE_POSTS)):
            assert main() == 0
        out, err = capsys.readouterr()
        assert len(json.loads(out)) == 5          # stdout is pure JSON
        assert "Source: live API" in err

    def test_fallback_run_is_reported_on_stderr(self, capsys):
        with patch(REQUESTS_GET, side_effect=requests.exceptions.Timeout()):
            assert main() == 0
        out, err = capsys.readouterr()
        assert json.loads(out) == get_fallback_documents()
        assert "Source: FALLBACK data (Request to" in err

    def test_invalid_url_config_exits_with_error_not_traceback(self, monkeypatch, caplog):
        monkeypatch.setenv(URL_ENV_VAR, "ftp://example.com")
        with patch(REQUESTS_GET) as mock_get:
            assert main() == 1
        mock_get.assert_not_called()
        assert "Invalid configuration" in caplog.text

    def test_empty_url_config_uses_default(self, monkeypatch):
        monkeypatch.setenv(URL_ENV_VAR, "")
        with patch(REQUESTS_GET, return_value=mock_response(SAMPLE_POSTS)) as mock_get:
            assert main() == 0
        assert mock_get.call_args.args[0] == DEFAULT_URL


class TestBuildSession:
    @pytest.mark.parametrize("scheme", ["https://", "http://"])
    def test_retry_policy_is_mounted_for_both_schemes(self, scheme):
        with build_session(retries=3, backoff_factor=0.25) as session:
            policy = session.get_adapter(f"{scheme}example.test").max_retries
        assert policy.total == 3
        assert policy.backoff_factor == 0.25
        assert set(policy.status_forcelist) == set(RETRY_STATUS_CODES)
        assert set(policy.allowed_methods) == {"GET"}   # only idempotent GET
        assert policy.raise_on_status is False          # keep HTTPError + status
        assert policy.retry_after_max == RETRY_AFTER_MAX


class ScriptedServer:
    """A local HTTP server that answers with a scripted list of status codes.

    Once the script runs out it answers 200 with ``SAMPLE_POSTS``.
    """

    def __init__(self) -> None:
        self.script: list[int] = []
        self.hits = 0
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 (name required by http.server)
                server.hits += 1
                status = server.script.pop(0) if server.script else 200
                payload = SAMPLE_POSTS if status == 200 else {"error": status}
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # keep test output quiet
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)  # port 0 = any free port
        self.url = f"http://127.0.0.1:{self._httpd.server_port}/posts"
        # Default poll_interval (0.5s) would slow every teardown.
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        kwargs={"poll_interval": 0.01}, daemon=True)

    def __enter__(self) -> ScriptedServer:
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture
def server() -> Iterator[ScriptedServer]:
    with ScriptedServer() as scripted:
        yield scripted


class TestRetriesAgainstLocalServer:
    """Real HTTP + real urllib3 retries, but only to 127.0.0.1.

    ``backoff_factor=0`` keeps the tests fast (no sleeping between attempts).
    """

    def test_recovers_after_transient_errors(self, server):
        server.script = [503, 502]
        result = fetch_posts_with_status(server.url, retries=2, backoff_factor=0)
        assert result.is_fallback is False
        assert len(result.documents) == 5
        assert server.hits == 3                      # 2 failures + 1 success

    def test_falls_back_when_retries_are_exhausted(self, server):
        server.script = [503, 503, 503]
        result = fetch_posts_with_status(server.url, retries=2, backoff_factor=0)
        assert result.is_fallback is True
        assert "status 503" in result.error          # HTTPError, not RetryError
        assert server.hits == 3                      # 1 attempt + 2 retries, no more

    def test_rate_limit_429_is_retried(self, server):
        server.script = [429]
        result = fetch_posts_with_status(server.url, retries=1, backoff_factor=0)
        assert result.is_fallback is False
        assert server.hits == 2

    def test_client_error_is_not_retried(self, server):
        server.script = [404]
        result = fetch_posts_with_status(server.url, retries=2, backoff_factor=0)
        assert result.is_fallback is True
        assert "status 404" in result.error
        assert server.hits == 1                      # retrying a 404 never helps

    def test_zero_retries_means_a_single_attempt(self, server):
        server.script = [503]
        result = fetch_posts_with_status(server.url, retries=0, backoff_factor=0)
        assert result.is_fallback is True
        assert server.hits == 1
