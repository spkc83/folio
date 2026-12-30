"""A discovery run: introspect, measure, draft, probe, and propose. Nothing is confirmed here.

Code makes the draft from keys, values, types and names. A model, when there is one, only
improves the words and suggests ratios and joins (``discovery.improve``).
"""
import json
import uuid
from datetime import datetime

from pydantic import BaseModel

from folio_graph import GraphError, NodeChange, Proposal
from living_reports.config import get_settings
from living_reports.context import memory
from living_reports.discovery.answers import known
from living_reports.discovery.candidates import relationship_candidates
from living_reports.discovery.draft import DiscoveryDraft, dataset_tables
from living_reports.discovery.improve import Added, added_words, improve
from living_reports.discovery.merge import (
    align,
    change_key,
    merge,
    rejected_changes,
    rejected_payloads,
    same_thing,
)
from living_reports.discovery.parents import ParentChoice, picks
from living_reports.discovery.preview import model_from_changes
from living_reports.discovery.probe import (
    Probe,
    choose_joins,
    duplicate_keys,
    join_options,
    measure_keys,
    probe_changes,
)
from living_reports.discovery.propose import (
    Dropped,
    JoinEnds,
    join_ends,
    to_changes,
    with_relationship_keys,
    within_limit,
)
from living_reports.discovery.rules import rule_draft
from living_reports.discovery.words import UnknownWord, load_words
from living_reports.engine.paths import moved_paths
from living_reports.reports.lineage import MACHINES, SYSTEM, proposers_of, record
from living_reports.semantic.kinds import DatasetPayload, RelationshipPayload, SourcePayload
from living_reports.semantic.model import Dataset, Relationship, SemanticModel
from living_reports.sources.base import Catalog
from living_reports.sources.registry import source_for
from living_reports.store import Store

KIND_ORDER = ("Source", "Dataset", "Field", "Relationship", "MetricBinding")
PREFIXES = ("discovery:", "import:")


class DiscoveryRun(BaseModel):
    id: str
    source_id: str
    started_at: datetime
    by: str
    proposal_ids: list[str]
    dropped: list[Dropped]
    skipped: list[str]
    # Live metrics whose confirmed formula stays although the draft has another one.
    kept: list[str] = []
    # Items not proposed because a person rejected the same item before.
    rejected_before: list[str] = []
    # One sentence for a person about the run, such as "Names were not improved: ...".
    note: str = ""
    # Words of numeric columns that Folio does not know, so these columns have no metric.
    unknown_words: list[UnknownWord] = []
    # Columns whose values are in more than one table, so an owner can say which one is right.
    parent_choices: list[ParentChoice] = []


class ProposalView(BaseModel):
    proposal: Proposal
    probe: Probe | None
    run_id: str | None
    kind: str
    node_id: str
    summary: str


def fresh_catalog(source) -> Catalog:
    """The catalog read again now. A source that keeps its catalog (Postgres) drops it
    first, so a discovery run or an import sees new tables and columns."""
    refresh = getattr(source, "refresh", None)
    if refresh is not None:
        refresh()
    return source.introspect()


