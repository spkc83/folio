"""The discovery eval: the loader of SQL dumps, the answer keys, and the score.

The score is tested on small results made by hand, with numbers that a person can check.
"""
import json
import os
import sys
from unittest import mock

import duckdb
import pytest

from living_reports.evals import discovery as ev

POSTGRES = r"""
-- PostgreSQL database dump; with a ; and a ' in a comment
\restrict abc
SET client_encoding = 'UTF8';
CREATE TABLE public.field (
    "fldId" integer NOT NULL,
    name character varying(40) DEFAULT 'a, (b' NOT NULL,
    depth numeric(8,2),
    CONSTRAINT "field_pk" PRIMARY KEY ("fldId")
);
CREATE TABLE public."Well" (
    id integer PRIMARY KEY,
    "fldId" integer,
    owner_id integer REFERENCES public.owner(id) ON DELETE CASCADE,
    drilled date,
    active boolean
);
CREATE TABLE public.owner (id integer, name text);
CREATE TABLE public.sample (well_id integer, no integer, PRIMARY KEY (well_id, no));
CREATE TABLE public.reading (well_id integer, no integer, note text);
COPY public.field ("fldId", name, depth) FROM stdin;
1	A;B	10.50
2	it's\ttab	\N
3	back\\slash\nline	7
\.
COPY public.owner (id, name) FROM stdin;
\.
INSERT INTO public."Well" VALUES (10, 1, NULL, '2020-01-02', true), (11, 2, 5, 'no date', false);
INSERT INTO public."Well" (id, "fldId") VALUES (12, 1);
INSERT INTO public.reading VALUES (10, 1, 'one; ''two'' -- three'), (10, 2, E'it\'s');
INSERT INTO public.nowhere VALUES (1);
INSERT INTO public.reading VALUES (1, nothing_like_this(2), 'x');
CREATE FUNCTION f() RETURNS int AS $$ SELECT 1; SELECT 2; $$ LANGUAGE sql;
ALTER TABLE ONLY public."Well"
    ADD CONSTRAINT w_f FOREIGN KEY ("fldId") REFERENCES public.field("fldId");
ALTER TABLE ONLY public.reading
    ADD CONSTRAINT r_s FOREIGN KEY (well_id, no) REFERENCES public.sample(well_id, no);
ALTER TABLE public.reading ADD FOREIGN KEY (well_id) REFERENCES gone(id);
COMMENT ON COLUMN public.field.depth IS 'Depth of the field''s floor';
"""

MYSQL = r"""
-- MySQL dump 10.13
/*!40101 SET NAMES utf8 */;
DROP TABLE IF EXISTS `order line`;
CREATE TABLE `order line` (
  `id` int(11) unsigned NOT NULL AUTO_INCREMENT,
  `cust_id` int(11) DEFAULT NULL COMMENT 'who, (really) REFERENCES nobody',
  `kind` enum('a','b;c') DEFAULT 'a',
  `amount` decimal(10,2) DEFAULT '0.00',
  `flag` bit(1),
  `raw` blob,
  PRIMARY KEY (`id`),
  KEY `cust_idx` (`cust_id`),
  CONSTRAINT `c1` FOREIGN KEY (`cust_id`) REFERENCES `shop`.`customers` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8 COMMENT='Lines; of orders';
CREATE TABLE `customers` (`id` int, `name` varchar(20), `boss` int,
  FOREIGN KEY (`boss`) REFERENCES `customers` (`id`)) ENGINE=InnoDB;
INSERT INTO `order line` VALUES (1,7,'a',10.50,b'1',0xFF),(2,8,'b;c',2,b'0',_binary 'x');
INSERT INTO `customers` (`id`,`name`) VALUES (7,'O\'Neil; \\ `x`'),(8,"say \"hi\" it's"); # end
INSERT INTO `customers` VALUES (9,'Zoë',7) ON DUPLICATE KEY UPDATE id = id;
"""


@pytest.fixture
def load(tmp_path):
    """Write files, load them, and give the key and a query on the result."""

    def run(files: dict[str, str], **kw):
        folder = tmp_path / "dump"
        folder.mkdir()
        for name, text in files.items():
            (folder / name).write_text(text, encoding="utf-8")
        target = tmp_path / "out.duckdb"
        key = ev.load_sql(folder, target, **kw)
        con = duckdb.connect(str(target), read_only=True)
        return key, lambda sql: con.execute(sql).fetchall()

    return run


