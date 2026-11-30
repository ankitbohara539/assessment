# Implementation Notes

A walkthrough of *what* was built and *why*, written so that every design
decision can be explained in an interview.

---

## 1. Purpose of each file

| File | Purpose |
|---|---|
| `data/support_tickets.json` | Raw, intentionally messy input for Part 1 (duplicates, nulls, blanks, HTML). |
| `data/cleaned_tickets.json` | Output of Part 1: valid, de-duplicated tickets plus a `tokens` list. Regenerated on each run. |
| `src/__init__.py` | Marks `src` as a package so `python -m src.task1_nlp_cleaner` and `from src.... import` work. |
| `src/task1_nlp_cleaner.py` | Part 1: cleaning, text preprocessing, analysis and JSON I/O. |
| `src/task2_api_client.py` | Part 2: HTTP fetch, validation, transformation and fallback. |
| `tests/__init__.py` | Makes `tests` a package. With pytest's default import mode this places the project root on `sys.path`, so `from src...` imports resolve. |
| `tests/test_nlp_cleaner.py` | Unit and end-to-end tests for Part 1. |
| `tests/test_api_client.py` | Mocked tests for Part 2. No real network calls. |
| `ANSWERS.md` | Part 3 written answers: prompt engineering, chunking, prompt injection. |
| `README.md` | Setup, run instructions, assumptions and limitations. |
| `requirements.txt` | Third-party dependencies only (runtime and dev sections). |
| `.gitignore` | Keeps virtualenvs, caches, secrets and IDE files out of Git. |

---

## 2. Purpose of each function

### `src/task1_nlp_cleaner.py`

| Function | What it does | Why it exists |
|---|---|---|
| `strip_html(text)` | Replaces tags with spaces, decodes entities (`&amp;` → `&`) and collapses whitespace. | Shared by `clean_tickets` and `preprocess_text`, so the logic is written once (DRY). |
| `simple_stem(token)` | Removes one suffix (`ing`, `ed`, `es`, `s`) if at least 3 characters remain. | Optional, dependency-free stemming. Its limitations are documented in the docstring. |
| `clean_tickets(tickets)` | Validates each record, cleans `query` and keeps the first valid occurrence of each `ticket_id`. | Required function. Returns new dicts and never mutates input. |
| `preprocess_text(text, stem=False)` | Lowercases, strips HTML, removes punctuation, splits into tokens and drops stop words. | Required function. A pure function, which makes it easy to test. |
| `add_tokens(tickets)` | Returns copies of the tickets with a `tokens` field added. | Keeps "build the output record" separate from "analyse". |
| `analyze_tickets(tickets, top_n=5, verbose=True)` | Counts categories and keywords with `Counter` and prints the top 5. | Required function. Returns a dict so results can be tested and reused, not just printed. |
| `load_tickets(path)` / `save_tickets(tickets, path)` | JSON in and out with UTF-8 and `indent=2`. | Isolates file I/O from the logic, so the logic can be tested without files. |
| `_is_hashable(value)` | Checks whether a value can go into a `set`. | A `ticket_id` like `["a"]` would crash `seen_ids.add()`. The leading `_` marks it as private. |
| `_print_summary(...)` | Prints the human-readable report. | Keeps `main` short. |
| `main(input_path, output_path)` | Orchestrates load → clean → tokenise → analyse → save, and returns an exit code. | Paths are parameters, so tests can run the full pipeline against `tmp_path`. |

### `src/task2_api_client.py`