def discover(
    source_id: str, ctx, *, by: str = "discovery", draft: DiscoveryDraft | None = None,
    include_rejected: bool = False,
) -> DiscoveryRun:
    """Propose a mapping layer for ``source_id``. ``ctx`` is an ``AskContext``.

    Code drafts from the catalog unless ``draft`` is given, and a model improves the words.
    A model that is absent or fails is no error: the draft of the code is proposed.
    """
    source = source_for(source_id)
    catalog = fresh_catalog(source)
    if not dataset_tables(catalog):
        raise ValueError(f"{source_id} has no table with a column that Folio can read.")
    live = ctx.store.graph.slice()
    joins = [RelationshipPayload(**n.payload) for n in live.nodes("Relationship")]
    skipped: list[Dropped] = []
    unknown: list[UnknownWord] = []
    choices: list[ParentChoice] = []
    also: dict[JoinEnds, list[str]] = {}
    suggested: set[JoinEnds] = set()
    added: dict[str, Added] = {}
    barred: dict[JoinEnds, str] = {}
    note = ""
    if draft is None:
        words = load_words(known(ctx.store))
        catalog = measure_keys(catalog, source)
        candidates = relationship_candidates(catalog, words)
        kept, skipped = within_limit(list(dataset_tables(catalog).values()), candidates,
                                     get_settings().discovery_max_tables)
        names = {t.name for t in kept}
        catalog = catalog.model_copy(update={"tables": kept})
        candidates = [c for c in candidates if {c.from_dataset, c.to_dataset} <= names]
        named = _live_names(catalog, source_id, live)

        def ends_of(c) -> JoinEnds:
            return named.get(c.from_dataset, c.from_dataset), named.get(
                c.to_dataset, c.to_dataset), *join_ends(c)[2:]

        if not include_rejected:
            datasets = {named.get(n, n) for n in names}
            barred = {e: i for e, i in _rejected_joins(ctx.store, live).items()
                      if {e[0], e[1]} <= datasets}
        chosen = choose_joins(
            catalog, [c for c in candidates if ends_of(c) not in barred], source,
            picks(ctx.store, live, source_id))
        choices = [ParentChoice(table=c.from_dataset, column=c.from_columns[0], options=c.options)
                   for c in chosen if c.options]
        # A rejected join whose column has no other table stays in the draft, so the column stays
        # an identifier. ``propose_changes`` leaves the join out.
        joined = {(c.from_dataset, x) for c in chosen for x in c.from_columns}
        chosen += [c for c in candidates if ends_of(c) in barred
                   and not joined & {(c.from_dataset, x) for x in c.from_columns}]
        also = {join_ends(c): c.also for c in chosen if c.also}
        coded, unknown = rule_draft(catalog, chosen, words)
        options = {}
        if get_settings().discovery_suggest_joins:
            options = {k: [c for c in v if ends_of(c) not in barred]
                       for k, v in join_options(catalog, chosen, words, source).items()}
        draft, suggested, note = improve(coded, catalog, options, ctx.tier, ctx.turn_id)
        added = added_words(coded, draft)
    payload = SourcePayload(
        name=source_id, dialect=source.dialect, supports_as_of=source.supports_as_of
    )
    changes, dropped = to_changes(draft, catalog, payload, joins)
    # The marks go with the id of a change, because ``align`` can give its datasets other names.
    ends = {c.id: join_ends(RelationshipPayload(**c.payload))
            for c in changes if c.kind == "Relationship"}
    notes = {i: f"These tables also hold the values: {', '.join(also[e])}."
             for i, e in ends.items() if e in also}
    # A ratio names no dataset, so one whose metric belongs to another source is found here.
    changes, foreign = _keep_to_source(changes, source_id, live)
    gone = {d.name for d in foreign}
    lost = {c.id: part for c in changes for part in (c.payload.get("ratio") or {}).values()
            if part in gone}
    foreign += [Dropped(name=k, kind="MetricBinding", reason=f"its metric {part} was dropped")
                for k, part in lost.items()]
    return propose_changes([c for c in changes if c.id not in lost], source_id, ctx, by=by,
                           reason_prefix="discovery", dropped=[*skipped, *dropped, *foreign],
                           include_rejected=include_rejected, notes=notes, added=added,
                           suggested={i for i, e in ends.items() if e in suggested},
                           barred=barred, run_note=note, unknown=unknown, choices=choices)


def _many_side(p: dict) -> tuple:
    return p["from_dataset"], *p["from_columns"]


def _live_names(catalog: Catalog, source_id: str, live) -> dict[str, str]:
    """The name of each table of the catalog in the live model, when it is there."""
    by_table = {n.payload["table"]: n.id for n in live.nodes("Dataset")
                if n.payload["source_id"] == source_id}
    return {t.name: by_table[t.table] for t in catalog.tables if t.table in by_table}


def _rejected_joins(store: Store, live) -> dict[JoinEnds, str]:
    """The joins that a person rejected, by their ends, with their ids. A join that is live or
    pending again is not one of them."""
    def ends(p: dict) -> JoinEnds:
        return join_ends(RelationshipPayload(**p))

    back = {ends(n.payload) for n in live.nodes("Relationship")}
    back |= {ends(p.change.payload) for ps in _pending_changes(store).values() for p in ps
             if p.change.kind == "Relationship"}
    return {e: c.id for c in rejected_changes(store.graph)
            if isinstance(c, NodeChange) and c.kind == "Relationship"
            and (e := ends(c.payload)) not in back}