def test_a_postgres_dump(load):
    key, q = load({"dump.sql": POSTGRES})
    assert key["joins"] == [("Well", "fldId", "field"), ("Well", "owner_id", "owner")]
    assert key["composite"] == [("reading", ("well_id", "no"), "sample")]
    assert key["key_columns"] == ["Well.fldId", "Well.id", "Well.owner_id", "field.fldId",
                                  "owner.id", "reading.no", "reading.well_id", "sample.no", "sample.well_id"]
    assert q('SELECT name FROM field ORDER BY "fldId"') == [("A;B",), ("it's\ttab",),
                                                            ("back\\slash\nline",)]
    assert q("SELECT sum(depth), count(depth) FROM field")[0][1] == 2
    assert q('SELECT id, drilled IS NULL, active FROM "Well" ORDER BY id') == [
        (10, False, True), (11, True, False), (12, True, None)]
    assert q("SELECT note FROM reading ORDER BY no") == [("one; 'two' -- three",), ("it's",)]
    assert q("SELECT comment FROM duckdb_columns() WHERE column_name = 'depth'") == [
        ("Depth of the field's floor",)]
    assert q("SELECT count(*) FROM duckdb_constraints()") == [(0,)]
    counts = key["counts"]
    assert (counts["tables"], counts["rows"], counts["tables with no rows"]) == (5, 8, 2)
    assert counts["values that do not fit their type"] == 1  # 'no date'
    assert counts["insert statements that failed"] == counts["insert statements with no table"] == 1
    assert counts["foreign keys to a table or column that is not there"] == 1


def test_a_mysql_dump(load):
    key, q = load({"dump.sql": MYSQL})
    assert key["joins"] == [("customers", "boss", "customers"), ("order line", "cust_id", "customers")]
    assert q("SELECT name, boss FROM customers ORDER BY id") == [
        ("O'Neil; \\ `x`", None), ('say "hi" it\'s', None), ("Zoë", 7)]
    assert q('SELECT id, kind, amount::DOUBLE, flag FROM "order line" ORDER BY id') == [
        (1, "a", 10.5, 1), (2, "b;c", 2.0, 0)]
    assert q("SELECT comment FROM duckdb_tables() WHERE table_name = 'order line'") == [
        ("Lines; of orders",)]
    assert "insert statements that failed" not in key["counts"]


def test_a_dump_reads_no_file_outside_its_folder(load, tmp_path):
    for name in ("private.txt", "private.csv"):
        (tmp_path / name).write_text("a secret")
    key, q = load({"dump.sql": f"""CREATE TABLE t (id int, v text);
        INSERT INTO t VALUES (1, 'x');
        INSERT INTO t VALUES (2, (SELECT content FROM read_text('{tmp_path}/private.txt')));
        INSERT INTO t VALUES (3, (SELECT max(c) FROM read_csv('{tmp_path}/private.csv', names=['c'])));
        INSERT INTO t VALUES (4, 'y');"""})
    assert q("SELECT * FROM t ORDER BY id") == [(1, "x"), (4, "y")]
    assert key["counts"]["insert statements that failed"] == 2


def test_a_row_with_fewer_values_fills_the_first_columns(load):
    key, q = load({"dump.sql": """CREATE TABLE t (id int, v text, shape text);
        INSERT INTO t VALUES (1, 'x');
        INSERT INTO t VALUES (2, 'y'), (3, 'z');
        INSERT INTO t VALUES (4, 'w', 'round');
        INSERT INTO t VALUES (5, 'a', 'b', 'c');"""})
    assert q("SELECT * FROM t ORDER BY id") == [
        (1, "x", None), (2, "y", None), (3, "z", None), (4, "w", "round")]
    assert key["counts"]["insert statements that failed"] == 1  # more values than columns


@pytest.mark.parametrize("literal, text", [
    (r"""'it\'s'""", "it's"),
    (r"""'\''''""", "''"),  # an escaped quote, then a doubled quote
    (r"""'\\'''""", "\\'"),  # an escaped backslash, then a doubled quote
    (r'''"it\'s"''', "it's"),
    (r'''"a\\'"''', "a\\'"),
    (r'''"say \"hi\" ""x"""''', 'say "hi" "x"'),
    (r"""'a\nb\0'""", "a\nb"),
])
def test_a_mysql_text_stays_one_literal(literal, text):
    assert duckdb.sql(f"SELECT {ev._mysql_text(literal)}").fetchall() == [(text,)]