| Function / class | What it does | Why it exists |
|---|---|---|
| `APIResponseError` | Custom exception for "the server answered, but with garbage". | Separates *bad data* from *network failure* and makes `except` blocks precise. |
| `transform_post(post)` | Validates one post and maps it to `{doc_id, title, content, word_count}`. | Required separate transformation logic. Pure and offline-testable. |
| `transform_posts(payload, limit)` | Checks that the payload is a list and transforms the first `limit` posts. | Validates the response *structure* in one place. |
| `get_fallback_documents()` | Builds 2 mock docs by passing raw mock posts through `transform_post`. | The fallback is guaranteed to use the same schema, and each call returns a fresh list (no shared mutable state). |
| `_validate_arguments(url, limit, timeout, retries, backoff_factor)` | Raises `ValueError` for bad arguments, including `retries` outside 0–`MAX_RETRIES`. | Fails fast on programmer errors instead of hiding them behind the fallback. The hard cap enforces "no excessive retries". |
| `build_session(retries, backoff_factor)` | Returns a `requests.Session` with an `HTTPAdapter` whose urllib3 `Retry` policy retries GET only, on connection errors, timeouts and 429/5xx, with exponential backoff. `Retry-After` is capped at 10s. | Exercise 4. Retries live in the transport layer, so the error handling in `fetch_posts_with_status` did not change. |
| `_request_json(session, url, timeout)` | `session.get` → `raise_for_status()` → `.json()`, converting JSON errors into `APIResponseError`. | Keeps the I/O in one small function. |
| `FetchResult` | Frozen dataclass with `documents`, `is_fallback` and `error`. | Lets callers tell live data from mock data (Exercise 2). Named fields are clearer than a tuple, and new fields can be added without breaking callers. |
| `fetch_posts_with_status(url, limit, timeout)` | Validates, logs, requests and transforms. On any failure, it logs and returns a `FetchResult` with `is_fallback=True` and the reason. | Holds all the fetch and error-handling logic. |
| `fetch_posts(url, limit, timeout)` | One-line wrapper that returns `fetch_posts_with_status(...).documents`. | The required function. Its original contract (returns a list) is unchanged, so existing callers and tests did not need editing. |
| `main()` | Reads `POSTS_API_URL` (optional), fetches, prints the source to stderr and the JSON to stdout. | A configurable URL without hardcoding. Keeping stdout pure JSON means it can be redirected to a file. |

---

## 3. Data flow

### Part 1

```
support_tickets.json
      │  load_tickets()          → list[Any]       (must be a JSON list)
      ▼
clean_tickets()                  → list[dict]      (valid, de-duplicated, HTML-free query)
      │
      ▼
add_tokens()  ──uses──► preprocess_text()  → each dict gains "tokens"
      │
      ├──► analyze_tickets()     → {total_tickets, category_counts, keyword_counts, top_keywords}
      │                            (+ prints top 5)
      ▼
save_tickets()                   → cleaned_tickets.json
```

The order of checks inside `clean_tickets` for each record:

```
not a dict? ─► skip
missing / unhashable ticket_id? ─► skip
query not a string (None, 123, ...)? ─► skip
strip_html(query) == ""? ─► skip      (covers "", "   ", "<p> </p>")
ticket_id already accepted? ─► skip   (so the first VALID occurrence wins)
otherwise ─► append {**ticket, "query": cleaned}
```

### Part 2

```
fetch_posts(url, limit, timeout)            → returns result.documents
   │
fetch_posts_with_status(url, limit, timeout)
   │ _validate_arguments ──(bad args)──► raise ValueError
   │ log "Fetching..."
   │ with build_session(retries, backoff_factor) as session:
   │   _request_json(session, ...)
   │     session.get(timeout=...)  ──► urllib3 retries 429/5xx, connect errors and
   │                                   timeouts up to `retries` times, then:
   │                               ──► Timeout / ConnectionError / other RequestException
   │     raise_for_status()        ──► HTTPError (4xx/5xx)
   │     response.json()           ──► APIResponseError ("not valid JSON")
   │ transform_posts               ──► APIResponseError (not a list / bad post)
   │
   ├── success ─► FetchResult(documents, is_fallback=False, error=None)
   └── any handled error ─► log ERROR + WARNING
                            ─► FetchResult(get_fallback_documents(), is_fallback=True, error=reason)
```

---

## 4. Why these libraries

- **`requests`:** the de-facto standard HTTP client, with a clear exception
  hierarchy (`Timeout`, `ConnectionError`, `HTTPError` under
  `RequestException`) that maps directly onto the error-handling requirements.
  `urllib.request` would work but is more verbose.