def propose_changes(
    changes: list[NodeChange],
    source_id: str,
    ctx,
    *,
    by: str,
    reason_prefix: str,
    dropped: list[Dropped] | None = None,
    note: str = "",
    unstated: dict[str, set[str]] | None = None,
    include_rejected: bool = False,
    notes: dict[str, str] | None = None,
    added: dict[str, Added] | None = None,
    suggested: set[str] | None = None,
    barred: dict[JoinEnds, str] | None = None,
    run_note: str = "",
    unknown: list[UnknownWord] | None = None,
    choices: list[ParentChoice] | None = None,
) -> DiscoveryRun:
    """Probe ``changes`` on the source, drop the failures, and propose the rest.

    Each change is merged with the live node first, so a confirmed meaning stays (see
    ``discovery.merge``). ``unstated`` is for a document: the keys that it does not state, by
    change id. A change that alters nothing, or that a pending proposal already holds, is
    skipped, and so is one that a person rejected before. By change id: ``notes`` holds a
    sentence for the probe, ``added`` what a model added to a metric, and ``suggested`` the joins
    that a model picked. ``barred`` holds the ends of joins that a person rejected. One
    transaction writes the proposals, probes, and the run.
    """
    # findings imports discovery.merge, so this import waits for a call.
    from living_reports.context.findings import modeled_columns

    store: Store = ctx.store
    fg = store.graph
    source = source_for(source_id)
    live = fg.slice()
    changes, foreign = _keep_to_source(changes, source_id, live)
    dropped = [*(dropped or []), *foreign]
    registry = fg.graph.registry
    pending = _pending_changes(store)
    notes, added, suggested = notes or {}, added or {}, suggested or set()
    if unstated is None:
        changes, twins, renamed = align(changes, live, _names_to_keep(store, pending, live))
        dropped += [Dropped(name=i, kind=k, reason=why) for i, k, why in twins]
        notes, added = ({renamed[i]: x for i, x in d.items() if i in renamed}
                        for d in (notes, added))
        suggested = {renamed[i] for i in suggested if i in renamed}
    merged, kept = [], []
    for c in changes:
        base = _base_payload(c, live, pending, unstated is not None, store)
        if base is not None:
            payload, other = merge(c.kind, base, c.payload,
                                   None if unstated is None else unstated.get(c.id, set()))
            if other:
                kept.append(c.id)
            c = c.model_copy(update={"payload": payload})
            try:
                registry.validate(c)
            except GraphError as error:
                dropped.append(Dropped(name=c.id, kind=c.kind, reason=str(error)))
                continue
        merged.append(c)
    drafted = {c.id: c.payload["unique_keys"] for c in changes if c.kind == "Dataset"}
    known = fg.model() if live.node(source_id) is not None else None
    changes = merged
    if known is not None:
        changes, lost = _without_lost_keys(
            changes, live, model_from_changes(changes, known), source, drafted)
        dropped += lost
    claimed = with_relationship_keys(changes)
    notes |= {c.id: text for c in changes if c.id in added and (text := added[c.id].note(c.payload))}
    probes = probe_changes(claimed, model_from_changes(claimed, known), source, notes, suggested)
    kinds = {c.id: c.kind for c in changes}
    failed = {k: p for k, p in probes.items() if p.status == "fail"}
    dropped = [
        *dropped,
        *(Dropped(name=k, kind=kinds[k], reason=p.detail) for k, p in failed.items()),
    ]
    final = with_relationship_keys([c for c in changes if c.id not in failed])
    run = DiscoveryRun(
        id=uuid.uuid4().hex[:12], source_id=source_id, started_at=store.now(), by=by,
        proposal_ids=[], dropped=dropped, skipped=[], kept=kept, note=run_note,
        unknown_words=unknown or [], parent_choices=choices or [],
    )
    reason = f"{reason_prefix}:{run.id}" + (f" ({note})" if note else "")
    rejected = set() if include_rejected else rejected_payloads(fg)
    left = dict(barred or {})
    # Older proposals of a machine for the same join or formula, under names that this draft
    # does not use.
    older: dict[tuple, list[Proposal]] = {}
    # Older joins of a machine from the same columns to a table that this draft does not name.
    # Two pending parents of one column would both be confirmed by "Confirm all".
    rivals: dict[tuple, list[Proposal]] = {}
    if unstated is None:
        ids = {c.id for c in changes}
        drafted_joins = {same_thing(c) for c in changes if c.kind == "Relationship"}
        for p in (p for ps in pending.values() for p in ps if p.change.id not in ids):
            if (key := same_thing(p.change)) and is_model_proposal(p) \
                    and set(proposers_of(store, p)) <= {*MACHINES, by}:
                older.setdefault(key, []).append(p)
                if p.change.kind == "Relationship" and key not in drafted_joins:
                    rivals.setdefault(_many_side(p.change.payload), []).append(p)
    with store.transaction():
        for c in final:
            payload = registry.validate(c)
            node = live.node(c.id)
            change = NodeChange(id=c.id, kind=c.kind, payload=payload)
            held = pending.get(c.id, [])
            same = (node is not None and node.kind == c.kind and node.payload == payload) or any(
                p.change.payload == payload and _current(p, live) for p in held)
            ends = join_ends(RelationshipPayload(**payload)) if c.kind == "Relationship" else None
            if not same and (left.pop(ends, None) or change_key(change) in rejected):
                run.rejected_before.append(c.id)
                continue
            replaced = older.pop(same_thing(change), [])
            if c.kind == "Relationship":
                replaced += rivals.pop(_many_side(payload), [])
            for old in replaced:
                fg.reject(old.id, SYSTEM, f"replaced by run {run.id}")
            if same:
                run.skipped.append(c.id)
                continue
            lineage = [by]
            for old in held:
                who = proposers_of(store, old)
                if is_model_proposal(old) and set(who) <= {*MACHINES, by}:
                    fg.reject(old.id, SYSTEM, f"replaced by run {run.id}")
                elif by in MACHINES and is_model_proposal(old) and _current(old, live):
                    # The merge kept this person's edit, so they stay a proposer of it.
                    fg.reject(old.id, SYSTEM, f"replaced by run {run.id}")
                    lineage = [*who, *lineage]
            # The version that the merge read: an edit made during the probes must refuse this.
            proposal = fg.propose(change, by, reason, node.version if node is not None else 0)
            run.proposal_ids.append(proposal.id)
            record(store, proposal.id, lineage)
            if c.id in probes:
                store.execute(
                    "INSERT INTO discovery_probes VALUES (?, ?, ?)",
                    (proposal.id, run.id, probes[c.id].model_dump_json()),
                )
        run.rejected_before += [i for i in left.values() if i not in run.rejected_before]
        store.execute(
            "INSERT INTO discovery_runs VALUES (?, ?, ?, ?)",
            (run.id, source_id, store.ts(run.started_at), run.model_dump_json()),
        )
        # A person now sees every table of this source, so a later check must not call them new.
        nodes = fg.slice().nodes()
        memory.save(store, memory.look(memory.load(store, source_id), source.introspect(),
                                       store.now(), modeled_columns(nodes, source_id)))
    return run