def test_data_before_its_table_and_csv_files(load):
    key, q = load({
        "a_data.sql": "INSERT INTO t VALUES (1, 'x');\nINSERT INTO t VALUES (2, 'y');",
        "b_schema.sql": """CREATE TABLE t (id int, v text);
            CREATE TABLE u ("Id" int, t_id int REFERENCES t, name text);
            CREATE TABLE w (a int, b text);
            COPY w (b, a) FROM '/somewhere/other_name.csv' CSV;""",
        "u.csv": 'name,ID,t_id\n"a, b",1,2\nc,2,\n',
        "other_name.csv": "one,1\ntwo,2\n",
        "stray.csv": "q\n1\n",
    })
    assert key["joins"] == [("u", "t_id", "t")]
    assert q("SELECT * FROM t ORDER BY id") == [(1, "x"), (2, "y")]
    assert q("SELECT * FROM u ORDER BY 1") == [(1, 2, "a, b"), (2, None, "c")]
    assert q("SELECT * FROM w ORDER BY a") == [(1, "one"), (2, "two")]
    assert key["counts"]["CSV files with no table"] == 1


def test_the_loader_prints_no_name(load, capfd, caplog):
    load({"dump.sql": POSTGRES + "CREATE TABLE odd (x strange_type(1,2), y int);\nALTER NONSENSE;"})
    out = capfd.readouterr()
    assert out.out == out.err == "" and not caplog.records


def test_an_error_of_the_build_names_no_column(tmp_path):
    folder = tmp_path / "dump"
    folder.mkdir()
    (folder / "a.sql").write_text("CREATE TABLE t (secret int, SECRET text);")
    with pytest.raises(SystemExit) as error:
        ev.build("npd", tmp_path / "work", npd=folder)
    assert "at line" in str(error.value) and "secret" not in str(error.value).lower()


def test_the_answer_keys_have_the_sizes_of_the_plan():
    assert sum(len(ev.true_formulas(d)) for d in ev.DEMOS) == 29
    assert len(ev.true_formulas("freight")) == 12
    assert len(set(ev.FREIGHT_JOINS)) == 13


# The score ----------------------------------------------------------------------------


def join(a, column, b, suggested=False):
    return {"from_dataset": a, "from_columns": [column], "to_dataset": b, "to_columns": ["id"],
            "suggested": suggested, "match": 1.0}


def metric(name, agg, on, **filter_):
    where = {"dataset": on} if "." not in on else {"field": on}
    return {"name": name, "label": name, "measure": {"agg": agg, **where, "filter": filter_ or None}}


def ratio(name, top, bottom):
    return {"name": name, "label": name, "ratio": {"numerator": top, "denominator": bottom}}


def record(database, arm, run=0, joins=(), metrics=(), **more):
    return {"database": database, "arm": arm, "run": run, "code": "old" if arm in ev.OLD_ARMS else "new",
            "joins": list(joins), "metrics": list(metrics), "time_fields": {}, "unknown_words": [],
            "note": "", "error": "", "seconds": 1.0, "calls": 0, "input_tokens": 0,
            "output_tokens": 0, **more}


def key(*joins, composite=()):
    return {"joins": [list(j) for j in joins], "composite": [list(c) for c in composite]}


def test_precision_recall_and_f1():
    true = {("a", "x", "b"), ("a", "y", "c"), ("d", "z", "b"), ("d", "w", "c")}
    r = ev.rates({("a", "x", "b"), ("a", "y", "c"), ("b", "x", "a")}, true)
    assert (r["right"], r["wrong"], r["true"]) == (2, 1, 4)
    assert (r["precision"], r["recall"]) == (pytest.approx(2 / 3), 0.5)
    assert r["f1"] == pytest.approx(4 / 7)
    assert ev.rates(set(), true)["f1"] == 0


def test_a_formula_ignores_the_name_and_reads_the_filter():
    one = [metric("a", "sum", "t.x", member="t.f", op="eq", values=[1]), metric("b", "count", "t"),
           ratio("c", "a", "b")]
    two = [metric("z", "sum", "t.x", member="t.f", op="in", values=[1]), metric("y", "count", "t"),
           ratio("x", "z", "y")]
    assert ev.formulas(one) == ev.formulas(two)
    assert ev.formulas([metric("a", "sum", "t.x")]).isdisjoint(ev.formulas(one))


