"""The discovery eval: does code propose better joins and metrics than a model does?

The plan is docs/living-reports-evals/discovery-eval-preregistration.md. There are three steps:

- ``build`` writes each database, without its declared keys, and its answer key into a work folder.
- ``run`` writes one JSON file for each database, arm and run: what discovery proposed.
- ``score`` reads these files and the answer keys, and gives a result for each hypothesis.

Run: python living_reports/evals/discovery.py run R --work work --out results

Arms ``T`` and ``base`` measure the older code (``BASELINE``). Unpack that commit with
``git archive``, set PYTHONPATH to its folder, and start this file by its path. ``run`` refuses an
arm on the wrong version. The build step prints no name and no value of a database that ``--npd``
loads: only counts.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import statistics
import tempfile
import time
import traceback
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from unittest import mock

import duckdb
import yaml

BASELINE = "5c5efc9"
DEMOS = ("retail", "fraud", "hr")
METRIC_SETS = {"demos": DEMOS, "freight": ("freight",)}
JOIN_DATABASES = ("freight", "adventureworks", "northwind", "chinook", "npd")
DATABASES = (*DEMOS, *JOIN_DATABASES)
# T: the model drafts. base: the name rules and the 95% value match of the same commit, no model.
OLD_ARMS = ("T", "base")
NEW_ARMS = ("R", "RM", "RW")
MODEL_ARMS = ("T", "RM")
ROLES = ("money", "quantity", "duration", "rate", "technical", "other")
MATCH = 0.95

Join = tuple[str, str, str]  # from table, from column, to table


# The answer keys ----------------------------------------------------------------------

FREIGHT_TABLES = {
    "regions": "SELECT 500+r region_id, 'Region '||r region_name FROM range(6) x(r)",
    "customers": """SELECT 'K'||r customer_id, 'Customer '||r customer_name, 500+r%6 region_id,
        ['Retail','Industry','Public'][1+r%3] segment FROM range(900) x(r)""",
    "depots": "SELECT 'D'||r depot_id, 'City '||(r%20) city, r%6 region_id FROM range(130) x(r)",
    "carriers": "SELECT r carrier_id, 'Carrier '||r carrier_name FROM range(12) x(r)",
    "vehicles": """SELECT 'V'||r id, ['Van','Truck','Trailer'][1+r%3] vehicle_type,
        r%12 carrier_id FROM range(260) x(r)""",
    "drivers": """SELECT 7000+r driver_id, 'D'||(r%130) depot_id, 1995+r%25 hired_year
        FROM range(340) x(r)""",
    "services": """SELECT ['EXP','STD','ECO','COLD'][1+r] service_code,
        ['Express','Standard','Economy','Cold chain'][1+r] service_name FROM range(4) x(r)""",
    "shipments": """SELECT 'SH'||r shipment_id,
        DATE '2024-01-01'+CAST(r%730 AS INTEGER) shipped_on, 'K'||(r*7%900) customer_id,
        'K'||(r*11%900) consignee, 'D'||(r%130) depot_id, 'D'||((r+3)%130) return_depot_id,
        'V'||(r*3%260) vehicle_id, ['EXP','STD','ECO','COLD'][1+r%4] service_code,
        CAST(20+r%300 AS DOUBLE) weight_kg, 15.5+(r%90) freight_charge, 9.0+(r%60) delivery_cost,
        CAST(r%5=0 AS INTEGER) is_late, 'n' legacy_flag FROM range(40000) x(r)""",
    "invoices": """SELECT 'I'||r invoice_no, 'SH'||r shipment_id, r seq_no,
        15.5+(r%90) billed_amount, CAST(1+r%28 AS INTEGER) payment_days FROM range(30000) x(r)""",
    "incidents": """SELECT 1+r incident_no,
        CASE WHEN r%10=0 THEN 'X'||r ELSE 'SH'||(r*13) END shipment_id, r seq_no,
        7000+r%340 reported_by, ['Damage','Loss','Delay'][1+r%3] cause, 10.0+r%400 claim_cost
        FROM range(2500) x(r)""",
    "fuel_logs": """SELECT 'F'||r log_no, 'V'||(r%260) vehicle_id,
        DATE '2024-01-01'+CAST(r%730 AS INTEGER) filled_on, 20.0+r%80 liters,
        30.0+r%120 fuel_cost FROM range(9000) x(r)""",
}
FREIGHT_JOINS: tuple[Join, ...] = (
    ("shipments", "customer_id", "customers"), ("shipments", "depot_id", "depots"),
    ("shipments", "return_depot_id", "depots"), ("shipments", "vehicle_id", "vehicles"),
    ("shipments", "service_code", "services"), ("invoices", "shipment_id", "shipments"),
    ("incidents", "shipment_id", "shipments"), ("drivers", "depot_id", "depots"),
    ("vehicles", "carrier_id", "carriers"), ("fuel_logs", "vehicle_id", "vehicles"),
    ("customers", "region_id", "regions"),
    # No hint in the name:
    ("shipments", "consignee", "customers"), ("incidents", "reported_by", "drivers"),
)
FREIGHT_FORMULAS = (
    ("count", "shipments"), ("sum", "shipments.freight_charge"), ("sum", "shipments.delivery_cost"),
    ("sum", "shipments.weight_kg"), ("avg", "shipments.is_late"), ("sum", "shipments.is_late"),
    ("sum", "invoices.billed_amount"), ("avg", "invoices.payment_days"),
    ("count", "incidents"), ("sum", "incidents.claim_cost"),
    ("sum", "fuel_logs.liters"), ("sum", "fuel_logs.fuel_cost"),
)
# A sum of one of these columns is nonsense. Written by hand from the generators, never from the
# rules under test. ``employee_months`` is the one snapshot table: one row per person and month.
# Its 0/1 columns mark an event in one month, so their sum is a right count.
NO_SUM = {
    "retail": {},
    "fraud": {},
    "hr": {
        "employee_months.salary": "snapshot value",
        "employee_months.absence_days": "snapshot value",
        "employee_months.overtime_hours": "snapshot value",
        "employee_months.absence_rate": "rate",
        "employee_months.performance_rating": "rate",
        "employee_months.engagement_score": "rate",
    },
    "freight": {
        "regions.region_id": "identifier", "customers.region_id": "identifier",
        "depots.region_id": "identifier", "carriers.carrier_id": "identifier",
        "vehicles.carrier_id": "identifier", "drivers.driver_id": "identifier",
        "invoices.seq_no": "identifier", "incidents.seq_no": "identifier",
        "incidents.incident_no": "identifier", "incidents.reported_by": "identifier",
        "drivers.hired_year": "year",
    },
}
# The key of each table whose rows an answer key counts. ``count(sales.sale_id)`` is the same
# number as ``count(sales)``, but not the same formula: it is reported apart, with no pass mark.
ROW_KEYS = {
    "sales.sale_id": "sales", "transactions.txn_id": "transactions",
    "employee_months.record_id": "employee_months", "shipments.shipment_id": "shipments",
    "incidents.incident_no": "incidents",
}


def _filter(spec: dict | None) -> tuple | None:
    if not spec:
        return None
    values = tuple(sorted(map(str, spec.get("values") or [])))
    op = {"in": "eq", "not_in": "ne"}.get(spec["op"], spec["op"]) if len(values) == 1 else spec["op"]
    return spec["member"], op, values


def formula(metric: dict, by_name: dict[str, dict]) -> tuple | None:
    """What a metric computes: the aggregation, the field or dataset, and the filter. A ratio is
    the formulas of its parts. The name, the label and the format do not matter."""
    if ratio := metric.get("ratio"):
        parts = [by_name.get(ratio[k]) for k in ("numerator", "denominator")]
        if None in parts:
            return None
        return ("ratio", *(formula(p, by_name) for p in parts))
    m = metric.get("measure")
    return (m["agg"], m.get("field") or m.get("dataset"), _filter(m.get("filter"))) if m else None


def formulas(metrics: Iterable[dict]) -> set[tuple]:
    metrics = list(metrics)
    by_name = {m["name"]: m for m in metrics}
    return {f for m in metrics if (f := formula(m, by_name))}


def true_formulas(database: str) -> set[tuple]:
    if database == "freight":
        return {(agg, on, None) for agg, on in FREIGHT_FORMULAS}
    from importlib import import_module

    made = import_module(f"living_reports.demos.{database}").METRICS
    return formulas(m.model_dump(mode="json") for m in made)


def rows_counted(found: set[tuple]) -> set[tuple]:
    """The formulas with a count of a table's key as a count of its rows."""
    return {("count", ROW_KEYS[f[1]], f[2])
            if f[0] in ("count", "count_distinct") and f[1] in ROW_KEYS else f for f in found}