def _without_lost_keys(
    changes: list[NodeChange], live, model: SemanticModel, source, drafted: dict[str, list]
) -> tuple[list[NodeChange], list[Dropped]]:
    """Take out each live key that the merge kept and that is not unique now.

    A join on such a key would count rows twice with no error. Without the key, a question on
    that join is refused. ``drafted`` holds the keys that the draft states, by dataset.
    """
    out, lost = [], []
    for c in changes:
        node = live.node(c.id) if c.kind == "Dataset" else None
        if node is not None and node.kind == "Dataset":
            old, keys = node.payload, []
            for key in c.payload["unique_keys"]:
                primary = key == old["primary_key"]
                if key in drafted.get(c.id, []) or not (primary or key in old["unique_keys"]):
                    keys.append(key)
                    continue
                extra = duplicate_keys(c.id, key, model, source)
                # A count that fails proves nothing, so a key that was never the primary key stays.
                if extra == 0 or (extra is None and not primary):
                    keys.append(key)
                    continue
                why = (f"it has {extra:,} duplicate keys" if extra
                       else "Folio could not check that it is still unique")
                joins = [n.id for n in live.nodes("Relationship")
                         if n.payload["to_dataset"] == c.id and n.payload["to_columns"] == key]
                lost.append(Dropped(name=f"{c.id}.{_cols(key)}", kind="Dataset", reason=(
                    f"not a key now: {why}" + (f". Questions cannot use the join {', '.join(joins)} "
                                               "after you confirm this dataset" if joins else ""))))
            c = c.model_copy(update={"payload": {**c.payload, "unique_keys": keys}})
        out.append(c)
    return out, lost