def test_nonsense_has_a_reason():
    metrics = [metric("salary", "sum", "employee_months.salary"),
               metric("fine", "avg", "employee_months.salary"),
               metric("leavers", "sum", "employee_months.is_leaver"),
               metric("rows", "count", "employee_months"),
               ratio("bad", "leavers", "fine"), ratio("good", "leavers", "rows")]
    assert [(n["metric"], n["reason"]) for n in ev.nonsense("hr", metrics)] == [
        ("salary", "a sum of: snapshot value"), ("bad", "a ratio with avg as a part")]


def test_the_result_of_an_arm_is_the_median_of_the_sums_over_its_runs():
    found = [("shipments",), ("shipments", "incidents"), ("shipments",)]
    records = [record("freight", "T", n, metrics=[metric(t, "count", t) for t in tables])
               for n, tables in enumerate(found)]
    records += [record("freight", "R", metrics=[metric("a", "count", "shipments")])]
    out = ev.score(records, {})
    assert out["H1"]["found"]["freight"] == {"T": 1, "R": 1, "RM": None}
    assert out["H1"]["pass"] is False  # 1 is below 10, although the demos are missing
    assert out["H4"]["pass"] is None


def test_h1_h2_and_h4_on_complete_sets():
    def all_of(database, arm):
        by = [metric(f"m{i}", agg, on) for i, (agg, on, *_) in enumerate(
            f for f in sorted(ev.true_formulas(database), key=str) if f[0] != "ratio")]
        return record(database, arm, metrics=by)

    names = (*ev.DEMOS, "freight")
    records = [all_of(d, "R") for d in names] + [record(d, "T", n) for d in names for n in range(3)]
    out = ev.score(records, {})
    assert out["H1"]["found"]["demos"]["R"] == 26  # 29 less 3 ratios
    assert out["H1"]["pass"] and out["H2"]["pass"]
    assert out["H4"]["pass"] is False  # 38 metrics against 0
    records[3]["metrics"].append(metric("year", "sum", "drivers.hired_year"))
    assert ev.score(records, {})["H2"]["pass"] is False


@pytest.mark.parametrize(("base_wrong", "passes"), [(0, False), (3, True)])
def test_h3b_needs_a_higher_f1(base_wrong, passes):
    keys = {"npd": key(*[("t", f"c{i}", "p") for i in range(10)])}
    right = [join("t", f"c{i}", "p") for i in range(8)]
    wrong = [join("t", f"w{i}", "p") for i in range(base_wrong)]
    out = ev.score([record("npd", "R", joins=right), record("npd", "base", joins=right + wrong)], keys)
    assert out["H3b"]["pass"] is passes  # F1 16/18 against 16/18 and 16/21


def test_h3b_fails_when_the_recall_falls():
    keys = {"npd": key(*[("t", f"c{i}", "p") for i in range(10)])}
    right = [join("t", f"c{i}", "p") for i in range(8)]
    wrong = [join("t", f"w{i}", "p") for i in range(20)]
    out = ev.score([record("npd", "R", joins=right[:7]), record("npd", "base", joins=right + wrong)], keys)
    assert out["H3b"]["R"]["f1"] > out["H3b"]["base"]["f1"] + 0.05
    assert out["H3b"]["pass"] is False


def test_h5_names_each_change_that_is_no_ratio_and_no_suggestion():
    a, b = metric("a", "sum", "t.x"), metric("b", "count", "t")
    rules = record("freight", "R", joins=[join("t", "k", "p")], metrics=[a, b])
    good = record("freight", "RM", joins=[join("t", "k", "p"), join("t", "j", "p", True)],
                  metrics=[{**a, "label": "Better"}, b, ratio("r", "a", "b")])
    assert ev.model_step(rules, good) == []
    bad = record("freight", "RM", joins=[join("t", "j", "p")], metrics=[a, metric("c", "avg", "t.x")],
                 time_fields={"t": "d"})
    assert [line.split(":")[0] for line in ev.model_step(rules, bad)] == [
        "formula lost", "formula added", "join lost", "join added, not as a suggestion",
        "time fields differ"]
    assert ev.score([rules, good], {})["H5"]["pass"] is None  # only one database
    assert ev.score([rules, bad], {})["H5"]["pass"] is False


