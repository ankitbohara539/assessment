# Implementation Notes

What was built and why.

---

## 1. Purpose of each file

| File | Purpose |
|---|---|
| `data/support_tickets.json` | Raw, intentionally messy input for Part 1 (duplicates, nulls, blanks, HTML). |
| `data/cleaned_tickets.json` | Output of Part 1: valid, de-duplicated tickets plus a `tokens` list. |
| `src/__init__.py` | Makes `src` a package so `python -m src.task1_nlp_cleaner` works. |
| `src/task1_nlp_cleaner.py` | Part 1: cleaning, text preprocessing, analysis and JSON I/O. |
| `src/task2_api_client.py` | Part 2: HTTP fetch with retries, validation, transformation and fallback. |
| `tests/test_nlp_cleaner.py` | Unit and end-to-end tests for Part 1. |
| `tests/test_api_client.py` | Offline tests for Part 2 (mocks plus a local test server). |
| `ANSWERS.md` | Part 3: prompt engineering, chunking, prompt injection. |
| `README.md` | Setup, run instructions, assumptions and limitations. |
| `requirements.txt` | Third-party dependencies (runtime and dev sections). |
| `.gitignore` | Keeps virtualenvs, caches, secrets and IDE files out of Git. |

---

## 2. Purpose of each function

### `src/task1_nlp_cleaner.py`

| Function | What it does | Why |
|---|---|---|
| `strip_html(text)` | Replaces tags with spaces, decodes entities (`&amp;` → `&`), collapses whitespace. | Shared by `clean_tickets` and `preprocess_text`, so it is written once. |
| `simple_stem(token)` | Removes one suffix (`ing`, `ed`, `es`, `s`) if at least 3 characters remain. | Optional, dependency-free stemming (limitations in the README). |
| `clean_tickets(tickets)` | Validates each record, cleans `query`, keeps the first valid occurrence of each `ticket_id`. | Required. Returns new dicts and never mutates the input. |
| `preprocess_text(text, stem=False)` | Lowercase → strip HTML → remove punctuation → split → drop stop words. | Required. A pure function, easy to test. |
| `add_tokens(tickets)` | Returns copies of the tickets with a `tokens` field. | Keeps building the output separate from analysis. |
| `analyze_tickets(tickets, top_n=5, verbose=True)` | Counts categories and keywords with `Counter`, prints the top 5. | Required. Returns a dict so results can be tested, not just printed. |
| `load_tickets` / `save_tickets` | UTF-8 JSON in and out, `indent=2`. | Keeps file I/O away from the logic. |
| `_is_hashable(value)` | Checks a value can go into a `set`. | A `ticket_id` like `["a"]` would otherwise crash de-duplication. |
| `main(input_path, output_path)` | Load → clean → tokenise → analyse → save; returns an exit code. | Paths are parameters, so tests can run the whole pipeline. |

### `src/task2_api_client.py`

| Function / class | What it does | Why |
|---|---|---|
| `APIResponseError` | Raised for invalid JSON or an unexpected structure. | Separates *bad data* from *network failure*. |
| `FetchResult` | Frozen dataclass: `documents`, `is_fallback`, `error`. | Lets callers tell live data from mock data. |
| `transform_post(post)` | Validates one post and maps it to `{doc_id, title, content, word_count}`. | Required separate transform logic; testable offline. |
| `transform_posts(payload, limit)` | Checks the payload is a list, transforms the first `limit` posts. | Validates the response structure in one place. |
| `get_fallback_documents()` | Passes 2 mock posts through `transform_post`. | Fallback always has the same schema; a fresh list each call. |
| `_validate_arguments(...)` | Raises `ValueError` for bad `url`, `limit`, `timeout`, `retries`, `backoff_factor`. | Caller bugs fail loudly instead of hiding behind the fallback. |
| `build_session(retries, backoff_factor)` | `requests.Session` with a urllib3 `Retry` policy (GET only, 429/5xx, connection errors, timeouts). | Bounded retries handled by the transport layer. |
| `_request_json(session, url, timeout)` | GET → `raise_for_status()` → `.json()`; JSON errors become `APIResponseError`. | Keeps network I/O in one small function. |
| `fetch_posts_with_status(url, limit, timeout, retries, backoff_factor)` | Fetches and transforms; on any failure logs the reason and returns the fallback. | Holds all fetch and error-handling logic. |
| `fetch_posts(...)` | Returns `fetch_posts_with_status(...).documents`. | The required function; returns a plain list. |
| `main()` | Reads optional `POSTS_API_URL`, prints the source to stderr and JSON to stdout. | Configurable URL; stdout stays pure JSON. |

