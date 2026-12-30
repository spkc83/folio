"""Joins from the values: one parent for each column, and the options of a column with none."""
import duckdb
import pytest

from living_reports.discovery.candidates import RelationshipCandidate, relationship_candidates
from living_reports.discovery.probe import _held_sql, choose_joins, join_options, measure_keys
from living_reports.discovery.words import load_words
from living_reports.engine.check import parse_select
from living_reports.sources import DuckDBSource, SourceError, SourceTimeout, TableInfo

WORDS = load_words()


@pytest.fixture
def load(tmp_path):
    """``load(orders="SELECT ...", ...)`` -> the measured catalog and its source."""
    opened = []

    def _load(*statements, **tables):
        path = tmp_path / f"j{len(opened)}.duckdb"
        with duckdb.connect(str(path)) as conn:
            for sql in statements:
                conn.execute(sql)
            for name, sql in tables.items():
                conn.execute(f"CREATE TABLE {name} AS {sql}")
        source = DuckDBSource("test", path)
        opened.append(source)
        return measure_keys(source.introspect(), source), source

    yield _load
    for source in opened:
        source.close()


def _choose(catalog, source):
    return choose_joins(catalog, relationship_candidates(catalog, WORDS), source)


def _ends(joins):
    return {(c.from_dataset, *c.from_columns, c.to_dataset, *c.to_columns) for c in joins}


def _failing(source, monkeypatch, error, when=lambda sql: True):
    """The statements that ran; those that ``when`` picks raise ``error``."""
    seen, real = [], source.run

    def run(sql, *args, **kw):
        seen.append(sql)
        if when(sql):
            raise error
        return real(sql, *args, **kw)

    monkeypatch.setattr(source, "run", run)
    return seen


ENTITIES = {
    "entity": "SELECT i AS entity_id, 'x' AS kind FROM range(100) t(i)",
    "person": "SELECT i AS entity_id, 'p' || i AS label FROM range(60) t(i)",
    "employee": "SELECT i AS entity_id, 'e' || i AS label FROM range(20) t(i)",
}


def test_the_smallest_key_that_holds_the_values_is_the_parent(load):
    catalog, source = load(**ENTITIES, pay="SELECT i % 20 AS entity_id FROM range(200) t(i)")
    joins = _choose(catalog, source)
    assert _ends(joins) == {
        ("pay", "entity_id", "employee", "entity_id"),
        ("employee", "entity_id", "person", "entity_id"),
        ("person", "entity_id", "entity", "entity_id")}
    assert next(c.also for c in joins if c.from_dataset == "pay") == ["person", "entity"]


PAY = {**ENTITIES, "pay": "SELECT i % 20 AS entity_id FROM range(200) t(i)"}


def _picked(catalog, source, column, parent):
    joins = choose_joins(catalog, relationship_candidates(catalog, WORDS), source,
                         {column: parent})
    return next(c for c in joins if (c.from_dataset, *c.from_columns) == column)


def test_a_picked_table_that_holds_the_values_wins(load):
    catalog, source = load(**PAY)
    c = _picked(catalog, source, ("pay", "entity_id"), "person")
    assert (c.to_dataset, c.also) == ("person", ["employee", "entity"])
    # The options keep the order of code, so the first one is its own choice.
    assert [(o.table, o.keys) for o in c.options] == [
        ("employee", 20), ("person", 60), ("entity", 100)]


def test_a_picked_table_that_does_not_hold_the_values_changes_nothing(load):
    catalog, source = load(**{**PAY, "pay": "SELECT i % 50 AS entity_id FROM range(200) t(i)"})
    c = _picked(catalog, source, ("pay", "entity_id"), "employee")
    assert (c.to_dataset, [o.table for o in c.options]) == ("person", ["person", "entity"])


def test_a_column_with_one_table_has_no_options(load):
    catalog, source = load(**PAY)
    assert _picked(catalog, source, ("person", "entity_id"), "entity").options == []


def test_a_pick_does_not_change_a_declared_key(load):
    catalog, source = load(*DECLARED, closed="SELECT i AS shop_id FROM range(50) t(i)")
    c = _picked(catalog, source, ("sales", "shop_id"), "closed")
    assert (c.to_dataset, c.origin, c.options) == ("shops", "declared", [])


