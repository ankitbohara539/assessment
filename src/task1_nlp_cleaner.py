"""Part 1: Data cleaning and basic NLP for customer support tickets.

Pipeline: load JSON -> clean_tickets -> add_tokens -> analyze_tickets -> save JSON
"""

from __future__ import annotations

import html
import json
import logging
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
INPUT_PATH = DATA_DIR / "support_tickets.json"
OUTPUT_PATH = DATA_DIR / "cleaned_tickets.json"

TOP_N_KEYWORDS = 5
UNCATEGORIZED = "Uncategorized"

# Tags must start with a letter, so "price < 100 and > 50" is left alone.
HTML_TAG_PATTERN = re.compile(r"</?[A-Za-z][^<>]*>")
WHITESPACE_PATTERN = re.compile(r"\s+")
APOSTROPHE_PATTERN = re.compile(r"['’]")
# Anything except letters, digits and whitespace ("_" is part of \w).
NON_WORD_PATTERN = re.compile(r"[^\w\s]|_")

# Hardcoded to avoid an NLTK dependency. Contractions have no apostrophes
# because apostrophes are removed before tokenising.
STOP_WORDS: frozenset[str] = frozenset(
    {
        "a", "about", "above", "after", "again", "against", "all", "am", "an",
        "and", "any", "are", "as", "at", "be", "because", "been", "before",
        "being", "below", "between", "both", "but", "by", "can", "cant",
        "could", "did", "didnt", "do", "does", "doesnt", "doing", "dont",
        "down", "during", "each", "few", "for", "from", "further", "had",
        "has", "have", "having", "he", "her", "here", "hers", "herself", "him",
        "himself", "his", "how", "i", "id", "if", "im", "in", "into", "is",
        "isnt", "it", "its", "itself", "ive", "just", "me", "more", "most",
        "my", "myself", "no", "nor", "not", "now", "of", "off", "on", "once",
        "only", "or", "other", "our", "ours", "ourselves", "out", "over", "own",
        "please", "same", "she", "should", "so", "some", "such", "than", "that",
        "the", "their", "theirs", "them", "themselves", "then", "there",
        "these", "they", "this", "those", "through", "to", "too", "under",
        "until", "up", "very", "was", "we", "were", "what", "when", "where",
        "which", "while", "who", "whom", "why", "will", "with", "would", "you",
        "your", "yours", "yourself", "yourselves",
    }
)

_STEM_SUFFIXES: tuple[str, ...] = ("ing", "ed", "es", "s")  # longest first
_MIN_STEM_LENGTH = 3


def strip_html(text: str) -> str:
    """Remove HTML tags, decode entities and normalise whitespace."""
    without_tags = HTML_TAG_PATTERN.sub(" ", text)
    decoded = html.unescape(without_tags)
    return WHITESPACE_PATTERN.sub(" ", decoded).strip()


def simple_stem(token: str) -> str:
    """Strip one common suffix from ``token`` (naive, rule-based stemmer)."""
    for suffix in _STEM_SUFFIXES:
        if suffix == "s" and token.endswith("ss"):  # keep "access", "address"
            return token
        if token.endswith(suffix) and len(token) - len(suffix) >= _MIN_STEM_LENGTH:
            return token[: -len(suffix)]
    return token


def clean_tickets(tickets: Iterable[Any]) -> list[dict[str, Any]]:
    """Return a new list of valid, de-duplicated tickets with cleaned queries."""
    if tickets is None or isinstance(tickets, (str, bytes, dict)):
        raise TypeError("tickets must be a list of ticket dictionaries")

    cleaned: list[dict[str, Any]] = []
    seen_ids: set[Any] = set()

    for index, ticket in enumerate(tickets):
        if not isinstance(ticket, dict):
            logger.warning("Skipping record %d: expected dict, got %s",
                           index, type(ticket).__name__)
            continue

        ticket_id = ticket.get("ticket_id")
        if ticket_id is None or not _is_hashable(ticket_id):
            logger.warning("Skipping record %d: missing or invalid ticket_id", index)
            continue

        query = ticket.get("query")
        if not isinstance(query, str):
            logger.debug("Skipping %s: query is %r", ticket_id, query)
            continue

        cleaned_query = strip_html(query)
        if not cleaned_query:
            logger.debug("Skipping %s: query is empty after cleaning", ticket_id)
            continue

        if ticket_id in seen_ids:
            logger.debug("Skipping duplicate ticket_id %s", ticket_id)
            continue

        seen_ids.add(ticket_id)
        cleaned.append({**ticket, "query": cleaned_query})  # copy, never mutate input

    return cleaned