---

## 3. Data flow

### Part 1

```
support_tickets.json
      │  load_tickets()                      (must be a JSON list)
      ▼
clean_tickets()                              (valid, de-duplicated, HTML-free query)
      ▼
add_tokens() ──uses──► preprocess_text()     (each ticket gains "tokens")
      ├──► analyze_tickets()                 (counts + prints top 5)
      ▼
save_tickets() ──► cleaned_tickets.json
```

Checks inside `clean_tickets`, in order:

```
not a dict?                      ─► skip
missing / unhashable ticket_id?  ─► skip
query not a string?              ─► skip
strip_html(query) == ""?         ─► skip   (covers "", "   ", "<p> </p>")
ticket_id already kept?          ─► skip   (first VALID occurrence wins)
otherwise                        ─► keep a copy with the cleaned query
```

### Part 2

```
fetch_posts() ─► fetch_posts_with_status()
   │ _validate_arguments ──(bad args)──► ValueError
   │ session.get(timeout)   ──► urllib3 retries 429/5xx, connect errors, timeouts
   │ raise_for_status()     ──► HTTPError
   │ response.json()        ──► APIResponseError (not valid JSON)
   │ transform_posts()      ──► APIResponseError (not a list / bad post)
   │
   ├── success ─► FetchResult(documents, is_fallback=False)
   └── failure ─► log ERROR + WARNING ─► FetchResult(fallback, is_fallback=True, error)
```

---

## 4. Why these libraries

- **`requests`:** standard HTTP client with a clear exception hierarchy
  (`Timeout`, `ConnectionError`, `HTTPError` under `RequestException`).
- **`urllib3` `Retry`:** the retry engine `requests` uses internally. It already
  handles backoff, `Retry-After` and per-method rules, so no hand-written loop.
- **`re` + `html.unescape`:** enough for simple tags in support text, no extra
  dependency. `BeautifulSoup` would be the production choice.
- **`collections.Counter`:** built for frequency counts; `most_common(n)` gives
  the top keywords.
- **`pathlib`:** OS-independent paths built from `__file__`, so scripts work
  from any directory.
- **`logging`:** levels and timestamps for diagnostics; `print` only for the
  user-facing report.
- **`pytest` + `unittest.mock`:** fixtures, parametrisation and patching keep
  tests short and offline.
- **No NLTK / spaCy:** a 135-word stop-word set avoids a heavy dependency and a
  corpus download.

---

## 5. Error-handling decisions

1. **Specific before general.** `Timeout` and `ConnectionError` are caught
   before their parent `RequestException`, because Python uses the first
   matching `except`.
2. **Invalid JSON converted at the source.** `requests`' `JSONDecodeError` is
   also a `RequestException`, so without wrapping it in `_request_json` it
   would be reported as a generic "request failed".
3. **Fail fast vs. degrade gracefully.** Bad arguments are caller bugs →
   `ValueError`. Network or data failures are expected → log and fall back.
4. **Never fail silently.** Every handled error is logged at ERROR; using the
   fallback is logged at WARNING.
5. **`try / except / else`.** The success path runs only when no exception
   occurred, keeping the `try` block small.
6. **Exit codes.** `main()` returns 0 or 1 (missing input file, invalid
   `POSTS_API_URL`) instead of showing a traceback.
7. **Timeouts are mandatory.** `requests` has no default timeout and could hang
   forever.
8. **Bounded retries.** Default 2, hard maximum 5:
   - GET only (safe to repeat).
   - Only temporary errors (connection, timeout, 429, 5xx); a 404 is not retried.
   - Exponential backoff (0s, 1s, 2s…); `Retry-After` capped at 10s.
   - `raise_on_status=False`, so an exhausted 503 is still reported with its
     status code.
   - Worst-case wait ≈ `(retries + 1) × timeout + backoff` (≈ 31s by default).

---

## 6. Python concepts demonstrated