def test_a_tie_goes_to_the_named_table_then_to_the_wider_one(load):
    key = "SELECT i AS shop_id{} FROM range(9) t(i)"
    sales = "SELECT i % 9 AS shop_id FROM range(200) t(i)"
    catalog, source = load(shop=key.format(""), place=key.format(", 1 AS a, 2 AS b"), sales=sales)
    assert ("sales", "shop_id", "shop", "shop_id") in _ends(_choose(catalog, source))
    catalog, source = load(area=key.format(""), place=key.format(", 1 AS a, 2 AS b"), sales=sales)
    assert ("sales", "shop_id", "place", "shop_id") in _ends(_choose(catalog, source))


def test_two_tables_with_one_key_get_one_direction(load):
    catalog, source = load(
        card="SELECT i AS card_id, 1 AS a, 2 AS b FROM range(50) t(i)",
        limits="SELECT i AS card_id, 1 AS a FROM range(50) t(i)")
    assert _ends(_choose(catalog, source)) == {("limits", "card_id", "card", "card_id")}


def test_two_columns_can_join_the_same_table(load):
    catalog, source = load(
        depots="SELECT i AS depot_id, 'd' AS a FROM range(9) t(i)",
        trips="SELECT i % 9 AS depot_id, i % 8 AS return_depot_id FROM range(200) t(i)")
    assert _ends(_choose(catalog, source)) == {
        ("trips", "depot_id", "depots", "depot_id"),
        ("trips", "return_depot_id", "depots", "depot_id")}


@pytest.mark.parametrize("held, found", [(95, True), (94, True), (50, True), (49, False)])
def test_the_named_table_is_kept_from_half_of_the_values(load, held, found):
    catalog, source = load(
        shops=f"SELECT i AS shop_id FROM range({held}) t(i)",
        sales="SELECT i % 100 AS shop_id FROM range(300) t(i)")
    assert bool(_choose(catalog, source)) is found


def test_a_table_that_the_column_does_not_name_needs_95_percent(load):
    catalog, source = load(
        places="SELECT i AS shop_id FROM range(94) t(i)",
        sales="SELECT i % 100 AS shop_id FROM range(300) t(i)")
    assert _choose(catalog, source) == []


def test_an_empty_column_has_no_parent(load):
    catalog, source = load(
        shops="SELECT i AS shop_id FROM range(9) t(i)",
        sales="SELECT NULL::BIGINT AS shop_id FROM range(300) t(i)")
    assert _choose(catalog, source) == []


DECLARED = (
    "CREATE TABLE shops (shop_id BIGINT PRIMARY KEY)",
    "CREATE TABLE sales (shop_id BIGINT REFERENCES shops (shop_id))",
    "INSERT INTO shops SELECT i FROM range(50) t(i)",
    "INSERT INTO sales SELECT i % 50 FROM range(200) t(i)",
)


def test_a_declared_key_wins_and_is_not_checked(load, monkeypatch):
    catalog, source = load(*DECLARED, closed="SELECT i AS shop_id FROM range(50) t(i)")
    seen = _failing(source, monkeypatch, SourceTimeout("test", 20))
    joins = _choose(catalog, source)
    assert [c.origin for c in joins if c.from_dataset == "sales"] == ["declared"]
    assert not any('"sales"' in sql for sql in seen)


def test_a_declared_key_is_not_turned_around(load):
    catalog, source = load(
        "CREATE TABLE card (card_id BIGINT PRIMARY KEY)",
        "CREATE TABLE limits (card_id BIGINT PRIMARY KEY REFERENCES card (card_id), a INT, b INT)",
        "INSERT INTO card SELECT i FROM range(50) t(i)",
        "INSERT INTO limits SELECT i, 1, 2 FROM range(50) t(i)")
    # By size alone the wider table, ``limits``, would be the parent.
    assert _ends(_choose(catalog, source)) == {("limits", "card_id", "card", "card_id")}


