"""What the words of a column name say about the column: money, quantity, duration, ...

The head of a name decides, and it usually is the last word: ``payment_days`` are days,
``unit_price`` is a price, ``discount_rate`` is a rate. ``Words.kind`` has the precedence.
"""
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal, get_args

import yaml
from pydantic import BaseModel

Role = Literal["money", "quantity", "duration", "rate", "identifier", "technical"]
ROLES: tuple[str, ...] = get_args(Role)
# A finer role. Prices and scores are averaged like a rate; the last two are dimensions.
Kind = Literal["money", "price", "quantity", "duration", "rate", "score", "identifier",
               "technical", "calendar", "category"]
KINDS: tuple[str, ...] = get_args(Kind)
MEASURES = {"money", "price", "quantity", "duration", "rate", "score"}
# At the end of a column name these decide, also after a preposition: ``bill_of_materials_id``.
_LAST = {"id", "identifier", "key", "code", "number", "guid", "uuid", "rate", "ratio", "percent",
         "type", "status"}
_ROLE_OF = {**{r: r for r in ROLES}, "price": "rate", "score": "rate"}

_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_CLAUSE = re.compile(r"[.,;:()\n]")


class UnknownWord(BaseModel):
    """A word of numeric column names that no list has, and the columns that use it."""

    word: str
    columns: list[str]


def split(name: str) -> list[str]:
    """``UnitPrice`` and ``unit_price`` -> ``["unit", "price"]``."""
    return [w.lower() for w in _WORD.findall(name)]


@lru_cache(maxsize=1)
def _lists() -> dict:
    return yaml.safe_load((Path(__file__).parent / "words.yaml").read_text())