def test_h6_pools_the_databases_of_each_run():
    keys = {d: key(("t", "good", "p")) for d in ev.JOIN_DATABASES}
    records = [record(d, "RM", n, joins=[join("t", "good", "p", True)]
                      + [join("t", f"bad{i}", "p", True) for i in range(n)])
               for d in ev.JOIN_DATABASES for n in range(3)]
    out = ev.score(records, keys)["H6"]
    assert out == {"pass": True, "right": [5, 5, 5], "suggested": [5, 10, 15]}  # median 0.5
    assert ev.score(records[:-1], keys)["H6"]["suggested"] == [5, 10]


def test_the_reported_numbers():
    keys = {"npd": key(("t", "a", "p"), composite=[("t", ["a", "b"], "p"), ("u", ["a", "b"], "p")])}
    both = {**join("t", "a", "p"), "from_columns": ["a", "b"], "to_columns": ["a", "b"]}
    roles = {"t.fee": "money", "t.price": "rate", "t.no": "technical", "t.on": "other", "t.q": "quantity",
             "t.z": "duration"}
    kinds = {"t.fee": "money", "t.price": "price", "t.no": "identifier", "t.on": "flag", "t.q": "money",
             "t.z": "", "t.key": "identifier"}
    out = ev.score([record("npd", "R", joins=[join("t", "a", "p"), both], roles=kinds,
                           unknown_words=[{"word": "z", "columns": ["t.z"]}])], keys, roles)["reported"]
    assert out["roles"] == {"R": {"right": 4, "wrong": 1, "unknown": 1, "columns": 6}}
    assert out["joins of more columns, missed by R"] == {"npd": 1}
    assert out["unknown words"] == {"npd": 1}
    assert out["joins"]["npd"]["R"]["proposed"] == 1  # a join of two columns is not scored


def test_mixed_code_and_missing_runs_are_problems():
    out = ev.score([record("freight", "R"), {**record("hr", "R"), "code": "other"},
                    record("freight", "T")], {})
    assert out["problems"] == ["the new code has 2 versions in these files",
                               "T freight has 1 runs, not 3"]
    assert "NOT DECIDED" in ev.show(out)


def test_an_arm_runs_only_on_its_own_code():
    with pytest.raises(SystemExit, match="other version"):
        ev.check_arm("T", "ollama/x")
    with pytest.raises(SystemExit, match="local model"):
        ev.check_arm("RM", "gpt-4o")


def test_the_role_template_leaves_out_the_keys(load, tmp_path):
    made, _ = load({"dump.sql": POSTGRES})
    (tmp_path / "out.key.json").write_text(json.dumps(made))
    path = tmp_path / "roles.yaml"
    assert ev.write_role_template("out", tmp_path, path) == 1
    assert "field.depth: null" in path.read_text()
    with pytest.raises(SystemExit, match="1 columns have no role"):
        ev.read_roles(path)
    with pytest.raises(FileExistsError):
        ev.write_role_template("out", tmp_path, path)