- Type hints (`list[dict[str, Any]]`, `str | None`) and docstrings.
- Immutability: `frozenset`, tuples, `{**ticket, ...}` copies, frozen dataclass.
- Sets for O(1) lookups (`seen_ids`, `STOP_WORDS`).
- Precompiled regex at module level.
- List comprehensions.
- Custom exceptions and exception chaining (`raise ... from exc`).
- Context managers (`with path.open(...)`, `with build_session() as session`).
- `if __name__ == "__main__":` so modules can be imported or run.
- Dependency injection for testability (paths and URL are parameters).
- Mocking where a name is *looked up*: `patch("src.task2_api_client.requests.Session.get")`.
- Retry behaviour tested against a real local HTTP server, because a mock
  would skip urllib3's retry logic.

---

## 7. Edge cases handled

| Edge case | Behaviour |
|---|---|
| Duplicate `ticket_id` | First valid occurrence kept. |
| `query` is `None`, missing, a number, `""`, `"   "` or `"<p> </p>"` | Record removed. |
| Record not a dict / `ticket_id` missing or unhashable | Skipped with a WARNING. |
| HTML entities (`&amp;`) / adjacent tags (`<p>a</p><p>b</p>`) | Decoded / `"a b"`, not `"ab"`. |
| Plain-text `<` and `>` (`price < 100 and > 50`) | Kept (a tag must start with a letter). |
| Accented letters (`café`) | Kept and saved unescaped. |
| Missing category / empty dataset | `"Uncategorized"` / zero counts, no crash. |
| Input file missing or invalid JSON | Exit code 1 with a logged error. |
| API timeout, refused connection, 4xx/5xx, HTML instead of JSON | Fallback. |
| API returns a dict, `null`, or a post missing fields | Fallback. |
| API returns 503 then recovers | Retried; live data returned. |
| `limit=True`, `retries=100` | Rejected (`bool` is a subclass of `int`; max 5 retries). |
| `POSTS_API_URL` invalid / empty | Exit code 1 / default URL used. |

---

## 8. Improvements for a production system

- **NLP:** BeautifulSoup for HTML, spaCy lemmatisation, domain stop words.
- **HTTP:** one long-lived `Session` for connection pooling, backoff jitter,
  a circuit breaker, caching the last good response.
- **Observability:** structured logs and metrics for fallback rate and latency.
- **Contracts and config:** `pydantic` models and settings, an `argparse` CLI.
- **Quality gates:** `ruff`, `mypy`, coverage and a CI workflow.
- **Scale:** stream large files and store results in a database.

---

## 9. Verification

Run on Windows 11, Python 3.13, requests 2.34, pytest 9.2.

| Check | Result |
|---|---|
| `python -m src.task1_nlp_cleaner` | 14 loaded, 6 removed, 8 kept, exit 0 |
| `python -m src.task2_api_client` | 5 live documents |
| Part 2 with unreachable / 404 / wrong-shape URL | Error logged, 2 fallback documents, exit 0 |
| `python -m pytest` (network blocked except 127.0.0.1) | 105 passed |
| Branch coverage | 98% (only the `__main__` lines are not run) |
| Mutation checks (dedup, JSON wrapper, retry settings disabled) | Tests failed as expected |

---

## 10. Requirements checklist

| Requirement | Where | Status |
|---|---|---|
| Project structure | repo root | ✅ |
| Dedup by `ticket_id`, keep first | `clean_tickets` | ✅ |
| Remove `None` / empty / whitespace queries | `clean_tickets` | ✅ |
| Remove HTML, strip whitespace | `strip_html` | ✅ |
| Preserve metadata, handle malformed records, don't mutate input | `clean_tickets` | ✅ |
| Lowercase, punctuation, tokenise, stop words, optional stemming | `preprocess_text`, `simple_stem` | ✅ |
| Category counts, `Counter`, print top 5, return results | `analyze_tickets` | ✅ |
| `cleaned_tickets.json` with `tokens`, UTF-8, indented | `save_tickets` | ✅ |
| `main()` + `__main__` guard | both scripts | ✅ |
| `fetch_posts(url, limit=5, timeout=10)` | `fetch_posts` | ✅ |
| Handle Timeout / ConnectionError / HTTPError / RequestException / bad JSON / bad structure | `fetch_posts_with_status` | ✅ |
| Transform to `{doc_id, title, content, word_count}` | `transform_post` | ✅ |
| 2 fallback documents with the same schema | `get_fallback_documents` | ✅ |
| Logging, configurable URL, argument validation, no excessive retries | `task2_api_client.py` | ✅ |
| Scenarios A, B, C | `ANSWERS.md` | ✅ |
| Offline tests | `tests/` | ✅ |
| README, requirements.txt, .gitignore | repo root | ✅ |