def _moved_by_new_joins(store: Store, chosen: list[Proposal]) -> dict[str, str]:
    """A warning for each pending join that takes live questions over, by join name. Example:
    a new join ``sales_regions`` replaces the path from sales over stores to regions.

    Computed at each read, against the live model of that moment. Each join is compared alone,
    because a person can reject the others, and all together, because a path can need two.
    """
    known = store.graph.model()
    live = {r.name for r in known.relationships}
    joins = {p.change.id: p.change.payload for p in chosen
             if p.change.kind == "Relationship" and p.change.id not in live}
    if not live or not joins:
        return {}
    datasets = {d.name: d for d in known.datasets}
    for p in chosen:
        if p.change.kind == "Dataset":
            payload = DatasetPayload(**p.change.payload).model_dump(exclude={"description"})
            datasets[p.change.id] = Dataset(version=0, **payload)
    new = {k: Relationship(version=0, **p) for k, p in joins.items()
           if p["from_dataset"] in datasets and p["to_dataset"] in datasets}
    moved: dict[str, dict[tuple[str, str], list[str]]] = {}
    for added in [*([r] for r in new.values()), list(new.values())]:
        after = known.model_copy(update={"datasets": list(datasets.values()),
                                         "relationships": [*known.relationships, *added]})
        for start, target, old, path in moved_paths(known, after):
            for name in path:
                if name in new:
                    moved.setdefault(name, {})[start, target] = old
    return {name: "".join(
        f" Warning: questions about {start} by {target} then use this join in place of "
        f"{', '.join(old)}, so their values can change."
        for (start, target), old in sorted(paths.items())) for name, paths in moved.items()}


def _pending_changes(store: Store) -> dict[str, list[Proposal]]:
    out: dict[str, list[Proposal]] = {}
    for p in store.graph.pending():
        if isinstance(p.change, NodeChange):
            out.setdefault(p.change.id, []).append(p)
    return out


def _names_to_keep(store: Store, pending: dict[str, list[Proposal]], live) -> list[NodeChange]:
    """The pending joins and metrics whose names a new draft must use: what a person proposed,
    edited or renamed, and the metrics that a pending ratio divides."""
    held = [p for ps in pending.values() for p in ps if is_model_proposal(p) and _current(p, live)]
    parts = {x for p in held if p.change.kind == "MetricBinding"
             for x in (p.change.payload.get("ratio") or {}).values()}
    return [p.change for p in held
            if p.change.id in parts or set(proposers_of(store, p)) - set(MACHINES)]


def _current(p: Proposal, live) -> bool:
    """The node did not change after ``p`` was proposed."""
    node = live.node(p.change.id)
    return p.base_version is None or p.base_version == (node.version if node else 0)


def _base_payload(c: NodeChange, live, pending, document: bool, store: Store) -> dict | None:
    """What a draft merges into: a pending item that a person edited, else the live node."""
    if not document:
        for p in pending.get(c.id, []):
            person = set(proposers_of(store, p)) - set(MACHINES)
            if person and is_model_proposal(p) and p.change.kind == c.kind and _current(p, live):
                return p.change.payload
    node = live.node(c.id)
    return node.payload if node is not None and node.kind == c.kind else None


def _datasets_of(c: NodeChange) -> list[str]:
    """The datasets that a change depends on."""
    p = c.payload
    if c.kind == "Dataset":
        return [c.id]
    if c.kind == "Field":
        return [p["dataset"]]
    if c.kind == "Relationship":
        return [p["from_dataset"], p["to_dataset"]]
    if c.kind == "MetricBinding":
        refs = []
        if p.get("measure"):
            m = p["measure"]
            refs += [m.get("dataset")] + [x.split(".")[0] for x in (m.get("field"),
                     (m.get("filter") or {}).get("member")) if x]
        if p.get("expression"):
            refs.append(p["expression"]["dataset"])
        return [r for r in refs if r]
    return []


