"""The discovery draft by code: a role for each column, then metrics, dimensions and a time field.

The first evidence that applies decides about a column: a declared key or a join column, the
0/1 values, a word that the owner explained, the comment of the database, and the declared type
with the words of the name. An answer of the owner is about a word, so it never makes a key a
number, and a 0/1 column gets both of its metrics for each answer. When nothing applies there is no metric, and the word that would
decide goes on the list of unknown words: code does not guess.
"""
import re
from collections import Counter
from dataclasses import dataclass

from living_reports.discovery.candidates import RelationshipCandidate, declared_key
from living_reports.discovery.draft import (
    TIME_TYPES,
    DiscoveryDraft,
    DraftDataset,
    DraftMetric,
    DraftRelationship,
    dataset_tables,
    mappable,
)
from living_reports.discovery.words import MEASURES, Kind, UnknownWord, Words, split
from living_reports.semantic.kinds import FilterSpec
from living_reports.sources.base import Catalog, ColumnInfo, TableInfo

NUMERIC = ("integer", "decimal")
# Text with more distinct values than this names things (customers, products), not groups.
MAX_DIMENSION_VALUES = 100
MAX_NAME = 64


@dataclass(frozen=True)
class _Item:
    """A metric before its name is checked against the rest of the draft."""

    metric: DraftMetric
    dataset: str
    # The row count of a table keeps the plain name: "Number of shipments".
    first: bool = False


def _slug(text: str) -> str:
    name = "_".join(re.findall(r"[a-z0-9]+", text.lower()))
    return (name if name[:1].isalpha() else f"m_{name}")[:MAX_NAME].rstrip("_")


def _plural(text: str) -> str:
    if text.endswith(("ss", "x", "ch", "sh")):
        return f"{text}es"
    if text.endswith("s"):
        return text
    return f"{text[:-1]}ies" if text.endswith("y") and text[-2:-1] not in "aeiou" else f"{text}s"


def _is_money_type(column: ColumnInfo) -> bool:
    return "money" in column.source_type.lower()


def _at_most_one(column: ColumnInfo) -> bool:
    """The measured values lie between -1 and 1. False when the source gives no range."""
    try:
        return -1 <= float(column.min) and float(column.max) <= 1
    except (TypeError, ValueError):
        return False


def reading(column: ColumnInfo, words: Words) -> Kind | None:
    """The kind of a numeric column that is no key and no flag."""
    kind = words.kind(column.name)
    if words.answered(column.name):
        return kind
    said = words.kind(column.comment) if column.comment else None
    # The comment wins. Only the name tells an amount from the price of one unit:
    # "Quantity ordered per product" on ``order_qty`` is still a quantity.
    if said is not None and {said, kind} not in ({"money", "price"}, {"quantity", "score"}):
        kind = said
    if _is_money_type(column):
        return "price" if kind in ("price", "rate", "score") else "money"
    if kind in ("money", "price") and _at_most_one(column) and words.has(column.name, "often_share"):
        return "rate"
    return kind


def _metric(**kw) -> DraftMetric:
    return DraftMetric(name=_slug(kw["label"]), **kw)


def _phrase(name: str, words: Words, drop: str = "") -> str:
    """The name in words, without a first word that the label already says."""
    parts = words.expand(name)
    return " ".join(parts[1:] if len(parts) > 1 and parts[0] == drop else parts)


_FLAG_WORDS = ("flag", "ind", "indicator", "yn")


def _flag_name(name: str) -> str:
    """The name of a 0/1 column without the word that only says so: ``returned_flag`` ->
    ``returned``. ``flag`` and ``is_flag`` stay."""
    parts = split(name)
    rest = parts[:-1] if parts[-1:] and parts[-1] in _FLAG_WORDS else []
    return "_".join(rest) if set(rest) - {"is", "has", "was"} else name


def _flag_metrics(table: str, column: ColumnInfo, words: Words) -> list[DraftMetric]:
    """The rate and the count of a 0/1 column. ``is_returned`` -> "Returned rate"."""
    parts = words.expand(_flag_name(column.name))
    if len(parts) > 1 and parts[0] in ("is", "has", "was", "flag"):
        parts = parts[1:]
    text, member = " ".join(parts), f"{table}.{column.name}"
    rows, better = " ".join(words.expand(table)), words.better(column.name)
    count = {"label": f"{text} count".capitalize(), "format": "count", "better": better,
             "definition": f"Number of rows of {rows} with {text}."}
    if column.type == "boolean":
        # No engine sums or averages a boolean in every dialect, so only the count is possible.
        return [_metric(**count, agg="count", dataset=table,
                        filter=FilterSpec(member=member, op="eq", values=[True]))]
    return [
        _metric(label=f"{text} rate".capitalize(), format="percent", agg="avg", field=member,
                better=better, definition=f"Share of the rows of {rows} with {text}."),
        _metric(**count, agg="sum", field=member),
    ]


