"""An owner says what a word means; the answer leaves the open list and stays for the next run."""
import json

import pytest

from living_reports.discovery.answers import answer, answers, forget, known, open_words
from living_reports.store import Store


@pytest.fixture
def words_store():
    s = Store()
    yield s
    s.close()


def _run(store, run_id, at, words=None, source_id="test", by="discovery"):
    payload = {"id": run_id, "by": by}
    if words is not None:
        payload["unknown_words"] = [{"word": w, "columns": c} for w, c in words.items()]
    store.execute("INSERT INTO discovery_runs VALUES (?, ?, ?, ?)",
                  (run_id, source_id, at, json.dumps(payload)))


def test_an_answer_is_known_and_a_later_one_replaces_it(words_store):
    assert known(words_store) == {}
    answer(words_store, " TEU ", "money", "omar")
    answer(words_store, "teu", "quantity", "priya")
    assert known(words_store) == {"teu": "quantity"}
    assert words_store.row("SELECT by FROM discovery_words") == ("priya",)


@pytest.mark.parametrize("word, role", [
    ("teu", "weight"), ("teu", ""), ("", "money"), ("  ", "money"), ("gross teu", "money"),
    ("x" * 81, "money")])
def test_a_bad_answer_is_refused(words_store, word, role):
    with pytest.raises(ValueError):
        answer(words_store, word, role, "omar")
    assert known(words_store) == {}


def test_open_words_come_from_the_last_run_with_the_most_columns_first(words_store):
    _run(words_store, "r1", "2026-01-01", {"old": ["a.old"]})
    _run(words_store, "r2", "2026-01-02",
         {"zed": ["a.zed"], "abc": ["a.abc"], "teu": ["a.teu", "b.teu"]})
    _run(words_store, "r3", "2026-01-03", {"other": ["c.other"]}, source_id="second")
    assert [w.word for w in open_words(words_store, "test")] == ["teu", "abc", "zed"]
    assert open_words(words_store, "test")[0].columns == ["a.teu", "b.teu"]
    answer(words_store, "teu", "quantity", "omar")
    assert [w.word for w in open_words(words_store, "test")] == ["abc", "zed"]


def test_an_import_does_not_hide_the_words_of_the_last_discovery(words_store):
    _run(words_store, "r1", "2026-01-01", {"teu": ["a.teu"]})
    _run(words_store, "r2", "2026-01-02", {}, by="omar")
    assert [w.word for w in open_words(words_store, "test")] == ["teu"]


def test_no_run_and_an_older_run_have_no_open_words(words_store):
    assert open_words(words_store, "test") == []
    _run(words_store, "r1", "2026-01-01")
    assert open_words(words_store, "test") == []


def test_answers_say_who_and_when_and_can_be_forgotten(words_store):
    _run(words_store, "r1", "2026-01-01", {"teu": ["a.teu"]})
    answer(words_store, "zed", "money", "omar")
    answer(words_store, "teu", "quantity", "priya")
    listed = answers(words_store)
    assert [(a.word, a.role, a.by) for a in listed] == [
        ("teu", "quantity", "priya"), ("zed", "money", "omar")]
    assert listed[0].at >= listed[1].at
    forget(words_store, " TEU ")
    forget(words_store, "teu")  # a second time changes nothing
    assert known(words_store) == {"zed": "money"}
    assert [w.word for w in open_words(words_store, "test")] == ["teu"]
