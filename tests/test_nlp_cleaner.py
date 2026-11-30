"""Unit tests for src/task1_nlp_cleaner.py."""

from __future__ import annotations

import copy
import json

import pytest

from src.task1_nlp_cleaner import (
    add_tokens,
    analyze_tickets,
    clean_tickets,
    load_tickets,
    main,
    preprocess_text,
    save_tickets,
    simple_stem,
    strip_html,
)


def make_ticket(ticket_id: str = "T1", query: object = "hello world",
                category: str = "IT") -> dict:
    """Build a minimal ticket dictionary for tests."""
    return {"ticket_id": ticket_id, "category": category, "query": query}


class TestCleanTickets:
    def test_removes_duplicates_and_keeps_first_occurrence(self):
        tickets = [make_ticket("T1", "first"), make_ticket("T2", "other"),
                   make_ticket("T1", "second")]
        result = clean_tickets(tickets)
        assert [t["ticket_id"] for t in result] == ["T1", "T2"]
        assert result[0]["query"] == "first"

    def test_first_valid_occurrence_wins_when_first_is_invalid(self):
        tickets = [make_ticket("T1", None), make_ticket("T1", "valid later")]
        result = clean_tickets(tickets)
        assert len(result) == 1
        assert result[0]["query"] == "valid later"

    def test_removes_none_query(self):
        assert clean_tickets([make_ticket(query=None)]) == []

    def test_removes_missing_query_field(self):
        assert clean_tickets([{"ticket_id": "T1", "category": "IT"}]) == []

    @pytest.mark.parametrize("query", ["", "   ", "\n\t  ", "<p>  </p>", "<br/>"])
    def test_removes_empty_whitespace_or_html_only_queries(self, query):
        assert clean_tickets([make_ticket(query=query)]) == []

    def test_strips_leading_and_trailing_whitespace(self):
        result = clean_tickets([make_ticket(query="   reset my password   ")])
        assert result[0]["query"] == "reset my password"

    def test_removes_html_tags_and_decodes_entities(self):
        result = clean_tickets([make_ticket(query="<p>Reset <b>VPN</b> &amp; email</p>")])
        assert result[0]["query"] == "Reset VPN & email"

    def test_preserves_other_metadata(self):
        ticket = {"ticket_id": "T1", "query": "hi there", "category": "HR",
                  "priority": "high", "created_at": "2024-01-01"}
        result = clean_tickets([ticket])[0]
        assert result["priority"] == "high"
        assert result["created_at"] == "2024-01-01"
        assert result["category"] == "HR"

    def test_does_not_mutate_input(self):
        tickets = [make_ticket(query="<p> hi </p>"), make_ticket("T1", "dup")]
        original = copy.deepcopy(tickets)
        clean_tickets(tickets)
        assert tickets == original

    def test_skips_malformed_records(self):
        tickets = ["not a dict", None, {"query": "no id"},
                   {"ticket_id": ["unhashable"], "query": "x"},
                   make_ticket(query=123), make_ticket("OK", "valid")]
        result = clean_tickets(tickets)
        assert [t["ticket_id"] for t in result] == ["OK"]

    def test_empty_dataset_returns_empty_list(self):
        assert clean_tickets([]) == []

    @pytest.mark.parametrize("bad_input", [None, "tickets", {"ticket_id": "T1"}])
    def test_rejects_non_collection_input(self, bad_input):
        with pytest.raises(TypeError):
            clean_tickets(bad_input)


class TestPreprocessText:
    def test_converts_to_lowercase(self):
        assert preprocess_text("VPN PASSWORD") == ["vpn", "password"]

    def test_removes_punctuation_and_special_characters(self):
        assert preprocess_text("reset!!! vpn??? (password) #urgent @ $100") == [
            "reset", "vpn", "password", "urgent", "100"]

    def test_removes_stop_words(self):
        assert preprocess_text("I need to reset my password for the VPN") == [
            "need", "reset", "password", "vpn"]

    def test_removes_html_tags(self):
        assert preprocess_text("<p>Reset</p><b>VPN</b>") == ["reset", "vpn"]

    def test_handles_contractions(self):
        assert preprocess_text("I can't log in, don't know why") == ["log", "know"]

    @pytest.mark.parametrize("text", ["", "   ", None, "the and of", "!!!"])
    def test_empty_or_stop_word_only_text_returns_empty_list(self, text):
        assert preprocess_text(text) == []

    def test_rejects_non_string_input(self):
        with pytest.raises(TypeError):
            preprocess_text(42)  # type: ignore[arg-type]

    def test_optional_stemming(self):
        assert preprocess_text("charged passwords resetting", stem=True) == [
            "charg", "password", "resett"]

    @pytest.mark.parametrize("word, expected", [
        ("tickets", "ticket"), ("access", "access"), ("passes", "pass"),
        ("bus", "bus"), ("used", "used"), ("vpn", "vpn")])
    def test_simple_stem(self, word, expected):
        assert simple_stem(word) == expected

    def test_strip_html_does_not_merge_words(self):
        assert strip_html("<p>hello</p><p>world</p>") == "hello world"

    @pytest.mark.parametrize("text", [
        "Refund if price < 100 and > 50",
        "Use 2 < 3 > 1",
        "&lt;b&gt; is literal text",
    ])
    def test_strip_html_keeps_plain_text_angle_brackets(self, text):
        # A naive <[^>]+> regex would delete "< 100 and >" as if it were a tag.
        assert strip_html(text) == text.replace("&lt;", "<").replace("&gt;", ">")