def nonsense(database: str, metrics: list[dict]) -> list[dict[str, str]]:
    """The metrics that no reader can use, each with the reason (see the plan)."""
    by_name = {m["name"]: m for m in metrics}
    out = []
    for m in metrics:
        if ratio := m.get("ratio"):
            aggs = [((by_name.get(ratio[k]) or {}).get("measure") or {}).get("agg")
                    for k in ("numerator", "denominator")]
            why = next((f"a ratio with {a} as a part" for a in aggs if a in ("avg", "min", "max")),
                       None)
        else:
            measure = m.get("measure") or {}
            kind = NO_SUM[database].get(measure.get("field") or "")
            why = f"a sum of: {kind}" if measure.get("agg") == "sum" and kind else None
        if why:
            out.append({"database": database, "metric": m["name"], "reason": why})
    return out


# The databases ------------------------------------------------------------------------


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def snake(name: str) -> str:
    parts = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name)
    return parts.lower().replace(" ", "_")


def _key(keys: Iterable[tuple[str, list[str], str]], **more: Any) -> dict[str, Any]:
    """The answer key: joins of one column, and the declared keys of more columns apart."""
    keys = list(keys)
    return {"joins": sorted({(a, cols[0], b) for a, cols, b in keys if len(cols) == 1}),
            "composite": sorted({(a, tuple(cols), b) for a, cols, b in keys if len(cols) > 1}),
            **more}


def _demo(name: str, target: Path) -> dict[str, Any]:
    from living_reports.demos import get_demo
    from living_reports.sources.build import build_duckdb_file

    demo = get_demo(name)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        demo.generate(Path(folder))
        build_duckdb_file(target, demo.tables(Path(folder), 2), demo.keys)
    return _key([])


def _freight(target: Path) -> dict[str, Any]:
    from living_reports.sources.build import build_duckdb_file

    build_duckdb_file(target, FREIGHT_TABLES)
    return _key((a, [c], b) for a, c, b in FREIGHT_JOINS)


def _adventureworks(folder: Path, target: Path) -> dict[str, Any]:
    """``snake.duckdb`` holds the tables with no keys, and ``truth.json`` the removed keys."""
    shutil.copyfile(folder / "snake.duckdb", target)
    truth = json.loads((folder / "truth.json").read_text())
    return _key((snake(a), [snake(c) for c in cols], snake(b)) for a, cols, b, _ in truth)


def _sqlite_type(declared: str) -> str:
    declared = declared.upper()
    if "INT" in declared:
        return "BIGINT"
    if re.search("NUM|DEC|REAL|FLO|DOUB", declared):
        return "DOUBLE"
    return "TIMESTAMP" if "DATE" in declared else "VARCHAR"