@pytest.mark.parametrize("arm", ["R", "RW"])
def test_a_run_without_a_model_configures_no_provider(arm, tmp_path, monkeypatch):
    from living_reports.harness import providers

    for name in ("LR_SMALL_MODEL", "OPENAI_API_KEY", "OLLAMA_HOST", "LR_OLLAMA_BASE_URL"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setattr(providers, "_make_backend", lambda p: pytest.fail("a model was called"))
    monkeypatch.setattr(ev, "wordnet_role", lambda: lambda word: "quantity")
    ev.build("freight", tmp_path)
    out = ev.run_one(arm, "freight", 0, tmp_path, None)
    assert out["calls"] == 0 and out["model"] is None
    assert ev.os.environ["OPENAI_API_KEY"] == "x" and "LR_SOURCES" not in ev.os.environ
    assert out["roles"]["shipments.freight_charge"] == "money"
    assert out["roles"]["vehicles.carrier_id"] == "identifier"


def test_mysql_number_types_stay_numbers(load):
    declared = {
        "a": "int(10) unsigned", "b": "bigint(20) unsigned zerofill", "c": "mediumint(9)",
        "d": "mediumint(8) unsigned", "e": "tinyint(3) unsigned", "f": "decimal(10,2) unsigned",
        "g": "double unsigned", "h": "float(8,2)", "i": "double(10,3)", "j": "double precision",
        "k": "float", "l": "numeric(6,1) unsigned zerofill", "m": "smallint(5) UNSIGNED",
        "n": "float(8,2) unsigned", "o": "decimal", "p": "int(4) signed"}
    body = ", ".join(f"`{n}` {t} NOT NULL" for n, t in declared.items())
    key, q = load({"dump.sql": f"CREATE TABLE `t` ({body}) ENGINE=InnoDB;\n"
                               f"INSERT INTO `t` VALUES ({', '.join(['7'] * len(declared))});"})
    types = dict(q("SELECT column_name, data_type FROM duckdb_columns() WHERE NOT internal"))
    assert [n for n, t in types.items() if t == "VARCHAR"] == [] and len(types) == len(declared)
    assert types["f"] == "DECIMAL(10,2)" and types["h"] in ("FLOAT", "DOUBLE")
    assert "columns read as text, because DuckDB has no such type" not in key["counts"]
    assert key["counts"]["values that do not fit their type"] == 0


def test_a_type_that_becomes_text_is_counted(load):
    key, q = load({"dump.sql": "CREATE TABLE t (a strange_type(1,2), b varchar(9), c json, d int);"
                               "CREATE TABLE u (e geometry_x);"})
    assert key["counts"]["columns read as text, because DuckDB has no such type"] == 2


def test_the_base_arm_compares_numbers_as_numbers(tmp_path):
    from living_reports.sources.registry import reset_sources

    path = tmp_path / "mix.duckdb"
    with duckdb.connect(str(path)) as con:
        con.execute("CREATE TABLE parents AS SELECT r::DOUBLE AS parent_id FROM range(50) x(r)")
        con.execute("CREATE TABLE kids AS SELECT r AS kid_no, r % 50 AS parent_id FROM range(500) x(r)")
        con.execute("CREATE TABLE shops AS SELECT 'S' || r AS shop_id FROM range(9) x(r)")
        con.execute("CREATE TABLE sales AS SELECT 'S' || r % 9 AS shop_id FROM range(99) x(r)")
    with mock.patch.dict(os.environ):
        ev.set_environment("mix", path, tmp_path / "lr", None)
        reset_sources()
        found = ev.join_ends(ev.run_base("mix")["joins"])
        reset_sources()
    assert {("kids", "parent_id", "parents"), ("sales", "shop_id", "shops")} <= found


def test_a_run_that_fails_is_a_result_and_the_next_database_runs(tmp_path, monkeypatch, capsys):
    for name in ("freight", "chinook"):
        (tmp_path / f"{name}.duckdb").touch()

    def run_discover(source_id, draft=None):
        if source_id == "src_freight":
            raise ValueError("a secret name")
        return {"joins": [], "metrics": [], "unknown_words": [], "error": "", "note": "",
                "seconds": 1, "calls": 0, "input_tokens": 0, "output_tokens": 0}

    monkeypatch.setattr(ev, "run_discover", run_discover)
    monkeypatch.setattr(ev, "column_roles", lambda *a: {})
    monkeypatch.setattr(sys, "argv", [
        "discovery", "run", "R", "--work", str(tmp_path), "--out", str(tmp_path / "out"),
        "--databases", "freight", "chinook"])
    ev.main()
    bad, good = (json.loads((tmp_path / "out" / f"{n}.R.0.json").read_text())
                 for n in ("freight", "chinook"))
    assert bad["error"] == "ValueError" and bad["joins"] == bad["metrics"] == []
    assert (bad["database"], bad["arm"], bad["run"]) == ("freight", "R", 0)
    assert good["error"] == "" and "secret" not in json.dumps(bad) + capsys.readouterr().out
    assert ev.score([bad, good], {})


def test_an_absent_model_still_stops_the_eval(tmp_path, monkeypatch):
    from living_reports.harness.llm import ModelUnavailable

    def run_discover(source_id, draft=None):
        raise ModelUnavailable("no model")

    monkeypatch.setattr(ev, "run_discover", run_discover)
    with pytest.raises(ModelUnavailable):
        ev.run_one("RM", "freight", 0, tmp_path, "ollama/x")