class Words:
    """The package list plus the owner's answers."""

    def __init__(self, answers: dict[str, str] | None = None):
        lists = _lists()
        self._short: dict[str, str] = lists["abbreviations"]
        self._sets = {k: set(v) for k, v in lists.items() if k != "abbreviations"}
        self._kinds: dict[str, str] = {w: k for k in KINDS for w in lists[k]}
        self._known = set().union(*self._sets.values())
        self._answers = {w.lower(): r for w, r in (answers or {}).items()}

    def _in(self, word: str, group: str) -> bool:
        full = self._full(word)
        return full in self._sets[group] or full.removesuffix("s") in self._sets[group]

    def _full(self, word: str) -> str:
        """The listed form of a word: ``qty`` -> ``quantity``, ``costs`` -> ``cost``."""
        word = self._short.get(word, word)
        for form in (word, word.removesuffix("s"), word.removesuffix("es")):
            if form in self._known:
                return form
            if form in self._short:
                return self._short[form]
        return word

    def _kind_of(self, word: str) -> str | None:
        """The kind of one word. The owner's answer wins, for ``amt`` and for ``amount``."""
        full = self._full(word)
        return self._answers.get(word) or self._answers.get(full) or self._kinds.get(full)

    def expand(self, name: str) -> list[str]:
        """The words for a person: ``pmt_amt`` -> ``["payment", "amount"]``."""
        words = split(name)
        return [w if self._is_negation(words, i) else self._short.get(w, w)
                for i, w in enumerate(words)]

    @staticmethod
    def _is_negation(words: list[str], at: int) -> bool:
        """``no`` in ``no_show``. It is "number" at the end (``invoice_no``) and before "of"."""
        rest = [w for w in words[at + 1:] if not w.isdigit()]
        return words[at] == "no" and rest != [] and rest[0] != "of"

    def group(self, name: str) -> set[str]:
        """The words of one list of ``words.yaml``."""
        return self._sets[name]

    def has(self, name: str, group: str) -> bool:
        """A word of the name is in a list of ``words.yaml``."""
        return any(self._in(w, group) for w in split(name))

    def _head(self, words: list[str]) -> tuple[str | None, str | None]:
        """The kind of a phrase, and the word that decides it.

        From the end: a modifier is skipped (``amount_paid``), and a unit or a currency only
        decides when the word before it is no measure (``height_cm``, ``fuel_liters``). The
        first other word is the head. It decides also when it is unknown: ``cost_center`` and
        ``price_xyz`` are not money.
        """
        weak: tuple[str, str] | None = None
        skipped: list[str] = []
        for word in reversed(words):
            if self._in(word, "small"):
                continue
            if self._in(word, "modifier") or self._in(word, "aggregate"):
                skipped.append(word)
                continue
            if word not in self._answers and weak is None:
                if self._in(word, "unit") or self._in(word, "currency"):
                    weak = ("quantity" if self._in(word, "unit") else "money"), word
                    continue
            kind = self._kind_of(word)
            if kind in MEASURES:
                return kind, word
            if weak is None and kind and not any(self._full(w) == "total" for w in skipped):
                return kind, word
            if weak is not None:
                return weak
            break
        else:
            word = None
            if weak is not None:
                return weak
        # No list decides, so a total or a lone modifier is the word that the owner can explain:
        # "total" for ``order_total``, "gross" for ``gross``.
        for other in skipped:
            if other in self._answers:
                return self._answers[other], other
        total = next((w for w in skipped if self._full(w) == "total"), None)
        return None, total or word or (skipped[0] if skipped else None)

    def _read(self, text: str) -> tuple[str | None, str | None]:
        clause = next((c for c in _CLAUSE.split(text) if c.strip()), "")
        words = [w for w in split(clause) if not w.isdigit()]
        while words and words[0] in ("a", "an", "the"):
            words = words[1:]
        if not words:
            return None, None
        if self._all_technical(words):
            return "technical", words[-1]
        if words[-1] == "by" and len(words) > 1:  # reported_by: a person
            return "identifier", "by"
        full = [self._full(w) for w in words]
        if "per" in full[1:]:  # price_per_unit, miles_per_hour
            kind, word = self._head(words[: full.index("per", 1)])
            return ("price" if kind in ("money", "price") else "score"), word
        if self._short.get(words[0], words[0]) in ("number", "count"):
            rest = words[2:] if words[1:2] == ["of"] else words[1:]
            # "no" at the start is a number only in "no_of_items".
            if rest and (words[0] != "no" or len(rest) < len(words) - 1):
                kind, word = self._head(self._before_preposition(rest))
                if kind not in ("duration", "identifier", "technical", "category", "calendar"):
                    return "quantity", word
                return kind, word
        is_name = " " not in text.strip()
        if is_name and full[-1] in _LAST:
            return self._kind_of(words[-1]), words[-1]
        last = words[-1]
        refers = is_name and len(words) > 1 and last in ("to", "from")
        bills = full[0] == "bill"  # a verb in bill_to
        words = self._before_preposition(words)
        kind, word = self._head(self._without_past_period(words))
        if "per" in words or any(self._in(w, "aggregate") for w in words):
            kind = {"money": "price", "quantity": "score"}.get(kind, kind)
        elif kind == "money" and ("unit" in words or "hourly" in words[:words.index(word)]):
            kind = "price"
        elif kind == "price" and any(self._full(w) == "total" for w in words):
            kind = "money"
        # bill_to, ship_from: a reference. price_from and balance_before are measures.
        if refers and (bills or kind not in MEASURES):
            return "identifier", last
        return kind, word

    def _before_preposition(self, words: list[str]) -> list[str]:
        cut = next((i for i, w in enumerate(words) if i and self._in(w, "preposition")), None)
        return words[:cut]

    def _without_past_period(self, words: list[str]) -> list[str]:
        """``sales_last_year`` -> ``sales``; a name with only the period stays."""
        for i, word in enumerate(words[:-1]):
            if i and word in ("last", "this", "previous", "prior", "current", "next") \
                    and self._kind_of(words[i + 1]) == "calendar":
                return words[:i] + words[i + 2:]
        return words

    def _all_technical(self, words: list[str]) -> bool:
        kinds = [self._kind_of(w) for w in words]
        return "technical" in kinds and all(
            k == "technical" or self._full(w) == "number" for k, w in zip(kinds, words))

    def kind(self, name: str) -> Kind | None:
        """The kind of a whole column name or comment. In this order:

        1. Only technical words (``seq_no``), or ``..._by`` (a person).
        2. ``x_per_y`` is a level, and a price when x is money.
        3. ``number_of_x`` and ``num_x`` are a quantity (``num_days``: a duration).
        4. An identifier, a rate or a class at the end of a column name. A name that ends in
           "to" or "from" is one too (``ship_to``), but ``price_from`` is a price.
        5. The head: the last word that is no modifier and no unit, before a preposition.
        6. ``avg_``, ``min_`` or ``max_`` with money or a quantity is a level: it does not add up.
           ``unit_cost`` and ``hourly_wage`` are prices, and ``total_price`` is money.
        """
        return self._read(name)[0]

    def role(self, name: str) -> Role | None:
        """The role of a whole column name or comment. A price or a score is a ``rate``. A date
        part (``year``) or a class (``status``) has no role and no unknown word."""
        return _ROLE_OF.get(self.kind(name))

    def is_technical(self, name: str) -> bool:
        """Every word is technical: ``seq_no``, ``row_number``."""
        words = [w for w in split(name) if not w.isdigit()]
        return self._all_technical(words)

    def unknown(self, name: str) -> list[str]:
        """The words of the name that no list has."""
        return [w for w in dict.fromkeys(split(name))
                if not w.isdigit() and w not in self._answers and w not in self._short
                and self._kind_of(w) is None
                and not any(self._in(w, group) for group in self._sets)]

    def ask(self, name: str) -> str | None:
        """The one word whose meaning would decide the role of the name; None when it has one."""
        kind, word = self._read(name)
        return word if kind is None else None

    def answered(self, name: str) -> bool:
        """The owner's answer decides the kind of the name."""
        word = self._read(name)[1]
        return word is not None and (word in self._answers or self._full(word) in self._answers)

    def better(self, name: str) -> Literal["higher", "lower"] | None:
        """The better direction, for clear words only. ``late_fee`` has none: a fee decides."""
        kind, head = self._read(name)
        words = split(name)
        if any(w in ("not", "non", "without") or self._is_negation(words, i)
               for i, w in enumerate(words)):
            return None
        if kind in ("money", "price") and head is not None and self._full(head) != "amount":
            words = [head]
        lower = any(self._in(w, "lower_is_better") for w in words)
        higher = any(self._in(w, "higher_is_better") for w in words)
        return None if lower == higher else "lower" if lower else "higher"


def load_words(answers: dict[str, str] | None = None) -> Words:
    """``answers``: word -> role, from the owner. They win over the package list."""
    return Words(answers)