- **`urllib3.util.retry.Retry`:** the retry engine `requests` itself uses
  underneath. Configuring it is less code and less risk than a hand-written
  `for attempt in range(...)` loop, and it already handles backoff,
  `Retry-After` and per-method rules. Because we import it directly, `urllib3`
  is listed in `requirements.txt`. The pin is `>=2.8`, the verified version,
  which supports `retry_after_max`.
- **`re` (regex) for HTML:** enough for simple tags in support text, and adds
  no dependency. `BeautifulSoup` is more robust and would be the production
  choice (see the README limitations).
- **`html.unescape`:** a standard-library way to turn `&amp;` and `&lt;` back
  into characters.
- **`collections.Counter`:** purpose-built for frequency counting, and
  `.most_common(n)` gives the top keywords directly.
- **`pathlib.Path`:** paths that work on any operating system, built from
  `__file__`, so the scripts work no matter which directory they are launched
  from.
- **`logging`** instead of `print` for diagnostics: it has levels
  (INFO/WARNING/ERROR), timestamps, and can be configured or silenced by the
  caller. `print` is used only for the user-facing report.
- **`pytest` + `unittest.mock`:** concise tests, fixtures (`tmp_path`,
  `capsys`, `caplog`) and parametrisation. `patch` replaces
  `requests.Session.get` so the tests run offline.
- **`http.server` (tests only):** a throwaway local server for the retry
  tests. It needs no extra dependency (such as `responses` or `pytest-httpserver`).
- **No NLTK / spaCy:** they would need a download (stop-word corpora) and add
  weight for a task a 135-word set handles fine.

---

## 5. Error-handling decisions

1. **Specific exceptions before general ones.** In `fetch_posts`, `Timeout`
   and `ConnectionError` are caught before `RequestException` (their parent).
   Python uses the *first* matching `except`, so the general one must come last.
   Note that `ConnectTimeout` inherits from *both* `ConnectionError` and
   `Timeout`, and because `Timeout` is listed first it is reported as a timeout.
2. **Invalid JSON is converted at the source.** In requests ≥ 2.27,
   `response.json()` raises `requests.exceptions.JSONDecodeError`, which
   inherits from *both* `ValueError` and `RequestException`. If it were not
   caught inside `_request_json`, it would fall into the generic
   `RequestException` branch and be logged as "request failed". We proved this
   by deleting the wrapper: the invalid-JSON test failed.
3. **`raise ... from exc`** keeps the original traceback (exception chaining),
   which helps debugging.
4. **Fail fast vs. degrade gracefully.**
   - *Bad arguments* (`limit=0`, `url=""`) are bugs, so we raise `ValueError`.
   - *Network or data failures* are expected in production, so we log and
     return the fallback.