def _adds_up(column: ColumnInfo, kind: Kind, words: Words) -> bool:
    """The money of one date is no part of the money of the next: revenue, but not a salary."""
    return (kind == "money" and words.has(column.name, "adds_up")
            and not words.has(f"{column.name} {column.comment or ''}", "level"))


def _number_metric(
    table: TableInfo, column: ColumnInfo, kind: Kind, words: Words
) -> DraftMetric:
    """The sum of money or a quantity, or the average of all else.

    In a snapshot table only money that adds up over the dates has a sum.
    """
    total = (_adds_up(column, kind, words) if table.snapshot
             else kind in ("money", "quantity"))
    if kind in ("money", "price"):
        fmt = "currency"
    elif kind == "rate" and _at_most_one(column):
        fmt = "percent"
    else:
        fmt = "count" if total and column.type == "integer" else "number"
    verb = "total" if total else "average"
    text = _phrase(column.name, words, verb)
    return _metric(
        label=f"{verb} {text}".capitalize(), format=fmt, agg="sum" if total else "avg",
        field=f"{table.name}.{column.name}", better=words.better(column.name),
        definition=(column.comment or "").strip()
        or f"{verb.capitalize()} {text} over the rows of {' '.join(words.expand(table.name))}.",
    )


def _row_count(table: TableInfo, words: Words) -> DraftMetric:
    """A snapshot table has one row for each identifier and date, so its rows are "records"."""
    rows = " ".join(words.expand(table.name))
    if not table.snapshot:
        return _metric(label=f"Number of {_plural(rows)}", format="count", agg="count",
                       dataset=table.name, definition=f"Number of rows of {rows}.")
    one, date = (" ".join(words.expand(c)) for c in table.snapshot)
    return _metric(label=f"Number of {rows.removesuffix('s')} records", format="count",
                   agg="count", dataset=table.name,
                   definition=f"Number of rows of {rows}: one for each {one} and {date}.")


def _distinct_count(join: RelationshipCandidate, words: Words) -> DraftMetric:
    """How many members of the one side occur on the many side: "Number of stores".

    A column with its own name for the join keeps it: ``return_depot_id`` counts return depots.
    """
    column, target = join.from_columns[0], " ".join(words.expand(join.to_dataset))
    parts = words.expand(column)
    while len(parts) > 1 and words.kind(parts[-1]) == "identifier":
        parts = parts[:-1]
    if column == join.to_columns[0] or parts == ["id"]:
        text = _plural(target)
    elif words.kind(column) == "identifier" and (
            parts[-1] == "by" or words.has(parts[-1], "preposition")):
        text = f"{_plural(target)} ({' '.join(parts)})"
    else:
        text = _plural(" ".join(parts))
    return _metric(label=f"Number of {text}", format="count", agg="count_distinct",
                   field=f"{join.from_dataset}.{column}",
                   definition=f"Number of different {_plural(target)} in "
                              f"{' '.join(words.expand(join.from_dataset))}.")


def _time_field(table: TableInfo, words: Words) -> ColumnInfo | None:
    """The date of a snapshot; else the date with the fewest nulls that is no system stamp.

    A stamp is the last choice, and the stamp of an edit comes after the stamp of the creation.
    """
    times = [c for c in table.columns if mappable(c) and c.type in TIME_TYPES]
    snapshot = next((c for c in times if c.name in table.snapshot), None)
    return snapshot or min(times, default=None, key=lambda c: (
        words.has(c.name, "changed"), words.has(c.name, "created"),
        1.0 if c.null_rate is None else c.null_rate))


def _is_dimension(column: ColumnInfo, kind: Kind | None) -> bool:
    if column.distinct_count is None or not 2 <= column.distinct_count <= MAX_DIMENSION_VALUES:
        return kind == "calendar" and column.type == "integer"
    if column.type == "string":
        return kind != "technical"
    return column.type == "integer" and kind in ("calendar", "category")