class TestAnalyzeTickets:
    def test_counts_keywords_and_categories(self, capsys):
        tickets = [make_ticket("T1", "reset vpn password", "IT"),
                   make_ticket("T2", "vpn not working", "IT"),
                   make_ticket("T3", "vpn password expired", "HR")]
        result = analyze_tickets(tickets)

        assert result["total_tickets"] == 3
        assert result["category_counts"] == {"IT": 2, "HR": 1}
        assert result["keyword_counts"]["vpn"] == 3
        assert result["keyword_counts"]["password"] == 2
        assert result["top_keywords"][:2] == [("vpn", 3), ("password", 2)]
        assert "Top 5 keywords" in capsys.readouterr().out

    def test_uses_existing_tokens_when_present(self):
        tickets = [{"ticket_id": "T1", "category": "IT", "query": "ignored",
                    "tokens": ["alpha", "alpha", "beta"]}]
        result = analyze_tickets(tickets, verbose=False)
        assert result["top_keywords"] == [("alpha", 2), ("beta", 1)]

    def test_returns_at_most_top_n_keywords(self):
        tickets = [make_ticket(query="one two three four five six seven")]
        assert len(analyze_tickets(tickets, verbose=False)["top_keywords"]) == 5

    def test_missing_category_is_uncategorized(self):
        result = analyze_tickets([{"ticket_id": "T1", "query": "vpn"}], verbose=False)
        assert result["category_counts"] == {"Uncategorized": 1}

    def test_empty_dataset(self, capsys):
        result = analyze_tickets([])
        assert result["total_tickets"] == 0
        assert result["category_counts"] == {}
        assert result["top_keywords"] == []
        assert "no keywords found" in capsys.readouterr().out

    def test_invalid_top_n(self):
        with pytest.raises(ValueError):
            analyze_tickets([], top_n=0)

    def test_add_tokens_adds_field_without_mutating(self):
        tickets = [make_ticket(query="Reset VPN password")]
        result = add_tokens(tickets)
        assert result[0]["tokens"] == ["reset", "vpn", "password"]
        assert "tokens" not in tickets[0]


class TestFileIOAndMain:
    def test_save_and_load_round_trip_utf8(self, tmp_path):
        path = tmp_path / "nested" / "out.json"
        records = [{"ticket_id": "T1", "query": "café résumé", "tokens": ["café"]}]
        save_tickets(records, path)
        assert load_tickets(path) == records
        assert "café" in path.read_text(encoding="utf-8")  # not é escapes

    def test_load_rejects_non_list_json(self, tmp_path):
        path = tmp_path / "bad.json"
        path.write_text('{"tickets": []}', encoding="utf-8")
        with pytest.raises(ValueError):
            load_tickets(path)

    def test_main_end_to_end(self, tmp_path, capsys):
        input_path = tmp_path / "in.json"
        output_path = tmp_path / "out.json"
        raw = [make_ticket("T1", "<p>Reset VPN</p>"), make_ticket("T1", "dup"),
               make_ticket("T2", None), make_ticket("T3", "VPN down", "HR")]
        input_path.write_text(json.dumps(raw), encoding="utf-8")

        assert main(input_path, output_path) == 0

        saved = json.loads(output_path.read_text(encoding="utf-8"))
        assert [t["ticket_id"] for t in saved] == ["T1", "T3"]
        assert saved[0]["query"] == "Reset VPN"
        assert saved[0]["tokens"] == ["reset", "vpn"]
        assert "Valid tickets retained  : 2" in capsys.readouterr().out

    def test_main_returns_error_code_for_missing_file(self, tmp_path):
        assert main(tmp_path / "missing.json", tmp_path / "out.json") == 1

    def test_main_returns_error_code_when_output_cannot_be_written(self, tmp_path):
        input_path = tmp_path / "in.json"
        input_path.write_text(json.dumps([make_ticket()]), encoding="utf-8")
        blocker = tmp_path / "blocker"
        blocker.write_text("a file, not a folder", encoding="utf-8")
        # mkdir("blocker/") fails because a *file* named "blocker" exists.
        assert main(input_path, blocker / "out.json") == 1

    def test_main_returns_error_code_for_invalid_json(self, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        assert main(bad, tmp_path / "out.json") == 1