def test_a_declared_composite_key_passes_unchanged(load):
    catalog, source = load(
        "CREATE TABLE units (org BIGINT, unit BIGINT, PRIMARY KEY (org, unit))",
        "CREATE TABLE bills (org BIGINT, unit BIGINT, "
        "FOREIGN KEY (org, unit) REFERENCES units (org, unit))",
        orgs="SELECT i AS org FROM range(5) t(i)")
    [declared] = [c for c in relationship_candidates(catalog, WORDS) if c.origin == "declared"]
    assert _choose(catalog, source) == [declared]


TWO = {
    "shops": "SELECT i AS shop_id, 1 AS a FROM range(50) t(i)",
    "places": "SELECT i AS shop_id FROM range(40) t(i)",
    "sales": "SELECT i % 40 AS shop_id FROM range(200) t(i)",
}


@pytest.mark.parametrize("error", [SourceTimeout("test", 20), SourceError("no")])
def test_a_check_that_fails_keeps_only_the_named_table(load, monkeypatch, error):
    catalog, source = load(**TWO)
    _failing(source, monkeypatch, error)
    assert _ends(_choose(catalog, source)) == {
        ("sales", "shop_id", "shops", "shop_id"), ("places", "shop_id", "shops", "shop_id")}


def test_a_key_that_cannot_be_read_does_not_hide_the_others(load, monkeypatch):
    catalog, source = load(**TWO)
    _failing(source, monkeypatch, SourceError("permission denied"), lambda sql: '"shops"' in sql)
    assert ("sales", "shop_id", "places", "shop_id") in _ends(_choose(catalog, source))


def test_one_statement_checks_every_key_of_a_column(load, monkeypatch):
    catalog, source = load(**ENTITIES, pay="SELECT i % 20 AS entity_id FROM range(200) t(i)")
    seen = _failing(source, monkeypatch, None, lambda sql: False)
    _choose(catalog, source)
    assert len([sql for sql in seen if 'DISTINCT "entity_id"' in sql]) == 4  # one for each table


def test_the_value_check_renders_for_postgres():
    a, b = (TableInfo(schema_name="Sales Data", name=n, columns=[]) for n in ("order", "User"))
    sql = _held_sql(a, "By", [(b, "Id")], "postgres")
    assert sql == (
        'WITH vals AS MATERIALIZED (SELECT DISTINCT "By" AS v FROM "Sales Data"."order" '
        'WHERE NOT "By" IS NULL) SELECT (SELECT COUNT(*) FROM vals) AS n0, '
        '(SELECT COUNT("Id") FROM "Sales Data"."User") AS n1, '
        '(SELECT COUNT(*) FROM vals WHERE v IN '
        '(SELECT "Id" FROM "Sales Data"."User" WHERE NOT "Id" IS NULL)) AS n2')
    parse_select(sql, "postgres")


def _options(catalog, source, joins=()):
    return join_options(catalog, joins, WORDS, source)


PEOPLE = "SELECT i AS person_id, 'p' || i AS label FROM range(50) t(i)"


def test_options_are_the_tables_that_hold_the_values(load):
    catalog, source = load(
        people=PEOPLE, teams="SELECT i AS team_id FROM range(30) t(i)",
        shifts="SELECT i AS shift_id FROM range(5) t(i)",
        jobs="SELECT i % 20 AS buyer FROM range(200) t(i)")
    options = _options(catalog, source)
    assert list(options) == [("jobs", "buyer")]
    assert options["jobs", "buyer"] == [
        RelationshipCandidate(name=f"jobs_{t}", from_dataset="jobs", to_dataset=t,
                              from_columns=["buyer"], to_columns=[k], confidence=0.2,
                              origin="model")
        for t, k in (("teams", "team_id"), ("people", "person_id"))]


def test_a_measure_date_flag_or_status_has_no_options(load):
    names = ["order_qty", "price", "payment_days", "exp_month", "fiscal_year", "discount_rate",
             "seq_no", "status", "order_status"]
    columns = ", ".join(f"i % 20 AS {n}" for n in names)
    catalog, source = load(people=PEOPLE, jobs=f"SELECT {columns}, i % 20 AS buyer, "
                                               "i % 2 AS billable FROM range(200) t(i)")
    assert list(_options(catalog, source)) == [("jobs", "buyer")]