5. **Never swallow silently.** Every handled error is logged at ERROR, and
   using the fallback is logged at WARNING. Skipped ticket records are logged
   (WARNING for malformed records, DEBUG for normal filtering like empty
   queries, so a run on messy data isn't flooded with output).
6. **`try / except / else`.** The success `return` sits in `else`, so it only
   runs when no exception happened, and the `try` block stays small.
7. **Exit codes.** `main()` returns `0` or `1`, and `raise SystemExit(main())`
   passes that to the shell. A missing input file in Part 1 returns `1` with a
   clear log message instead of a traceback.
8. **Timeouts are mandatory.** By default `requests` has *no* timeout and can
   hang forever.
9. **Bounded retries (Exercise 4).** Up to 2 retries by default, hard maximum 5:
   - **GET only.** GET is *idempotent*: repeating it has no side effect.
     Retrying a POST could, for example, charge a customer twice.
   - **Only errors that might be temporary:** connection errors, timeouts,
     429 and 5xx. A 404 or 400 will fail the same way every time, so it is not
     retried (tested: the server sees exactly 1 hit).
   - **Exponential backoff** (0s, 1s, 2s, …) gives a struggling server room to
     recover instead of hammering it.
   - **`Retry-After` capped at 10s.** urllib3's default cap is 6 hours, so a
     misbehaving server could otherwise freeze the client.
   - **`raise_on_status=False`.** When retries run out on a 503, urllib3
     returns the last response instead of raising `RetryError`. Our
     `raise_for_status()` then raises `HTTPError` and the log says "status 503".
     With the default (`True`), the same failure is reported as a vague
     "Request failed … too many 503 error responses". A mutation test proved
     this.
   - **Cost:** the worst-case wait grows to about `(retries + 1) × timeout +
     backoff` (≈ 31s with the defaults).

---

## 6. Python concepts demonstrated

- **Type hints** (`list[dict[str, Any]]`, `str | None`) with
  `from __future__ import annotations`.
- **Docstrings** (Google style: Args / Returns / Raises).
- **Immutability habits:** `frozenset` for stop words, a `tuple` for mock posts,
  `{**ticket, "query": ...}` to copy instead of mutate.
- **Sets** for O(1) membership checks (`seen_ids`, `STOP_WORDS`).
- **Precompiled regex** (`re.compile`) at module level.
- **List comprehensions** for transformation and filtering.
- **Custom exceptions** and **exception chaining** (`raise ... from`).
- **Context managers** (`with path.open(...)`) so files are always closed.
- **`if __name__ == "__main__":`** so the module can be both imported and run.
- **Dependency injection for testability:** `main(input_path, output_path)`
  accepts paths, and `fetch_posts` accepts `url`, `limit` and `timeout`.
- **Mocking:** `patch("src.task2_api_client.requests.Session.get")`. You patch
  where the name is *looked up*, not where it is defined. When Exercise 4
  switched the code from `requests.get` to `session.get`, the old mocks stopped
  intercepting anything (called 0 times), and the tests tried real network
  calls. Running the suite with sockets blocked exposed this immediately.
- **Mocks vs. a local server:** a mock replaces the whole call, including
  urllib3's retry loop, so retry behaviour is tested against a real HTTP
  server on `127.0.0.1`, counting how many requests it received.
- **pytest features:** `parametrize`, `tmp_path`, `capsys`, `caplog`,
  `pytest.raises`.

---

## 7. Edge cases handled

| Edge case | Behaviour |
|---|---|
| Duplicate `ticket_id` | First valid occurrence kept. |
| First duplicate invalid, later one valid | The later valid one is kept. |
| `query` is `None`, missing, a number, `""`, `"   "` or `"<p> </p>"` | Record removed. |
| Record is not a dict / `ticket_id` missing or unhashable | Skipped with a WARNING. |
| `tickets` is `None`, a string or a single dict | `TypeError` (a caller bug). |
| HTML entities (`&amp;`) | Decoded to `&`. |
| Adjacent tags (`<p>a</p><p>b</p>`) | `"a b"`, not `"ab"`. |
| Plain-text angle brackets (`price < 100 and > 50`) | Kept. A tag must start with a letter, so this isn't mistaken for one. |
| `POSTS_API_URL` invalid (`ftp://...`) / empty | Exit code 1 with "Invalid configuration" / default URL used. |
| Contractions (`can't`) | Becomes `cant` and is removed as a stop word. |
| Accented letters (`café`) | Kept (`\w` is Unicode-aware); saved unescaped (`ensure_ascii=False`). |
| Missing category | Counted as `"Uncategorized"`. |
| Empty dataset | Zero counts, "(no keywords found)". No crash. |
| Input file missing or invalid JSON | Exit code 1 with a logged error. |
| API timeout, refused connection, 4xx/5xx, HTML instead of JSON | Fallback. |
| API returns a dict, `null`, or a post missing fields | Fallback. |
| API returns fewer posts than `limit` | Returns what exists. |
| `limit=True` | Rejected (`bool` is a subclass of `int` in Python!). |
| API returns 503 then recovers | Retried transparently. Live data returned. |
| API returns 404 | Not retried. Fallback after 1 attempt. |
| Server sends `Retry-After: 99999` | Wait capped at 10s per retry. |
| `retries=100` | Rejected (`MAX_RETRIES = 5`). |

---

## 8. Improvements for a production system

- **HTML / NLP:** BeautifulSoup or `bleach`; spaCy lemmatisation;
  domain-specific stop words (e.g. "hi", "thanks").
- **HTTP:** reuse one long-lived `requests.Session` for connection pooling
  (currently one per call), add backoff jitter, add a circuit breaker, and
  cache the last good response instead of serving static mocks.
- **Observability:** structured JSON logs, request IDs, and metrics for
  fallback rate and latency.
- **Contracts:** `pydantic` models for tickets and documents. Return a result
  object (`documents`, `is_fallback`, `error`) so callers can tell live data
  from mock data.
- **Config:** environment variables or settings files (`pydantic-settings`),
  and an `argparse` CLI.
- **Quality gates:** `ruff`, `mypy --strict`, `pytest --cov`, pre-commit hooks,
  and a GitHub Actions CI workflow.
- **Scale:** stream large JSON files (`ijson`), process in batches, and store
  results in a database instead of a single JSON file.

---

## 9. Verification log (what was actually run)

All results below were produced in this environment (Windows 11, Python 3.13.1,
requests 2.34.2, pytest 9.2.0).

| Check | Command | Result |
|---|---|---|
| Part 1 as module | `python -m src.task1_nlp_cleaner` | 14 loaded, 6 removed, 8 kept, exit 0 |
| Part 1 as script | `python src/task1_nlp_cleaner.py` | exit 0 |
| Output JSON | inspected `data/cleaned_tickets.json` | 8 records, original fields + `tokens`, UTF-8, indent 2 |
| Part 2 live | `python -m src.task2_api_client` | 5 real documents |
| Part 2, connection refused | `POSTS_API_URL=http://127.0.0.1:9/posts` | ERROR logged, 2 fallback docs, exit 0 |
| Part 2, HTTP 404 | `POSTS_API_URL=.../does-not-exist` | "status 404" logged, fallback |
| Part 2, wrong structure | `POSTS_API_URL=.../posts/1` (dict) | "Expected a JSON list" logged, fallback |
| Test suite | `python -m pytest -v` | 83 passed (95 after Exercise 2) |
| Offline guarantee | pytest run with `socket.connect` patched to raise | 83 passed |
| Exercise 2 backward compatibility | original 83 tests run unedited after the refactor | 83 passed |
| Exercise 2 tests catch bugs | fallback path changed to `is_fallback=False` | 7 failed (code then restored) |
| Exercise 2 CLI | live run with stdout redirected; unreachable URL | stdout is valid JSON; `Source: live API` / `Source: FALLBACK data (...)` on stderr |
| Exercise 4 stale-mock check | old `requests.get` mocks, sockets blocked | mock "called 0 times" (exposed real network use) |
| Exercise 4 test suite | `python -m pytest`, also with sockets blocked | 113 passed |
| Exercise 4 tests catch bugs | `raise_on_status=True` / no `status_forcelist` / all methods / ignore `retries` | 3 / 5 / 2 / 5 failed (code then restored) |
| Exercise 4 CLI | live run; `POSTS_API_URL=http://127.0.0.1:9/posts` | live OK; 2 urllib3 "Retrying" warnings, then fallback after 7.8s |
| Code review: bugs found | `strip_html("price < 100 and > 50")`; `POSTS_API_URL=ftp://...` | regex deleted "< 100 and >"; CLI crashed with a traceback. Both fixed and tested. |
| Code review: final suite | `python -m pytest`, only 127.0.0.1 allowed | 105 passed (duplicate tests merged, 3 bug tests + 1 coverage test added) |
| Code review: coverage | `coverage run --branch` (installed temporarily) | 98%; unrun lines are the `__main__` entry points |
| Tests catch bugs | dedup check disabled / JSON wrapper removed | 2 failed / 1 failed (code then restored) |
| README commands | PowerShell activation + all run commands; Git Bash variant | all worked |

---

## 10. Requirements checklist

| Requirement | Location | Verification | Status |
|---|---|---|---|
| Project structure | repo root | `ls` | ✅ |
| `clean_tickets`: dedup by `ticket_id`, keep first | `clean_tickets` | `test_removes_duplicates_and_keeps_first_occurrence` | ✅ |
| Remove `None` query | `clean_tickets` | `test_removes_none_query` | ✅ |
| Remove empty / whitespace query | `clean_tickets` | `test_removes_empty_whitespace_or_html_only_queries` | ✅ |
| Remove HTML tags | `strip_html` | `test_removes_html_tags_and_decodes_entities`, `test_strip_html_keeps_plain_text_angle_brackets` | ✅ |
| Strip whitespace | `strip_html` | `test_strips_leading_and_trailing_whitespace` | ✅ |
| Preserve metadata | `clean_tickets` | `test_preserves_other_metadata` | ✅ |
| Malformed fields handled safely | `clean_tickets` | `test_skips_malformed_records` | ✅ |
| Input not mutated | `clean_tickets`, `add_tokens` | `test_does_not_mutate_input`, `test_add_tokens_adds_field_without_mutating` | ✅ |
| `preprocess_text`: lowercase, HTML, punctuation, tokenise, stop words | `preprocess_text` | `TestPreprocessText` (11 tests) | ✅ |
| Optional stemming + limitations documented | `simple_stem` docstring, README | `test_simple_stem`, `test_optional_stemming` | ✅ |
| `analyze_tickets`: category counts, `Counter`, print top 5, return results | `analyze_tickets` | `TestAnalyzeTickets` | ✅ |
| `cleaned_tickets.json` with `tokens`, UTF-8, indent | `save_tickets`, `main` | manual inspection + `test_main_end_to_end` | ✅ |
| `main()` + `__main__` guard (Part 1) | bottom of file | ran both invocation styles | ✅ |
| `fetch_posts(url, limit=5, timeout=10)` with GET + timeout + log | `fetch_posts`, `_request_json` | `test_returns_first_five_transformed_posts` (asserts timeout) | ✅ |
| `raise_for_status`, JSON parse, list validation | `_request_json`, `transform_posts` | HTTP / JSON / structure tests | ✅ |
| Transform schema (`doc_id`, title strip, content newline → space, word count from body) | `transform_post` | `test_transform_post_schema_and_values` + live run | ✅ |
| Handle Timeout / ConnectionError / HTTPError / RequestException | `fetch_posts_with_status` | `test_failure_returns_flagged_fallback_and_logs_reason[timeout / connection-error / http-error / other-request-error]` + live failure runs | ✅ |
| Invalid JSON / unexpected structure | `_request_json`, `transform_posts` | `test_failure_returns_flagged_fallback_and_logs_reason[invalid-json / unexpected-structure]`, `test_other_unexpected_structures_fall_back` | ✅ |
| 2 fallback docs, same schema, testable | `get_fallback_documents` | `TestFallbackAndValidation` | ✅ |
| Separate transform function, configurable URL, arg validation, no excessive retries, no secrets | `transform_post(s)`, `POSTS_API_URL`, `_validate_arguments`, `build_session` (≤ 5 retries) | tests + code review + local-server retry tests | ✅ |
| `main()` prints docs (Part 2) | `main` | live run + `TestMain` (incl. invalid config → exit 1) | ✅ |
| ANSWERS.md: Scenarios A, B, C (~100–200 words each) | `ANSWERS.md` | word count script: 170 / 197 / ~233 (C slightly over; covers 5 sub-points) | ✅ (C marginally long) |
| Tests offline with mocks | `tests/` | socket-blocked run | ✅ |
| README sections + exact commands | `README.md` | commands executed (PowerShell + Git Bash) | ✅ (macOS/Linux commands not run here) |
| `requirements.txt`: third-party only, runtime/dev separated | `requirements.txt` | inspection | ✅ |
| `.gitignore` | `.gitignore` | `git status` shows `.venv`, caches excluded | ✅ |
| Git initialised, nothing pushed | `.git/` | `git status` | ✅ (no commits made; see the recommended commits in the final report) |