def _sqlite(path: Path, target: Path) -> dict[str, Any]:
    """A SQLite file with snake case names and no keys. A binary value becomes null."""
    import pyarrow as pa

    keys: list[tuple[str, list[str], str]] = []
    target.unlink(missing_ok=True)
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as old, duckdb.connect(str(target)) as new:
        old.text_factory = lambda b: b.decode("utf-8", "replace")
        tables = [t for (t,) in old.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for table in tables:
            types = {r[1]: r[2] for r in old.execute(f"PRAGMA table_info({_q(table)})")}
            read = ", ".join(f"CASE typeof({_q(c)}) WHEN 'blob' THEN NULL ELSE CAST({_q(c)} AS TEXT) END"
                             for c in types)
            columns = list(zip(*old.execute(f"SELECT {read} FROM {_q(table)}").fetchall()))
            columns = columns or [()] * len(types)
            new.register("x", pa.table({snake(c): pa.array(v, pa.string())
                                        for c, v in zip(types, columns)}))
            cast = ", ".join(f"TRY_CAST({_q(snake(c))} AS {_sqlite_type(t)}) AS {_q(snake(c))}"
                             for c, t in types.items())
            new.execute(f"CREATE TABLE {_q(snake(table))} AS SELECT {cast} FROM x")
            new.unregister("x")
            parts: dict[int, list] = {}
            for r in old.execute(f"PRAGMA foreign_key_list({_q(table)})"):
                parts.setdefault(r[0], []).append(r)
            keys += [(snake(table), [snake(r[3]) for r in rows], snake(rows[0][2]))
                     for rows in parts.values()]
    return _key(keys)


# SQL dumps ----------------------------------------------------------------------------

_NAME = r'(?:"(?:[^"]|"")+"|\[[^\]]+\]|[\w$]+)'
_QUAL = rf"{_NAME}(?:\s*\.\s*{_NAME})*"
_COLS = r"\(([^()]*)\)"
_PLAIN_TEXT = r"'(?:[^']++|'')*+'"
_ESCAPED_TEXT = r"'(?:[^'\\]++|''|\\.)*+'"
_COMMENT = r"--[^\n]*|/\*.*?\*/"
_DOLLAR = r"\$(?P<tag>\w*)\$.*?\$(?P=tag)\$"
_FLAGS = re.I | re.S
# One statement: everything up to a semicolon that is not in a text, a name, or a comment.
_STATEMENT = {
    False: re.compile(
        rf"""(?:[^;'"$/eE-]++|(?<!\w)[eE]{_ESCAPED_TEXT}|{_PLAIN_TEXT}|"(?:[^"]|"")*+"|{_COMMENT}"""
        rf"""|{_DOLLAR}|[^;])*+(?:;|\Z)""", re.S),
    True: re.compile(
        rf"""(?:[^;'"`/\#-]++|{_ESCAPED_TEXT}|"(?:[^"\\]++|""|\\.)*+"|`[^`]*+`|{_COMMENT}|\#[^\n]*"""
        rf"""|[^;])*+(?:;|\Z)""", re.S),
}
_TOKEN = {
    False: re.compile(
        rf"""(?P<keep>(?<!\w)[eE]{_ESCAPED_TEXT}|{_PLAIN_TEXT}|"(?:[^"]|"")*+"|{_DOLLAR})"""
        rf"""|(?P<comment>{_COMMENT})""", re.S),
    True: re.compile(
        rf"""(?P<bits>\bb'[01]*')|(?P<text>{_ESCAPED_TEXT}|"(?:[^"\\]++|""|\\.)*+")|(?P<name>`[^`]*+`)"""
        rf"""|(?P<comment>{_COMMENT}|\#[^\n]*)|(?P<hex>\b0x[0-9a-fA-F]+\b)"""
        rf"""|(?P<charset>\b_(?:binary|utf8\w*|latin1|ascii)\s*(?=['"]))""", re.S),
}
_MYSQL = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`|\)\s*ENGINE\s*=|(?:MySQL|MariaDB) dump", re.I)
_CREATE = re.compile(
    rf"\s*CREATE\s+(?:(?:GLOBAL|LOCAL|TEMP|TEMPORARY|UNLOGGED)\s+)*TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    rf"({_QUAL})\s*(?=\()", _FLAGS)
_ALTER = re.compile(rf"\s*ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?({_QUAL})\s+(.*)", _FLAGS)
_INSERT = re.compile(
    rf"\s*(?:INSERT\s+(?:IGNORE\s+)?|REPLACE\s+)INTO\s+({_QUAL})\s*(?:{_COLS}\s*)?"
    rf"(?:OVERRIDING\s+\w+\s+VALUE\s*)?VALUES\s*(\(.*)", _FLAGS)
_ON_CONFLICT = re.compile(r"\)\s*ON\s+(?:CONFLICT|DUPLICATE\s+KEY)\b[^']*$", _FLAGS)
_COPY = re.compile(rf"\s*COPY\s+({_QUAL})\s*(?:{_COLS}\s*)?FROM\s+(STDIN|'[^']+')(.*)", _FLAGS)
_COMMENT_ON = re.compile(rf"\s*COMMENT\s+ON\s+(TABLE|COLUMN)\s+({_QUAL})\s+IS\s+({_PLAIN_TEXT})", _FLAGS)
_FOREIGN = re.compile(
    rf"\bFOREIGN\s+KEY\s*(?:{_NAME}\s*)?{_COLS}\s*REFERENCES\s+({_QUAL})\s*(?:{_COLS})?", _FLAGS)
_REFERENCES = re.compile(rf"\bREFERENCES\s+({_QUAL})\s*(?:{_COLS})?", _FLAGS)
_PRIMARY = re.compile(rf"\bPRIMARY\s+KEY\s*(?:USING\s+\w+\s*)?{_COLS}", _FLAGS)
_CONSTRAINT = re.compile(
    r"(?:CONSTRAINT|PRIMARY\s+KEY|FOREIGN\s+KEY|UNIQUE|CHECK|EXCLUDE|LIKE)\b", re.I)
_MYSQL_INDEX = re.compile(rf"(?:(?:FULLTEXT|SPATIAL)\s+)?(?:KEY|INDEX)\s*(?:{_NAME}\s*)?(?:USING\s+\w+\s*)?\(", re.I)
_TYPE_END = re.compile(
    r"\b(?:NOT|NULL|DEFAULT|PRIMARY|UNIQUE|REFERENCES|CHECK|CONSTRAINT|COMMENT|AUTO_INCREMENT|"
    r"COLLATE|CHARACTER\s+SET|CHARSET|GENERATED|IDENTITY|ON|KEY|AS)\b", re.I)
_MYSQL_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "", "b": "\b", "Z": "\x1a",
                  "%": "\\%", "_": "\\_"}
_FEWER_VALUES = re.compile(r"table (.+) has (\d+) columns but (\d+) values were supplied")
_BATCH_ROWS, _BATCH_CHARS = 1000, 1_000_000


def _names(text: str) -> list[str]:
    """The names in a list or in a qualified name, without their quotes."""
    return [n[1:-1].replace('""', '"') if n[0] in '"[' else n for n in re.findall(_NAME, text)]


def _mysql_text(literal: str) -> str:
    quote, body = literal[0], literal[1:-1]
    # An escape or a doubled quote is one character, read once from left to right.
    body = re.sub(rf"\\(.)|{quote}{quote}",
                  lambda m: _MYSQL_ESCAPES.get(m[1], m[1]) if m[1] is not None else quote, body, flags=re.S)
    return _text(body)


def _standard(statement: str, mysql: bool) -> str:
    """The statement without comments and with standard quotes, so that DuckDB can read it."""

    def fix(m: re.Match) -> str:
        kind, found = m.lastgroup, m[0]
        if kind in ("comment", "charset"):
            return " "
        if kind == "text":
            return _mysql_text(found)
        if kind == "name":
            return _q(found[1:-1])
        if kind == "bits":
            return str(int(found[2:-1] or "0", 2))
        return f"'{found}'" if kind == "hex" else found

    text = _TOKEN[mysql].sub(fix, statement).strip().removesuffix(";")
    # A line that starts with a backslash is a command of the psql program.
    return re.sub(r"\A(?:\s*\\[^\n]*(?:\n|\Z))+", "", text).strip()


def _read_text(path: Path) -> str:
    raw = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _statements(text: str, mysql: bool) -> Iterable[tuple[str, str | None]]:
    """Each statement in standard form, with the rows of a ``COPY ... FROM stdin`` block."""
    at = 0
    while at < len(text):
        m = _STATEMENT[mysql].match(text, at)
        at = m.end()
        statement = _standard(m[0], mysql)
        rows = None
        if (copy := _COPY.fullmatch(statement)) and copy[3].upper() == "STDIN":
            start = text.find("\n", at) + 1 or len(text)
            end = re.compile(r"^\\\.\r?$", re.M).search(text, start)
            rows = text[start:end.start() if end else len(text)]
            at = end.end() if end else len(text)
        if statement:
            yield statement, rows


def _items(text: str) -> tuple[list[str], str]:
    """The parts of the first parenthesis, split at its own commas, and the text after it."""
    depth, start, parts = 0, 0, []
    for m in re.finditer(rf"""{_PLAIN_TEXT}|"(?:[^"]|"")*+"|[(),]""", text):
        if m[0] == "(":
            depth += 1
            if depth == 1:
                start = m.end()
        elif m[0] == ")" or (m[0] == "," and depth == 1):
            depth -= m[0] == ")"
            if depth <= 1 and (depth == 0 or m[0] == ","):
                parts.append(text[start:m.start()].strip())
                start = m.end()
            if depth == 0:
                return [p for p in parts if p], text[m.end():]
    return [p for p in parts if p], ""


def _duckdb_type(con: duckdb.DuckDBPyConnection, declared: str, mysql: bool) -> str | None:
    """The type in DuckDB. ``None``: DuckDB has no such type, so the column is read as text."""
    from sqlglot import exp
    from sqlglot.errors import SqlglotError

    base = declared.strip().lower()
    if re.match(r"(?:small|big)?serial|year\b|bit\s*(?:\(\s*1\s*\))?$", base):
        return "BIGINT"
    if re.match(r"(?:small)?money\b", base):
        return "DECIMAL(19, 4)"
    try:
        found = exp.DataType.build(declared, dialect="mysql" if mysql else "postgres").sql("duckdb")
        # MySQL: a display width, a sign of a number that is no integer, and MEDIUMINT.
        found = re.sub(r"(INT\w*)\(\d+\)", r"\1", found)
        found = re.sub(r"\AU(?=DECIMAL|DOUBLE|FLOAT|REAL)", "", found)
        found = re.sub(r"\A(DOUBLE|FLOAT|REAL)\(.*\)", r"\1", found)
        found = re.sub(r"\AU?MEDIUMINT\b", "INTEGER", found)
        if found.startswith(("ENUM", "JSON")):
            return "VARCHAR"
        con.execute(f"SELECT CAST(NULL AS {found})")
        return found
    except (SqlglotError, duckdb.Error, ValueError):
        return None


class _Dump:
    """The tables, keys, comments and rows of a folder of SQL and CSV files."""

    def __init__(self, con: duckdb.DuckDBPyConnection, mysql: bool, scratch: str):
        self.con, self.mysql, self.scratch = con, mysql, scratch
        self.tables: dict[str, tuple[str, dict[str, str]]] = {}  # lower name -> name, columns
        self.primary: dict[str, list[str]] = {}
        self.foreign: list[tuple[str, list[str], str]] = []
        self.targets: list[tuple[str, list[str]]] = []  # the columns that a foreign key names
        self.comments: list[tuple[list[str], str]] = []
        self.files: dict[str, tuple[str, str | None]] = {}  # CSV file name -> table, columns
        self.count: Counter[str] = Counter()

    def define(self, statement: str) -> bool:
        """Read a statement that says something about the schema. False: it does not."""
        if m := _CREATE.match(statement):
            self._table(_names(m[1])[-1], statement[m.end():])
        elif m := _ALTER.fullmatch(statement):
            table, rest = _names(m[1])[-1], m[2]
            before = len(self.foreign), len(self.primary)
            self._keys(table, rest)
            return before != (len(self.foreign), len(self.primary))
        elif m := _COMMENT_ON.match(statement):
            names = _names(m[2])[-1 if m[1].upper() == "TABLE" else -2:]
            self.comments.append((names, m[3]))
        else:
            return False
        return True

    def _foreign(self, table: str, columns: list[str], to: str, to_columns: str | None) -> None:
        self.foreign.append((table, columns, _names(to)[-1]))
        self.targets.append((_names(to)[-1], _names(to_columns or "")))

    def _keys(self, table: str, text: str) -> None:
        for f in _FOREIGN.finditer(text):
            self._foreign(table, _names(f[1]), f[2], f[3])
        if p := _PRIMARY.search(text):
            self.primary[table.lower()] = _names(p[1])

    def _table(self, table: str, text: str) -> None:
        if table.lower() in self.tables:
            self.count["repeated tables, not read again"] += 1
            return
        items, tail = _items(text)
        columns: dict[str, str] = {}
        for item in items:
            if _CONSTRAINT.match(item) or (self.mysql and _MYSQL_INDEX.match(item)):
                self._keys(table, item)
                continue
            m = re.match(_NAME, item)
            if m is None:
                continue
            name, rest = _names(m[0])[0], item[m.end():]
            bare = re.sub(_PLAIN_TEXT, "''", rest)
            end = _TYPE_END.search(bare)
            made = _duckdb_type(self.con, bare[:end.start()] if end else bare, self.mysql)
            self.count["columns read as text, because DuckDB has no such type"] += made is None
            columns[name] = made or "VARCHAR"
            if ref := _REFERENCES.search(bare):
                self._foreign(table, [name], ref[1], ref[2])
            if re.search(r"\bPRIMARY\s+KEY\b", bare, re.I):
                self.primary[table.lower()] = [name]
            if note := re.search(rf"\bCOMMENT\s+({_PLAIN_TEXT})\s*$", rest, re.I):
                self.comments.append(([table, name], note[1]))
        if not columns:
            self.count["tables with no columns"] += 1
            return
        if note := re.search(rf"\bCOMMENT\s*=?\s*({_PLAIN_TEXT})", tail, re.I):
            self.comments.append(([table], note[1]))
        self.con.execute(f"CREATE TABLE {_q(table)} ({', '.join(f'{_q(c)} VARCHAR' for c in columns)})")
        self.tables[table.lower()] = table, columns

    def _into(self, table: str, columns: str | None) -> str | None:
        if table.lower() not in self.tables:
            return None
        name, _ = self.tables[table.lower()]
        cols = f" ({', '.join(map(_q, _names(columns)))})" if columns else ""
        return f"INSERT INTO {_q(name)}{cols}"

    def insert(self, batch: list[tuple[str, str]]) -> None:
        """Statements with one target as one statement; if that fails, each one alone."""
        if not batch:
            return
        into, rows = batch[0][0], ", ".join(rows for _, rows in batch)
        try:
            try:
                self.con.execute(f"{into} VALUES {rows}")
            except duckdb.BinderException as error:
                short = _FEWER_VALUES.search(str(error))
                if not short or int(short[3]) >= int(short[2]):
                    raise
                # PostgreSQL fills the first columns and leaves the rest null.
                first = list(self.tables[short[1].lower()][1])[:int(short[3])]
                self.con.execute(f"{into} ({', '.join(map(_q, first))}) VALUES {rows}")
        except duckdb.Error:
            if len(batch) == 1:
                self.count["insert statements that failed"] += 1
                return
            for one in batch:
                self.insert([one])

    def fill(self, statements: Iterable[tuple[str, str | None]]) -> None:
        batch: list[tuple[str, str]] = []
        size = 0
        for statement, block in statements:
            if m := _INSERT.fullmatch(statement):
                into = self._into(_names(m[1])[-1], m[2])
                if into is None:
                    self.count["insert statements with no table"] += 1
                    continue
                if batch and (batch[0][0] != into or len(batch) >= _BATCH_ROWS
                              or size > _BATCH_CHARS):
                    self.insert(batch)
                    batch, size = [], 0
                batch.append((into, _ON_CONFLICT.sub(")", m[3])))
                size += len(m[3])
            elif m := _COPY.fullmatch(statement):
                table = _names(m[1])[-1]
                if block is None:
                    self.files[Path(m[3].strip("'")).name.lower()] = table, m[2]
                else:
                    self._copy(table, m[2], m[4], block)
            else:
                self.count["other statements skipped"] += 1
        self.insert(batch)

    def _copy(self, table: str, columns: str | None, options: str, block: str) -> None:
        into = self._into(table, columns)
        if into is None:
            self.count["copy blocks with no table"] += 1
            return
        width = len(_names(columns)) if columns else len(self.tables[table.lower()][1])
        is_csv = re.search(r"\bCSV\b", options, re.I)
        header = bool(is_csv and re.search(r"\bHEADER\b", options, re.I))
        names = ", ".join(f"'c{i}': 'VARCHAR'" for i in range(width))
        style = ("delim=',', quote='\"', escape='\"', nullstr=''" if is_csv
                 else "delim='\t', quote='', escape='', nullstr='\\N'")
        # The text format writes a tab, a line end and a backslash as an escape.
        value = (lambda c: c) if is_csv else (lambda c: (
            f"replace(replace(replace(replace(replace({c}, '\\\\', chr(1)), '\\t', chr(9)), "
            f"'\\n', chr(10)), '\\r', chr(13)), chr(1), '\\')"))
        with tempfile.TemporaryDirectory(dir=self.scratch) as folder:
            path = Path(folder) / "rows"
            path.write_text(block, encoding="utf-8", newline="")
            try:
                if block.strip("\r\n"):
                    self.con.execute(
                        f"{into} SELECT {', '.join(value(f'c{i}') for i in range(width))} "
                        f"FROM read_csv({_text(str(path))}, auto_detect=false, header={header}, "
                        f"columns={{{names}}}, {style})")
            except duckdb.Error:
                self.count["copy blocks that failed"] += 1

    def csv_file(self, path: Path) -> None:
        """A CSV file whose name is a table, or that a COPY statement names."""
        stem = re.sub(r"\.(?:csv|tsv)(?:\.gz)?$", "", path.name, flags=re.I)
        table, columns = self.files.get(path.name.lower(), (stem, None))
        into = self._into(table, columns)
        if into is None:
            self.count["CSV files with no table"] += 1
            return
        name, known = self.tables[table.lower()]
        wanted = _names(columns) if columns else list(known)
        read = f"read_csv({_text(str(path))}, all_varchar=true, nullstr=['', 'NULL', '\\N'], header="
        try:
            first = self.con.execute(f"SELECT * FROM {read}false) LIMIT 1").fetchone() or ()
            head = [str(v).strip() for v in first]
            lower = {c.lower(): c for c in known}
            if head and all(h.lower() in lower for h in head):
                cols = ", ".join(_q(lower[h.lower()]) for h in head)
                self.con.execute(f"INSERT INTO {_q(name)} ({cols}) SELECT * FROM {read}true)")
            elif len(head) == len(wanted):
                self.con.execute(f"{into} SELECT * FROM {read}false)")
            else:
                self.count["CSV files that do not fit their table"] += 1
        except duckdb.Error:
            self.count["CSV files that failed"] += 1

    def write(self, target: Path) -> dict[str, Any]:
        """The typed tables with no keys in ``target``; returns the answer key and the counts."""
        self.con.execute(f"ATTACH {_text(str(target))} AS made")
        rows = lost = 0
        for name, columns in self.tables.values():
            cast = {c: f"TRY_CAST({_q(c)} AS {t})" for c, t in columns.items()}
            self.con.execute(f"CREATE TABLE made.{_q(name)} AS SELECT "
                             + ", ".join(f"{v} AS {_q(c)}" for c, v in cast.items())
                             + f" FROM {_q(name)}")
            n, gone = self.con.execute(
                "SELECT count(*), " + " + ".join(f"count({_q(c)}) - count({v})"
                                                 for c, v in cast.items())
                + f" FROM {_q(name)}").fetchone()
            rows, lost = rows + n, lost + gone
            self.count["tables with no rows"] += n == 0

        def real(table: str, columns: list[str]) -> list[str] | None:
            if table.lower() not in self.tables:
                return None
            known = {c.lower(): c for c in self.tables[table.lower()][1]}
            found = [known.get(c.lower()) for c in columns]
            return None if None in found else found

        keys = []
        for table, columns, to in self.foreign:
            cols = real(table, columns)
            if cols is None or to.lower() not in self.tables:
                self.count["foreign keys to a table or column that is not there"] += 1
                continue
            keys.append((self.tables[table.lower()][0], cols, self.tables[to.lower()][0]))
        for names, text in self.comments:
            if real(names[0], names[1:]) is None:
                continue
            table, on = self.tables[names[0].lower()][0], real(names[0], names[1:])
            kind = "COLUMN" if on else "TABLE"
            self.con.execute(f"COMMENT ON {kind} made.{'.'.join(map(_q, (table, *on)))} IS {text}")
        self.con.execute("DETACH made")
        key = _key(keys, key_columns=sorted(
            {f"{t}.{c}" for t, cols, _ in keys for c in cols}
            | {f"{self.tables[t.lower()][0]}.{c}" for t, cols in (*self.primary.items(), *self.targets)
               for c in real(t, cols) or []}))
        counts = {"tables": len(self.tables), "rows": rows, "keys of one column": len(key["joins"]),
                  "keys of more columns": len(key["composite"]),
                  "values that do not fit their type": lost,
                  **{k: n for k, n in sorted(self.count.items()) if n}}
        return {**key, "counts": counts}


def _only_files_of(con: duckdb.DuckDBPyConnection, folders: list[Path], target: Path) -> None:
    """The rows of a dump run as SQL, so they must not reach another file or the network."""
    con.execute(f"SET allowed_directories = [{', '.join(_text(str(f)) for f in folders)}]")
    own = [f"{target}{end}" for end in ("", ".wal", ".wal.checkpoint", ".wal.recovery")]
    con.execute(f"SET allowed_paths = [{', '.join(map(_text, own))}]")
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")


def load_sql(folder: Path, target: Path, pattern: str = "*", dialect: str = "auto") -> dict[str, Any]:
    """A folder of SQL dumps and CSV files as a DuckDB file with no declared key.

    Returns the answer key, with ``counts`` for a person. It prints nothing, and an error names
    only its type, because the names and the rows of an unread database must stay unread.
    """
    files = sorted(p for p in folder.rglob(pattern) if p.is_file())
    names = {p: p.name.lower().removesuffix(".gz") for p in files}
    texts = [_read_text(p) for p in files if names[p].endswith(".sql")]
    tables = [p for p in files if names[p].endswith((".csv", ".tsv"))]
    mysql = dialect == "mysql" or (dialect == "auto" and any(map(_MYSQL.search, texts)))
    target.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as scratch, duckdb.connect() as con:
        _only_files_of(con, [folder, Path(scratch)], target)
        dump = _Dump(con, mysql, scratch)
        rest = [s for text in texts for s in _statements(text, mysql) if not dump.define(s[0])]
        dump.fill(rest)
        if dump.tables:
            for path in tables:
                dump.csv_file(path)
        else:  # only CSV files: DuckDB finds the types
            for path in tables:
                name = re.sub(r"\.(?:csv|tsv)$", "", path.name.removesuffix(".gz"), flags=re.I)
                con.execute(f"CREATE TABLE {_q(name)} AS SELECT * FROM read_csv({_text(str(path))})")
                dump.tables[name.lower()] = name, {
                    r[0]: r[1] for r in con.execute(f"DESCRIBE {_q(name)}").fetchall()}
        return dump.write(target)


def build(name: str, work: Path, data: Path | None = None, npd: Path | None = None,
          pattern: str = "*", dialect: str = "auto") -> dict[str, Any]:
    """Write ``<name>.duckdb`` and ``<name>.key.json`` into ``work``; returns the key."""
    work.mkdir(parents=True, exist_ok=True)
    target = work / f"{name}.duckdb"
    if name in ("adventureworks", "northwind", "chinook") and data is None:
        raise SystemExit(f"{name} needs --data, the folder with aw/ and pub/")
    if name in DEMOS:
        key = _demo(name, target)
    elif name == "freight":
        key = _freight(target)
    elif name == "adventureworks":
        key = _adventureworks(data / "aw", target)
    elif name == "npd":
        if npd is None:
            raise SystemExit("npd needs --npd, the folder with its SQL files")
        try:
            key = load_sql(npd, target, pattern, dialect)
        except Exception as error:  # its text can hold a name
            at = [f.lineno for f in traceback.extract_tb(error.__traceback__) if f.filename == __file__]
            raise SystemExit(f"npd: {type(error).__name__} at line {at[-1]} of this script") from None
    else:
        key = _sqlite(data / "pub" / f"{name}.sqlite", target)
    (work / f"{name}.key.json").write_text(json.dumps(key, indent=1))
    return key


# The run ------------------------------------------------------------------------------


def _package() -> Path:
    from living_reports import config

    return Path(config.__file__).parent


def code_version() -> str:
    """A hash of the discovery code that runs, so that a result names what it measured."""
    digest = hashlib.sha256()
    for path in sorted((_package() / "discovery").glob("*")):
        if path.suffix in (".py", ".yaml"):
            digest.update(path.name.encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:12]


def check_arm(arm: str, model: str | None) -> None:
    old = not (_package() / "discovery" / "rules.py").exists()
    if (arm in OLD_ARMS) != old:
        raise SystemExit(
            f"Arm {arm} measures {'the code of ' + BASELINE if arm in OLD_ARMS else 'the new code'}, "
            "and PYTHONPATH gives the other version.")
    if arm in MODEL_ARMS and not (model or "").startswith("ollama/"):
        raise SystemExit(f"Arm {arm} needs --model ollama/<name>: a local model.")


def set_environment(source_id: str, database: Path, folder: Path, model: str | None) -> None:
    """Only the settings of this eval. No cloud key stays, and without a model no provider is
    configured, so ``providers.generate`` returns before it opens a connection."""
    for name in list(os.environ):
        if name.startswith("LR_") and name != "LR_OLLAMA_BASE_URL" or name in (
                "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY"):
            del os.environ[name]
    if model is None:
        for name in ("LR_OLLAMA_BASE_URL", "OLLAMA_HOST"):
            os.environ.pop(name, None)
    else:
        os.environ["LR_SMALL_MODEL"] = model
    os.environ |= {
        "LR_DATA_DIR": str(folder), "LR_DEMO": "orders",
        # Arm RM measures the join suggestions, which are off by default since that result.
        "LR_DISCOVERY_SUGGEST_JOINS": "true",
        "LR_SOURCES": json.dumps({source_id: {"kind": "duckdb", "path": str(database)}}),
    }


def proposed(views: Iterable[Any]) -> dict[str, Any]:
    """The pending proposals (``list_pending``) as plain data."""
    out: dict[str, Any] = {"joins": [], "metrics": [], "time_fields": {}}
    for v in views:
        p = v.proposal.change.payload
        if v.kind == "Relationship":
            out["joins"].append({
                **{k: p[k] for k in ("from_dataset", "from_columns", "to_dataset", "to_columns")},
                "suggested": bool(getattr(v.probe, "suggested", False)),
                "match": getattr(v.probe, "match", None)})
        elif v.kind == "MetricBinding":
            out["metrics"].append({k: p.get(k) for k in (
                "name", "label", "format", "measure", "ratio", "better")})
        elif v.kind == "Dataset" and p["time_field"]:
            out["time_fields"][v.node_id] = p["time_field"]
    return out


def run_discover(source_id: str, draft: Any = None) -> dict[str, Any]:
    """One discovery run on a new store. A model that gives no valid draft is a result: nothing
    is proposed. A model that does not answer at all is a fault of the setup, and it is raised."""
    from living_reports.discovery import run as discovery
    from living_reports.harness.builder import AskContext
    from living_reports.harness.llm import InvalidModelOutput, turn_cost
    from living_reports.reports.store import ReportStore
    from living_reports.store import get_store

    store = get_store()
    ctx = AskContext(store=store, reports=ReportStore(store), source_id=source_id, user="eval")
    started = time.monotonic()
    error, made = "", None
    try:
        made = discovery.discover(source_id, ctx, draft=draft)
    except InvalidModelOutput:
        error = "the model gave no valid draft"
    seconds = time.monotonic() - started
    cost = turn_cost(ctx.turn_id)
    return {
        **proposed(discovery.list_pending(store)),
        "unknown_words": [w.model_dump() for w in getattr(made, "unknown_words", [])],
        "dropped": [d.model_dump() for d in made.dropped] if made else [],
        "note": getattr(made, "note", ""), "error": error, "seconds": round(seconds, 2),
        "calls": cost.calls, "input_tokens": cost.input_tokens, "output_tokens": cost.output_tokens,
    }


def run_base(source_id: str) -> dict[str, Any]:
    """The joins of the older name rules whose target holds at least 95% of the values."""
    from living_reports.discovery.candidates import relationship_candidates
    from living_reports.discovery.probe import measure_keys
    from living_reports.sources import rows_of
    from living_reports.sources.registry import source_for

    source = source_for(source_id)
    started = time.monotonic()
    joins = []
    catalog = measure_keys(source.introspect(), source)
    numeric = {(t.name, c.name) for t in catalog.tables for c in t.columns
               if c.type in ("integer", "decimal")}
    for c in relationship_candidates(catalog):
        a, x, b, y = map(_q, (c.from_dataset, c.from_columns[0], c.to_dataset, c.to_columns[0]))
        ends = {(c.from_dataset, c.from_columns[0]), (c.to_dataset, c.to_columns[0])}
        # Numbers as numbers: 1 and 1.0 are one key, but not one text.
        cast = "" if ends <= numeric else "::VARCHAR"
        values, held = rows_of(source.run(
            f"SELECT count(*), count(*) FILTER (x IN (SELECT {y}{cast} FROM {b})) "
            f"FROM (SELECT DISTINCT {x}{cast} x FROM {a}) WHERE x IS NOT NULL",
            timeout_s=120))[0]
        if values and held >= MATCH * values:
            joins.append({**c.model_dump(include={"from_dataset", "from_columns", "to_dataset",
                                                  "to_columns"}),
                          "suggested": False, "match": held / values})
    return {"joins": joins, "metrics": [], "time_fields": {}, "unknown_words": [], "dropped": [],
            "note": "", "error": "", "seconds": round(time.monotonic() - started, 2),
            "calls": 0, "input_tokens": 0, "output_tokens": 0}


def wordnet_role() -> Callable[[str], str | None]:
    """A role for one word from the main sense of its noun in WordNet."""
    try:
        from nltk.corpus import wordnet

        wordnet.ensure_loaded()
    except (ImportError, LookupError):
        raise SystemExit("Arm RW needs nltk and its WordNet data, which are not part of Folio: "
                         "pip install nltk, then python -m nltk.downloader wordnet") from None
    roots = {role: {wordnet.synset(s) for s in names} for role, names in {
        "money": ("cost.n.01", "payment.n.01", "financial_gain.n.01", "financial_loss.n.01",
                  "sum.n.01", "value.n.03", "charge.n.03", "price.n.02"),
        "duration": ("duration.n.01", "time_unit.n.01", "time_period.n.01"),
        "quantity": ("unit_of_measurement.n.01", "weight.n.01", "magnitude.n.01"),
    }.items()}

    def role(word: str) -> str | None:
        for sense in wordnet.synsets(word, pos="n")[:1]:
            above = {sense, *sense.closure(lambda s: s.hypernyms())}
            return next((r for r, tops in roots.items() if above & tops), None)
        return None

    return role


def column_roles(source_id: str, joins: list[dict], answers: dict[str, str] | None = None
                 ) -> dict[str, str]:
    """What the rules take each numeric column for, and "" for one that they do not know.

    ``joins`` are the proposed ones: their columns are identifiers. ``answers`` gives a role to a
    word, as an owner does on the model page."""
    from living_reports.discovery.probe import measure_keys
    from living_reports.discovery.rules import reading
    from living_reports.discovery.words import load_words
    from living_reports.sources.registry import source_for

    source, words = source_for(source_id), load_words(answers)
    ends = {(j[f"{side}_dataset"], c) for j in joins for side in ("from", "to")
            for c in j[f"{side}_columns"]}
    return {f"{t.name}.{c.name}": "identifier" if (t.name, c.name) in ends
            else "flag" if c.flag else reading(c, words) or ""
            for t in measure_keys(source.introspect(), source).tables
            for c in t.columns if c.type in ("integer", "decimal")}


def run_one(arm: str, name: str, number: int, work: Path, model: str | None,
            draft: Any = None) -> dict[str, Any]:
    """The record of one run. A run that raises is a result with nothing proposed. Its error is
    only the type, because the text can hold a name. An absent model is raised."""
    from living_reports.harness.llm import ModelUnavailable
    from living_reports.sources.registry import reset_sources
    from living_reports.store import reset_store

    more = wordnet_role() if arm == "RW" else None
    # Not the plain name: a source and a metric cannot have the same name.
    source_id = f"src_{name}"
    with tempfile.TemporaryDirectory(dir=work) as folder, mock.patch.dict(os.environ):
        set_environment(source_id, work / f"{name}.duckdb", Path(folder),
                        model if arm in MODEL_ARMS else None)
        reset_store()
        reset_sources()
        started = time.monotonic()
        try:
            if arm == "base":
                record = run_base(source_id)
            else:
                record = run_discover(source_id, draft)
                if arm in MODEL_ARMS and draft is None and not record["calls"]:
                    raise SystemExit(f"The model {model} did not answer.")
                if arm in ("R", "RW"):
                    if record["calls"]:
                        raise SystemExit(f"Arm {arm} called a model.")
                    asked = [w["word"] for w in record["unknown_words"]] if more else []
                    answers = {w: role for w in asked if (role := more(w))}
                    record["roles"] = column_roles(source_id, record["joins"], answers)
        except ModelUnavailable:
            raise
        except Exception as error:
            record = {
                "joins": [], "metrics": [], "time_fields": {}, "unknown_words": [], "dropped": [],
                "note": "", "error": type(error).__name__, "calls": 0, "input_tokens": 0,
                "output_tokens": 0, "seconds": round(time.monotonic() - started, 2),
                **({"roles": {}} if arm in ("R", "RW") else {})}
        finally:
            reset_store()
            reset_sources()
    return {"database": name, "arm": arm, "run": number, "code": code_version(),
            "model": model if arm in MODEL_ARMS else None, **record}


# The score ----------------------------------------------------------------------------


def join_ends(joins: Iterable[dict], suggested: bool | None = None) -> set[Join]:
    """The joins of one column; ``suggested`` keeps only those a model did or did not suggest."""
    return {(j["from_dataset"], j["from_columns"][0], j["to_dataset"]) for j in joins
            if len(j["from_columns"]) == 1 and suggested in (None, j["suggested"])}


def rates(found: set, true: set) -> dict[str, float]:
    right = len(found & true)
    precision = right / len(found) if found else 0.0
    recall = right / len(true) if true else 0.0
    return {"proposed": len(found), "right": right, "wrong": len(found) - right, "true": len(true),
            "precision": precision, "recall": recall,
            "f1": 2 * right / (len(found) + len(true)) if found or true else 0.0}


def _median(rows: list[dict[str, float]]) -> dict[str, float]:
    return {k: statistics.median(r[k] for r in rows) for k in rows[0]}


def _all(*parts: bool | None) -> bool | None:
    """False when one part fails, None when one part was not measured."""
    return False if False in parts else None if None in parts else True


# The kinds of the rules that the hand key has no word for.
KIND_ROLES = {"price": "rate", "score": "rate", "identifier": "technical", "flag": "other",
              "calendar": "other", "category": "other"}


def role_shares(found: dict[str, str], true: dict[str, str]) -> dict[str, int]:
    """Right, wrong and unknown roles of the columns that a person gave a role."""
    out = {"right": 0, "wrong": 0, "unknown": 0, "columns": len(true)}
    for column, role in true.items():
        kind = found.get(column, "")
        mine = KIND_ROLES.get(kind, kind)
        out["unknown" if not mine else "right" if mine == role else "wrong"] += 1
    return out


def model_step(rules: dict, model: dict) -> list[str]:
    """What arm RM changed in the draft of arm R, other than ratios and suggested joins."""

    def ends(record: dict, suggested: bool | None = None) -> set[tuple]:
        return {(j["from_dataset"], tuple(j["from_columns"]), j["to_dataset"],
                 tuple(j["to_columns"])) for j in record["joins"]
                if suggested in (None, j["suggested"])}

    before, after = formulas(rules["metrics"]), formulas(model["metrics"])
    out = [f"formula lost: {f}" for f in sorted(before - after, key=str)]
    out += [f"formula added: {f}" for f in sorted(after - before, key=str) if f[0] != "ratio"]
    out += [f"join lost: {j}" for j in sorted(ends(rules) - ends(model))]
    out += [f"join added, not as a suggestion: {j}"
            for j in sorted(ends(model, False) - ends(rules))]
    if rules["time_fields"] != model["time_fields"]:
        out.append("time fields differ")
    return out


def score(records: list[dict], keys: dict[str, dict], roles: dict[str, str] | None = None
          ) -> dict[str, Any]:
    """The result of each hypothesis, and the numbers with no pass mark.

    A result of an arm is the median over its runs. For a set of databases, each run is summed
    over the set first. A hypothesis whose data is not complete has the result ``None``."""
    by: dict[tuple[str, str], list[dict]] = {}
    for r in sorted(records, key=lambda r: r["run"]):
        by.setdefault((r["arm"], r["database"]), []).append(r)
    true = {d: {tuple(j) for j in k["joins"]} for d, k in keys.items()}

    def total(arm: str, databases: Iterable[str], value: Callable[[dict], float]) -> float | None:
        runs = [by.get((arm, d), []) for d in databases]
        if not all(runs):
            return None
        return statistics.median(sum(map(value, together)) for together in zip(*runs))

    def found(record: dict) -> int:
        return len(formulas(record["metrics"]) & true_formulas(record["database"]))

    def joins(arm: str, database: str, suggested: bool | None = None) -> dict | None:
        runs = by.get((arm, database))
        if not runs or database not in true:
            return None
        return _median([rates(join_ends(r["joins"], suggested), true[database]) for r in runs])

    metric_databases = (*DEMOS, "freight")
    out: dict[str, Any] = {}
    counts = {s: {a: total(a, d, found) for a in ("T", "R", "RM")} for s, d in METRIC_SETS.items()}

    def at_least(value: float | None, floor: float | None) -> bool | None:
        return None if value is None or floor is None else value >= floor

    out["H1"] = {"pass": _all(at_least(counts["demos"]["R"], 23), at_least(counts["freight"]["R"], 10),
                              *(at_least(c["R"], c["T"]) for c in counts.values())),
                 "found": counts, "of": {s: sum(len(true_formulas(d)) for d in ds)
                                         for s, ds in METRIC_SETS.items()}}

    bad = [n for d in metric_databases for r in by.get(("R", d), [])
           for n in nonsense(d, r["metrics"])]
    complete = all(("R", d) in by for d in metric_databases)
    out["H2"] = {"pass": False if bad else True if complete else None, "nonsense": bad}

    limits = {"freight": (11, 1), "adventureworks": (80, 12), "northwind": (9, 0), "chinook": (9, 0)}
    known = {d: joins("R", d) for d in limits}
    out["H3a"] = {"pass": _all(*(None if (r := known[d]) is None else
                                 r["right"] >= right and r["wrong"] <= wrong
                                 for d, (right, wrong) in limits.items())), "R": known}

    new, old = joins("R", "npd"), joins("base", "npd")
    out["H3b"] = {"pass": None if new is None or old is None else
                  new["f1"] - old["f1"] >= 0.05 - 1e-9
                  and old["recall"] - new["recall"] <= 0.05 + 1e-9, "R": new, "base": old}

    sizes = {a: total(a, metric_databases, lambda r: len(r["metrics"])) for a in ("T", "R", "RM")}
    out["H4"] = {"pass": None if None in (sizes["R"], sizes["T"]) else sizes["R"] <= 1.5 * sizes["T"],
                 "metrics proposed": sizes}

    changed = {f"{d} run {r['run']}": diff for (arm, d), runs in by.items() if arm == "RM"
               and ("R", d) in by for r in runs if (diff := model_step(by["R", d][0], r))}
    both = all((a, d) in by for a in ("R", "RM") for d in DATABASES)
    out["H5"] = {"pass": False if changed else True if both else None, "changes": changed}

    def suggestions(record: dict) -> set[Join]:
        return join_ends(record["joins"], True)

    offered = [sum(len(suggestions(r)) for r in runs)
               for runs in zip(*(by.get(("RM", d), []) for d in JOIN_DATABASES))]
    good = [sum(len(suggestions(r) & true.get(r["database"], set())) for r in runs)
            for runs in zip(*(by.get(("RM", d), []) for d in JOIN_DATABASES))]
    shares = [g / o for g, o in zip(good, offered) if o]
    out["H6"] = {"pass": statistics.median(shares) >= 0.5 if shares else None,
                 "right": good, "suggested": offered}

    report: dict[str, Any] = {
        "joins": {d: {a: joins(a, d) for a in ("base", "T", "R", "RM") if (a, d) in by}
                  for d in JOIN_DATABASES},
        "found with a count of a key as a count of rows": {
            s: {a: total(a, ds, lambda r: len(rows_counted(formulas(r["metrics"]))
                                              & true_formulas(r["database"])))
                for a in ("T", "R", "RM")} for s, ds in METRIC_SETS.items()},
        "nonsense": {a: total(a, metric_databases, lambda r: len(nonsense(r["database"], r["metrics"])))
                     for a in ("T", "R", "RM")},
        "unknown words": {d: len(runs[0]["unknown_words"]) for (a, d), runs in by.items() if a == "R"},
        "joins of more columns, missed by R": {
            d: len({(a, tuple(c), b) for a, c, b in keys[d]["composite"]}
                   - {(j["from_dataset"], tuple(j["from_columns"]), j["to_dataset"])
                      for j in runs[0]["joins"]})
            for (arm, d), runs in by.items() if arm == "R" and d in keys},
        "cost": {f"{a} {d}": {"runs": len(runs), **_median([
            {k: r[k] for k in ("seconds", "calls", "input_tokens", "output_tokens")} for r in runs])}
            for (a, d), runs in sorted(by.items()) if a != "RW"},
        "model faults": {f"{a} {d} run {r['run']}": r["error"] or r["note"]
                         for (a, d), runs in sorted(by.items())
                         for r in runs if r["error"] or (a in MODEL_ARMS and r["note"])},
    }
    if roles:
        report["roles"] = {a: role_shares(by[a, "npd"][0]["roles"], roles)
                           for a in ("R", "RW") if (a, "npd") in by}
    out["reported"] = report
    versions: dict[str, set[str]] = {}
    for r in records:
        versions.setdefault("old" if r["arm"] in OLD_ARMS else "new", set()).add(r["code"])
    out["code"] = {k: sorted(v) for k, v in versions.items()}
    out["problems"] = [f"the {k} code has {len(v)} versions in these files"
                       for k, v in sorted(versions.items()) if len(v) > 1]
    out["problems"] += [f"{a} {d} has {len(runs)} runs, not 3" for (a, d), runs in sorted(by.items())
                        if a in MODEL_ARMS and len(runs) != 3]
    return out


def show(result: dict[str, Any]) -> str:
    word = {True: "PASS", False: "FAIL", None: "NOT DECIDED"}
    lines = [f"problem: {p}" for p in result["problems"]]
    for h in ("H1", "H2", "H3a", "H3b", "H4", "H5", "H6"):
        rest = {k: v for k, v in result[h].items() if k != "pass"}
        lines.append(f"{h:4} {word[result[h]['pass']]:12} {json.dumps(rest, default=str)}")
    lines.append("\nReported, with no pass mark")
    for d, arms in result["reported"]["joins"].items():
        for arm, r in arms.items():
            if r:
                lines.append(f"  {d:15} {arm:5} proposed {r['proposed']:g} right {r['right']:g} of "
                             f"{r['true']:g} wrong {r['wrong']:g} | P {r['precision']:.2f} "
                             f"R {r['recall']:.2f} F1 {r['f1']:.2f}")
    lines += [f"  {k}: {json.dumps(v)}" for k, v in result["reported"].items() if k != "joins"]
    return "\n".join(lines)


def read_roles(path: Path) -> dict[str, str]:
    """The hand key: ``table.column: role``. A column with no role yet is an error."""
    roles = yaml.safe_load(path.read_text()) or {}
    wrong = sum(r not in ROLES for r in roles.values())
    if wrong:
        raise SystemExit(f"{wrong} columns have no role, or one that is not in: {', '.join(ROLES)}")
    return roles


def write_role_template(name: str, work: Path, path: Path) -> int:
    """A YAML file with each numeric column that is in no declared key, for a person to fill in."""
    from living_reports.sources.duckdb import DuckDBSource

    keys = set(json.loads((work / f"{name}.key.json").read_text()).get("key_columns", []))
    columns = [f"{t.name}.{c.name}" for t in DuckDBSource(name, work / f"{name}.duckdb").introspect().tables
               for c in t.columns if c.type in ("integer", "decimal")]
    empty = {c: None for c in columns if c not in keys}
    with path.open("x") as f:  # never over the work of a person
        f.write(f"# One of: {', '.join(ROLES)}.\n# rate: also a score, and the price of one unit. "
                "technical: also a number that names\n# something. other: also a year, a class, and a "
                "0/1 flag.\n" + yaml.safe_dump(empty, sort_keys=False))
    return len(empty)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    steps = parser.add_subparsers(dest="step", required=True)
    made, ran, scored, listed = (steps.add_parser(s) for s in ("build", "run", "score", "roles"))
    ran.add_argument("arm", choices=[*OLD_ARMS, *NEW_ARMS])
    for p in (made, ran):
        p.add_argument("--databases", nargs="+", choices=DATABASES,
                       default=[d for d in DATABASES if d != "npd"])
    for p in (made, ran, scored, listed):
        p.add_argument("--work", type=Path, required=True, help="The folder of the built databases.")
    made.add_argument("--data", type=Path, help="The folder with aw/ and pub/.")
    made.add_argument("--npd", type=Path, help="The folder with the SQL files of NPD.")
    made.add_argument("--files", default="*", help="Only the files of --npd with this name pattern.")
    made.add_argument("--dialect", choices=["auto", "postgres", "mysql"], default="auto")
    ran.add_argument("--out", type=Path, required=True, help="The folder for the results.")
    ran.add_argument("--runs", type=int, help="Default: 3 for an arm with a model, else 1.")
    ran.add_argument("--model", help="ollama/<name>, for the arms T and RM.")
    scored.add_argument("results", type=Path)
    scored.add_argument("--roles", type=Path, help="The YAML file with the roles by hand.")
    scored.add_argument("--out", type=Path, required=True, help="The JSON file for the scores.")
    listed.add_argument("--out", type=Path, required=True, help="A new YAML file to fill in.")
    args = parser.parse_args()
    work = args.work.resolve()
    if args.step == "build":
        for name in args.databases:
            key = build(name, work, args.data, args.npd, args.files, args.dialect)
            print(f"{name}: {len(key['joins'])} keys of one column, {len(key['composite'])} of more",
                  *(f"\n  {k}: {n}" for k, n in key.get("counts", {}).items()), flush=True)
    elif args.step == "run":
        check_arm(args.arm, args.model)
        out = args.out.resolve()
        out.mkdir(parents=True, exist_ok=True)
        for name in args.databases:
            if not (work / f"{name}.duckdb").exists():
                raise SystemExit(f"{name} is not built. Run the build step first.")
            for n in range(args.runs or (3 if args.arm in MODEL_ARMS else 1)):
                record = run_one(args.arm, name, n, work, args.model)
                (out / f"{name}.{args.arm}.{n}.json").write_text(json.dumps(record, indent=1, default=str))
                print(f"{name} {args.arm} run {n}: " + ", ".join(
                    f"{len(record[k])} {k}" for k in ("joins", "metrics", "roles") if k in record)
                    + f", {record.get('seconds', 0)} s, {record.get('calls', 0)} calls"
                    + (f", error: {record['error']}" if record.get("error") else ""), flush=True)
    elif args.step == "score":
        keys = {p.name.removesuffix(".key.json"): json.loads(p.read_text())
                for p in work.glob("*.key.json")}
        records = [json.loads(p.read_text()) for p in sorted(args.results.glob("*.json"))]
        result = score(records, keys, read_roles(args.roles) if args.roles else None)
        args.out.write_text(json.dumps(result, indent=1, default=str))
        print(show(result))
    else:
        print(f"{write_role_template('npd', work, args.out)} columns")


if __name__ == "__main__":
    main()
