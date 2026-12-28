"""The words of a column name: which word decides, and what the owner's answers change."""
from collections import Counter

import pytest

from living_reports.discovery.words import KINDS, ROLES, _lists, load_words, split

WORDS = load_words()


@pytest.mark.parametrize("name, words", [
    ("UnitPrice", ["unit", "price"]), ("unit_price", ["unit", "price"]),
    ("UNIT_PRICE", ["unit", "price"]), ("SalesYTD", ["sales", "ytd"]),
    ("customerID", ["customer", "id"]), ("URLCode", ["url", "code"]),
    ("amount_2024", ["amount", "2024"]), ("_x", ["x"]), ("", []),
])
def test_split(name, words):
    assert split(name) == words


@pytest.mark.parametrize("name, kind", [
    # The last word is the head.
    ("freight_charge", "money"), ("tax_amt", "money"), ("payment_days", "duration"),
    ("discount_rate", "rate"), ("price", "price"), ("UnitPrice", "price"),
    ("OrderQty", "quantity"), ("age_group", "category"), ("hired_year", "calendar"),
    ("payment_id", "identifier"), ("invoice_no", "identifier"), ("discount_code", "identifier"),
    # An unknown head decides too: the word before it does not.
    ("cost_center", "category"), ("price_xyz", None), ("xyz", None),
    # Modifiers, prepositions, units and currencies.
    ("amount_paid", "money"), ("days_late", "duration"), ("sales_last_year", "money"),
    ("last_year", "calendar"), ("quantity_on_hand", "quantity"), ("cost_of_goods", "money"),
    ("days_to_ship", "duration"), ("reported_by", "identifier"), ("weight_kg", "quantity"),
    ("height_cm", "score"), ("fuel_liters", "quantity"), ("liters", "quantity"),
    ("amount_usd", "money"), ("price_eur", "price"),
    ("bill_of_materials_id", "identifier"), ("end_of_day_rate", "rate"),
    ("per_box_quantity", "score"),
    # Numbers of things.
    ("num_orders", "quantity"), ("number_of_items", "quantity"), ("no_of_items", "quantity"),
    ("num_days", "duration"), ("order_count", "quantity"), ("phone_number", "identifier"),
    # "no" is a number only at the end or before "of".
    ("no_show", None), ("no_of_shows", "quantity"), ("invoice_no_2", "identifier"),
    # A credit is money or a course credit, so the owner says which.
    ("credits", None), ("credit", None), ("debit", "money"),
    # An amount for each hour does not add up; one for each month does.
    ("hourly_wage", "price"), ("HourlyCost", "price"), ("monthly_wage", "money"),
    ("annual_salary", "money"),
    # A name that ends in "to" or "from" refers to something, but a measure stays one.
    ("bill_to", "identifier"), ("ship_to", "identifier"), ("SoldTo", "identifier"),
    ("days_since", "duration"), ("bill_to_amount", "money"),
    ("bill_from", "identifier"), ("ship_from", "identifier"),
    ("balance_before", "money"), ("balance_after", "money"), ("cash_in", "money"),
    ("score_before", "score"), ("price_from", "price"), ("price_to", "price"),
    # Levels do not add up.
    ("avg_order_amount", "price"), ("max_quantity", "score"), ("unit_cost", "price"),
    ("price_per_unit", "price"), ("miles_per_gallon", "score"), ("total_price", "money"),
    # Technical only when every word is.
    ("seq_no", "technical"), ("row_number", "technical"), ("line_id", "identifier"),
    # A total of something unknown is no guess.
    ("order_total", None), ("line_total", None), ("weight_total", "quantity"),
])
def test_kind(name, kind):
    assert WORDS.kind(name) == kind


@pytest.mark.parametrize("comment, role", [
    ("Amount charged to the customer, in USD.", "money"),
    ("The number of days until the invoice was paid", "duration"),
    ("Tax rate, as a fraction", "rate"), ("Quantity ordered", "quantity"),
    ("Identifier of the customer", "identifier"), ("Sequence number", "technical"),
    ("Cost center of the department", None), ("Free text", None), ("", None),
])
def test_the_role_of_a_comment(comment, role):
    assert WORDS.role(comment) == role


def test_a_price_and_a_score_have_the_role_rate():
    assert WORDS.role("unit_price") == WORDS.role("credit_score") == "rate"
    assert WORDS.role("hired_year") is None and WORDS.role("order_status") is None


def test_is_technical():
    assert WORDS.is_technical("seq_no") and WORDS.is_technical("RowNumber")
    assert not WORDS.is_technical("invoice_no") and not WORDS.is_technical("shipment_seq")
    assert not WORDS.is_technical("no") and not WORDS.is_technical("")


def test_unknown_words_and_the_one_to_ask():
    assert WORDS.unknown("gross_teu_2024") == ["teu"]
    assert WORDS.unknown("order_status") == ["order"] and WORDS.ask("order_status") is None
    assert WORDS.ask("customer_teu_loaded") == "teu"
    assert WORDS.ask("order_total") == "total"
    assert WORDS.unknown("unit_price") == ["unit"] and WORDS.ask("unit_price") is None


def test_an_answer_wins_and_does_not_decide_for_another_head():
    words = load_words({"TEU": "quantity", "fee": "rate", "total": "money"})
    assert words.role("teu") == "quantity" and words.unknown("teu") == []
    assert words.role("service_fee") == "rate"
    assert words.role("teu_rate") == "rate" and words.role("teu_id") == "identifier"
    assert words.role("order_total") == "money" and words.role("weight_total") == "quantity"
    assert WORDS.role("service_fee") == "money", "an answer stays in its own workspace"


def test_an_answer_for_a_short_word_and_for_its_full_word():
    assert load_words({"amt": "quantity"}).role("load_amt") == "quantity"
    assert load_words({"amount": "quantity"}).role("load_amt") == "quantity"


@pytest.mark.parametrize("name, better", [
    ("fuel_cost", "lower"), ("fraud_loss", "lower"), ("loss_amount", "lower"),
    ("is_late", "lower"), ("defects", "lower"), ("gross_profit", "higher"),
    ("revenue", "higher"), ("late_fee", None), ("freight_charge", None),
    ("cost_savings", "higher"), ("profit_loss_rate", None), ("is_not_late", None),
])
def test_better_only_for_clear_words(name, better):
    assert WORDS.better(name) == better


def test_the_word_list_is_consistent():
    lists = _lists()
    count = Counter(w for k in KINDS for w in lists[k])
    assert [w for w, n in count.items() if n > 1] == []
    assert all(isinstance(w, str) and w == w.lower()
               for k, v in lists.items() if k != "abbreviations" for w in v)
    assert all(isinstance(k, str) and isinstance(v, str)
               for k, v in lists["abbreviations"].items())
    assert set(ROLES) <= set(KINDS)


def test_no_is_a_number_only_at_the_end_or_before_of():
    assert WORDS.expand("no_show") == ["no", "show"]
    assert WORDS.expand("invoice_no") == ["invoice", "number"]
    assert WORDS.expand("invoice_no_2") == ["invoice", "number", "2"]
    assert WORDS.expand("no_of_items") == ["number", "of", "items"]
    assert WORDS.better("no_delay") is None and WORDS.better("delay_no") == "lower"


def test_the_word_credits_is_a_question_for_the_owner():
    assert WORDS.ask("credits") == "credits"
    assert load_words({"credits": "quantity"}).kind("credits") == "quantity"