def test_a_joined_column_and_a_key_have_no_options(load):
    catalog, source = load(people=PEOPLE, jobs="SELECT i % 20 AS buyer FROM range(200) t(i)")
    join = _options(catalog, source)["jobs", "buyer"][0]
    assert _options(catalog, source, [join]) == {}


@pytest.mark.parametrize("column, offered", [
    ("reports_to", ["people", "teams"]), ("parent_person", ["people", "teams"]),
    ("manager", ["people", "teams"]), ("buddy", ["teams"])])
def test_the_own_table_needs_a_hierarchy_word(load, column, offered):
    catalog, source = load(
        people=f"SELECT i AS person_id, i % 20 AS {column} FROM range(50) t(i)",
        teams="SELECT i AS team_id FROM range(60) t(i)")
    options = _options(catalog, source)["people", column]
    assert sorted(c.to_dataset for c in options) == offered


def test_the_names_of_options_and_joins_are_unique(load):
    catalog, source = load(
        people=PEOPLE,
        jobs="SELECT i % 20 AS person_id, i % 20 AS buyer, i % 19 AS seller FROM range(200) t(i)")
    joins = _choose(catalog, source)
    options = _options(catalog, source, joins)
    names = [c.name for c in (*joins, *(c for v in options.values() for c in v))]
    assert len(names) == 3 and len(set(names)) == 3


def test_a_check_that_times_out_gives_no_options(load, monkeypatch):
    catalog, source = load(people=PEOPLE, jobs="SELECT i % 20 AS buyer FROM range(200) t(i)")
    _failing(source, monkeypatch, SourceTimeout("test", 20))
    assert _options(catalog, source) == {}


def test_a_smaller_table_with_fewer_of_the_values_does_not_replace_the_named_one(load):
    # A 1:1 extension table with the same key name: 96% of the payments, against 100%.
    catalog, source = load(
        student="SELECT i AS student_id, i % 4 AS grade_level FROM range(500) t(i)",
        student_profile="SELECT i AS student_id, 'b' || i AS bio FROM range(480) t(i)",
        payment="SELECT i % 500 AS student_id, 5.0 AS amount FROM range(3000) t(i)")
    (c,) = [c for c in _choose(catalog, source) if c.from_dataset == "payment"]
    assert (c.to_dataset, c.also) == ("student", ["student_profile"])


def test_of_two_named_tables_the_one_with_more_of_the_values_wins(load):
    catalog, source = load(
        customer="SELECT i AS customer_id, i % 4 AS grade FROM range(500) t(i)",
        customers="SELECT i AS customer_id, 'b' || i AS bio FROM range(480) t(i)",
        payment="SELECT i % 500 AS customer_id FROM range(3000) t(i)")
    (c,) = [c for c in _choose(catalog, source) if c.from_dataset == "payment"]
    assert (c.to_dataset, c.also) == ("customer", ["customers"])


def test_a_named_table_still_wins_over_a_larger_one_with_more_of_the_values(load):
    catalog, source = load(
        customers="SELECT i AS customer_id, 'c' || i AS a FROM range(999) t(i)",
        person="SELECT i AS customer_id, 'p' || i AS b FROM range(5000) t(i)",
        orders="SELECT i % 1000 AS customer_id FROM range(4000) t(i)")
    (c,) = [c for c in _choose(catalog, source) if c.from_dataset == "orders"]
    assert (c.to_dataset, c.also) == ("customers", ["person"])


def test_a_measure_is_no_join_column_by_its_name(load):
    tables = {
        "products": "SELECT i AS product_id, 5.0 + i AS list_price FROM range(20) t(i)",
        "order_lines": "SELECT i % 20 AS product_id, 5.0 + i % 20 AS list_price FROM range(900) t(i)"}
    catalog, source = load(**tables)
    assert _ends(_choose(catalog, source)) == {
        ("order_lines", "product_id", "products", "product_id")}
    catalog, source = load(
        "CREATE TABLE a (list_price INTEGER PRIMARY KEY)",
        "CREATE TABLE b (list_price INTEGER REFERENCES a (list_price))")
    assert [c.origin for c in relationship_candidates(catalog, WORDS)] == ["declared"]