def _with_names(items: list[_Item], taken: set[str]) -> list[DraftMetric]:
    """Each metric under a name that nothing else in the draft has.

    Two tables with a discount give "Total discount (sales)" and "Total discount (returns)".
    A name that is still taken gets a number.
    """
    count = Counter(i.metric.name for i in items)
    used = {t.lower() for t in taken}
    out: dict[int, DraftMetric] = {}
    for at, item in sorted(enumerate(items), key=lambda x: not x[1].first):
        metric = item.metric
        if metric.name in used or (count[metric.name] > 1 and not item.first):
            where = _slug(" ".join(split(item.dataset)))
            tail, n = where[: MAX_NAME // 2], 1
            while (name := f"{metric.name[: MAX_NAME - 1 - len(tail)]}_{tail}") in used:
                n += 1
                tail = f"{where[: MAX_NAME // 2 - 5]}_{n}"
            label = f"{metric.label} ({where.replace('_', ' ')}{f' {n}' if n > 1 else ''})"
            metric = metric.model_copy(update={"name": name, "label": label})
        used.add(metric.name)
        out[at] = metric
    return [out[at] for at in sorted(out)]


def rule_draft(
    catalog: Catalog, joins: list[RelationshipCandidate], words: Words
) -> tuple[DiscoveryDraft, list[UnknownWord]]:
    """A complete draft of a measured catalog, and the words that code does not know.

    Every table is a dataset and every join a relationship. The same catalog gives the same
    draft. Code proposes no ratio: which two totals belong together is business meaning.
    """
    tables = dataset_tables(catalog)
    in_join = {(d, c) for j in joins for d, cols in (
        (j.from_dataset, j.from_columns), (j.to_dataset, j.to_columns)) for c in cols}
    datasets: list[DraftDataset] = []
    items: list[_Item] = []
    unknown: dict[str, list[str]] = {}
    for name, table in tables.items():
        time = _time_field(table, words)
        dimensions = []
        # A table whose only date is the stamp of an edit has no event to count.
        if time is not None and not words.has(time.name, "changed"):
            items.append(_Item(_row_count(table, words), name, first=True))
        for column in filter(mappable, table.columns):
            member = f"{name}.{column.name}"
            if column.type in TIME_TYPES:
                continue
            if (name, column.name) in in_join or column.name in table.primary_key \
                    or declared_key(table, column):
                continue  # an identifier: the join below counts it
            if column.type == "string":
                if _is_dimension(column, words.kind(column.name)):
                    dimensions.append(member)
                continue
            if column.flag or column.type == "boolean":
                # One value only: its rate says nothing.
                if (column.distinct_count != 1
                        and words.role(_flag_name(column.name)) != "technical"):
                    items += [_Item(m, name) for m in _flag_metrics(name, column, words)]
                continue
            kind = reading(column, words)
            if kind in MEASURES:
                items.append(_Item(_number_metric(table, column, kind, words), name))
            elif _is_dimension(column, kind):
                dimensions.append(member)
            # A column of unique integers identifies the row, so its word is no question.
            elif kind is None and not (column.unique and column.type == "integer"):
                if word := words.ask(column.name):
                    unknown.setdefault(word, []).append(member)
        datasets.append(DraftDataset(
            name=name, time_field=f"{name}.{time.name}" if time else None,
            dimensions=dimensions, description=(table.comment or "").strip()))
    counted = set()
    for join in joins:
        many = (join.from_dataset, *join.from_columns)
        table = tables.get(join.from_dataset)
        if len(join.from_columns) != 1 or table is None or many in counted:
            continue
        counted.add(many)
        column = table.column(join.from_columns[0])
        if not (column.unique or declared_key(table, column)):  # one row for each: no many side
            items.append(_Item(_distinct_count(join, words), join.from_dataset))
    relationships = [DraftRelationship(**j.model_dump(exclude={"origin", "also", "options"}))
                     for j in joins]
    taken = {catalog.source_id, *tables, *(r.name for r in relationships)}
    # The limits of one model answer do not apply to a draft of the code.
    draft = DiscoveryDraft.model_construct(
        datasets=datasets, relationships=relationships, metrics=_with_names(items, taken),
        ratios=[])
    return draft, sorted(
        (UnknownWord(word=w, columns=sorted(c)) for w, c in unknown.items()),
        key=lambda u: (-len(u.columns), u.word))