def _keep_to_source(
    changes: list[NodeChange], source_id: str, live
) -> tuple[list[NodeChange], list[Dropped]]:
    """Drop what would take a live node from another source or change a live node's kind.

    A dataset of another source keeps its source: a second source never re-points it, and
    no field, relationship, or metric of this run builds on it.
    """
    foreign: dict[str, str] = {}
    for c in changes:
        node = live.node(c.id)
        if c.kind == "Dataset" and node is not None and node.kind == "Dataset":
            owner = node.payload.get("source_id")
            if owner != source_id:
                foreign[c.id] = owner
    kept, dropped = [], []
    for c in changes:
        node = live.node(c.id)
        on = [d for d in _datasets_of(c) if d in foreign]
        if on:
            dropped.append(Dropped(name=c.id, kind=c.kind,
                                   reason=f"{on[0]} belongs to source {foreign[on[0]]}"))
        elif node is not None and node.kind != c.kind:
            dropped.append(Dropped(name=c.id, kind=c.kind, reason=f"name collides with {node.kind}"))
        else:
            kept.append(c)
    return kept, dropped


def _cols(cols: list[str]) -> str:
    return ",".join(cols)


def summary(kind: str, p: dict) -> str:
    """One line that says what a proposed node is."""
    if kind == "Source":
        return p["dialect"]
    if kind == "Dataset":
        key = f"key {', '.join(p['primary_key'])}" if p["primary_key"] else "no declared key"
        return f"{p['table']}, {key}"
    if kind == "Field":
        dim = p.get("dimension")
        tag = "" if dim is None else (", time" if dim.get("is_time") else ", dimension")
        return f"{p['type']}{tag}"
    if kind == "Relationship":
        return (
            f"{p['from_dataset']}.{_cols(p['from_columns'])} → "
            f"{p['to_dataset']}.{_cols(p['to_columns'])}"
        )
    if kind == "MetricBinding":
        if p.get("measure"):
            m = p["measure"]
            text = f"{m['agg']}({m.get('field') or m.get('dataset')})"
            if m.get("filter"):
                f = m["filter"]
                values = ", ".join(str(v) for v in f.get("values", []))
                text += f" filter {f['member']} {f['op']} {values}".rstrip()
        elif p.get("ratio"):
            text = f"ratio {p['ratio']['numerator']} / {p['ratio']['denominator']}"
        else:
            text = f"expression: {p['expression']['sql']}"
        return text if p.get("certified", True) else f"{text} (uncertified)"
    return kind


def _probes(store: Store) -> dict[str, Probe]:
    rows = store.rows("SELECT proposal_id, payload FROM discovery_probes")
    return {pid: Probe.model_validate_json(payload) for pid, payload in rows}


def is_model_proposal(p: Proposal) -> bool:
    return isinstance(p.change, NodeChange) and p.reason.startswith(PREFIXES)


def run_id_of(p: Proposal) -> str | None:
    """The run id in a reason such as ``discovery:<run id>`` or ``import:<run id> (...)``."""
    rest = p.reason.split(":", 1)[1] if ":" in p.reason else ""
    return rest.split(" ", 1)[0] or None


def order_key(p: Proposal) -> tuple[int, bool, str]:
    """Kind order, and a ratio after the metrics that it divides."""
    kind = p.change.kind
    ratio = kind == "MetricBinding" and bool(p.change.payload.get("ratio"))
    return KIND_ORDER.index(kind) if kind in KIND_ORDER else len(KIND_ORDER), ratio, p.change.id


def list_pending(store: Store) -> list[ProposalView]:
    """Pending discovery and import proposals, in confirmation order."""
    probes = _probes(store)
    chosen = sorted((p for p in store.graph.pending() if is_model_proposal(p)), key=order_key)
    moved = _moved_by_new_joins(store, chosen)
    for p in chosen:
        if (text := moved.get(p.change.id)) and (probe := probes.get(p.id)):
            probes[p.id] = probe.model_copy(update={"detail": f"{probe.detail.rstrip('.')}.{text}"})
    return [
        ProposalView(
            proposal=p,
            probe=probes.get(p.id),
            run_id=run_id_of(p),
            kind=p.change.kind,
            node_id=p.change.id,
            summary=summary(p.change.kind, p.change.payload),
        )
        for p in chosen
    ]
