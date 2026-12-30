"""What an owner said a word means: "teu" is a quantity. The next discovery run uses it.

An answer holds for the workspace, so it counts for every source. A later answer for the same
word replaces the earlier one.
"""
import json
from datetime import datetime

from pydantic import BaseModel

from living_reports.discovery.words import ROLES, UnknownWord
from living_reports.store import Store

MAX_WORD = 80


class Answer(BaseModel):
    word: str
    role: str
    by: str
    at: datetime


def known(store: Store) -> dict[str, str]:
    """Each answered word and its role."""
    return dict(store.rows("SELECT word, role FROM discovery_words ORDER BY word"))


def answers(store: Store) -> list[Answer]:
    """Each answer with the person and the time, the newest first."""
    rows = store.rows("SELECT word, role, by, at FROM discovery_words ORDER BY at DESC, word")
    return [Answer(word=w, role=r, by=b, at=t) for w, r, b, t in rows]


def forget(store: Store, word: str) -> None:
    """Remove the answer for ``word``, so the next discovery run can ask again. The caller
    checks the owner role."""
    store.execute("DELETE FROM discovery_words WHERE word = ?", (word.strip().lower(),))


def answer(store: Store, word: str, role: str, by: str) -> None:
    """Store the role of ``word``. The caller checks the owner role."""
    word = word.strip().lower()
    if not word or len(word) > MAX_WORD or len(word.split()) > 1:
        raise ValueError(f"Give one word of 1 to {MAX_WORD} characters")
    if role not in ROLES:
        raise ValueError(f"{role} is not a meaning that Folio knows")
    store.execute("INSERT OR REPLACE INTO discovery_words VALUES (?, ?, ?, ?)",
                  (word, role, by, store.ts(store.now())))


def last_run(store: Store, source_id: str) -> dict:
    """The last discovery run of a source as plain data. An import also writes a run, but it
    asks nothing."""
    row = store.row(
        "SELECT payload FROM discovery_runs WHERE source_id = ? "
        "AND json_extract(payload, '$.by') = 'discovery' "
        "ORDER BY started_at DESC, rowid DESC LIMIT 1", (source_id,))
    return json.loads(row[0]) if row else {}


def open_words(store: Store, source_id: str) -> list[UnknownWord]:
    """The unknown words of the last discovery run of a source that nobody answered, the word
    of the most columns first."""
    answered = known(store)
    words = [UnknownWord(**w) for w in last_run(store, source_id).get("unknown_words", [])]
    return sorted((w for w in words if w.word not in answered),
                  key=lambda w: (-len(w.columns), w.word))