def preprocess_text(text: str | None, stem: bool = False) -> list[str]:
    """Return lowercase tokens with HTML, punctuation and stop words removed."""
    if text is None:
        return []
    if not isinstance(text, str):
        raise TypeError(f"text must be a str or None, got {type(text).__name__}")

    normalised = strip_html(text.lower())
    normalised = APOSTROPHE_PATTERN.sub("", normalised)  # "can't" -> "cant"
    normalised = NON_WORD_PATTERN.sub(" ", normalised)   # "e-mail!" -> "e mail "

    tokens = [token for token in normalised.split() if token not in STOP_WORDS]
    if stem:
        tokens = [simple_stem(token) for token in tokens]
    return tokens


def add_tokens(cleaned_tickets: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a new list of tickets with a ``tokens`` list added to each."""
    return [
        {**ticket, "tokens": preprocess_text(ticket.get("query"))}
        for ticket in cleaned_tickets
    ]


def analyze_tickets(cleaned_tickets: Iterable[dict[str, Any]],
                    top_n: int = TOP_N_KEYWORDS,
                    verbose: bool = True) -> dict[str, Any]:
    """Count categories and keywords, print the top ``top_n`` keywords."""
    if top_n < 1:
        raise ValueError("top_n must be a positive integer")

    category_counts: Counter[str] = Counter()
    keyword_counts: Counter[str] = Counter()
    total = 0

    for ticket in cleaned_tickets:
        total += 1
        category_counts[ticket.get("category") or UNCATEGORIZED] += 1
        tokens = ticket.get("tokens")
        if tokens is None:
            tokens = preprocess_text(ticket.get("query"))
        keyword_counts.update(tokens)

    top_keywords = keyword_counts.most_common(top_n)

    if verbose:
        print(f"\nTop {top_n} keywords:")
        if not top_keywords:
            print("  (no keywords found)")
        for rank, (keyword, count) in enumerate(top_keywords, start=1):
            print(f"  {rank}. {keyword:<15} {count}")

    return {
        "total_tickets": total,
        "category_counts": dict(category_counts),
        "keyword_counts": keyword_counts,
        "top_keywords": top_keywords,
    }


def load_tickets(path: Path) -> list[Any]:
    """Load the raw ticket list from a UTF-8 JSON file."""
    with path.open("r", encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, list):
        raise ValueError(f"{path} must contain a JSON list, got {type(data).__name__}")
    return data


def save_tickets(tickets: list[dict[str, Any]], path: Path) -> None:
    """Write tickets to ``path`` as indented UTF-8 JSON, creating folders."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        json.dump(tickets, file, indent=2, ensure_ascii=False)
        file.write("\n")


def _is_hashable(value: Any) -> bool:
    """Return True if ``value`` can be stored in a set."""
    try:
        hash(value)
    except TypeError:
        return False
    return True


def _print_summary(raw_count: int, analysis: dict[str, Any], output_path: Path) -> None:
    """Print a human-readable summary of the cleaning run."""
    cleaned_count = analysis["total_tickets"]
    print("\n=== Support Ticket Cleaning Summary ===")
    print(f"Raw tickets loaded      : {raw_count}")
    print(f"Tickets removed         : {raw_count - cleaned_count}")
    print(f"Valid tickets retained  : {cleaned_count}")
    print("\nValid tickets by category:")
    for category, count in sorted(analysis["category_counts"].items()):
        print(f"  {category:<15} {count}")
    print(f"\nCleaned data saved to   : {output_path}")


def main(input_path: Path = INPUT_PATH, output_path: Path = OUTPUT_PATH) -> int:
    """Run the full Part 1 pipeline. Returns a process exit code."""
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        raw_tickets = load_tickets(input_path)
    except (OSError, ValueError) as exc:  # JSONDecodeError is a ValueError
        logger.error("Could not load tickets from %s: %s", input_path, exc)
        return 1

    logger.info("Loaded %d raw tickets from %s", len(raw_tickets), input_path)
    cleaned = clean_tickets(raw_tickets)
    tokenised = add_tokens(cleaned)
    analysis = analyze_tickets(tokenised)

    try:
        save_tickets(tokenised, output_path)
    except OSError as exc:
        logger.error("Could not save cleaned tickets to %s: %s", output_path, exc)
        return 1

    _print_summary(len(raw_tickets), analysis, output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
