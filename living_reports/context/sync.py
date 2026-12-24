"""Check a source for changes, and propose what a person must decide. No model call.

Every check compares the source with the live graph again, so a proposal that no longer
applies (the column came back) is withdrawn, and one that still applies stays as it is.
"""
import logging
import threading
import uuid

from pydantic import BaseModel

from folio_graph import NodeChange, Proposal, RetireChange
from living_reports.context.findings import Finding, FindingKind, find, modeled_columns
from living_reports.context.memory import load, look, save
from living_reports.discovery.merge import change_key, rejected_payloads
from living_reports.discovery.run import fresh_catalog
from living_reports.engine.paths import moved_paths
from living_reports.reports.changes import ChangeItem, open_changes, reports_using, save_item
from living_reports.reports.lineage import SYNC, SYSTEM, group_id, record
from living_reports.semantic.model import default_label
from living_reports.sources import SourceError
from living_reports.sources.base import Catalog
from living_reports.sources.registry import source_for, sources
from living_reports.store import Store

log = logging.getLogger(__name__)
_lock = threading.Lock()


class FoundChange(BaseModel):
    kind: FindingKind
    title: str
    detail: str


class SyncRun(BaseModel):
    source_id: str
    # True for the first look at a source: it reports only what the model needs and lacks.
    baseline: bool
    found: list[FoundChange]
    still_open: int
    withdrawn: int
    rejected_before: int


class SourceChange(BaseModel):
    """One finding that waits for a decision, with every effect of approving it."""

    proposal_id: str
    title: str
    detail: str
    effects: list[str]
    affected_reports: list[str]


def remember(source_id: str, store: Store, catalog: Catalog | None = None) -> None:
    """Save what the source looks like now, so the next check reports only later changes."""
    catalog = catalog or fresh_catalog(source_for(source_id))
    nodes = store.graph.slice().nodes()
    save(store, look(load(store, source_id), catalog, store.now(), modeled_columns(nodes, source_id)))


def _groups(store: Store, source_id: str) -> dict[str, list[Proposal]]:
    """The pending findings of a source, by group id."""
    out: dict[str, list[Proposal]] = {}
    for p in store.graph.pending():
        group = group_id(p)
        if group is not None and group.split(":")[1] == source_id:
            out.setdefault(group, []).append(p)
    return out


def _current(p: Proposal, versions: dict[str, int]) -> bool:
    return p.base_version == versions.get(p.change.id, 0)


def sync(source_id: str, ctx, *, include_rejected: bool = False) -> SyncRun:
    """Compare ``source_id`` with the live model and propose the differences.

    ``include_rejected`` proposes again what a person rejected before."""
    store: Store = ctx.store
    fg = store.graph
    with _lock:  # the timer and the button must not propose the same finding twice
        catalog = fresh_catalog(source_for(source_id))
        with store.transaction():
            nodes = fg.slice().nodes()
            if not catalog.tables and modeled_columns(nodes, source_id):
                # An outage or a lost permission looks like this. It must not retire the model.
                raise SourceError(f"{source_id} shows no tables now, so nothing was compared.")
            old = load(store, source_id)
            memory = look(old, catalog, store.now(), modeled_columns(nodes, source_id))
            # A finding that waits now is not rejected, also when an older copy of it was.
            rejected = set() if include_rejected else (
                rejected_payloads(fg) - {change_key(p.change) for p in fg.pending()})
            findings = find(nodes, catalog, memory, rejected)
            versions = {n.id: n.version for n in nodes}
            groups = _groups(store, source_id)
            held = {
                frozenset(change_key(p.change) for p in ps): g for g, ps in groups.items()
                if all(_current(p, versions) for p in ps)
            }
            run = SyncRun(source_id=source_id, baseline=old is None, found=[], still_open=0,
                          withdrawn=0, rejected_before=0)
            stay: set[str] = set()
            fresh: list[Finding] = []
            for f in findings:
                keys = frozenset(change_key(c) for c in f.changes)
                if f.changes and keys in held:
                    stay.add(held[keys])
                    run.still_open += 1
                elif f.changes and change_key(f.changes[0]) in rejected:
                    run.rejected_before += 1
                else:
                    fresh.append(f)
            items = open_changes(ctx)
            for group, ps in groups.items():
                if group in stay:
                    continue
                run.withdrawn += 1
                for p in ps:
                    fg.reject(p.id, SYSTEM, "The source changed again, so this no longer applies.")
                _close(items, {p.id for p in ps}, ctx)
            _close_notices(items, source_id, findings, nodes, catalog, ctx)
            notices = {i.id for i in items}
            run_id = uuid.uuid4().hex[:12]
            for number, f in enumerate(fresh):
                item_id = f"{SYNC}{source_id}:{run_id}-{number}"
                if not f.changes and f.kind != "new_table":
                    item_id = f"{SYNC}{source_id}:notice:{f.title}"  # one card while it holds
                    if item_id in notices:
                        run.still_open += 1
                        continue
                first = None
                for c in f.changes:
                    proposal = fg.propose(c, "sync", f"{item_id} {f.title}",
                                          base_version=versions.get(c.id, 0))
                    record(store, proposal.id, ["sync"])
                    first = first or proposal.id
                save_item(ChangeItem(
                    id=item_id, kind=f.kind, title=f.title, detail=f.detail, proposal_id=first,
                    affected_reports=_reports(f.changes, store),
                    subject={**f.subject, "source": source_id},
                ), ctx)
                run.found.append(FoundChange(kind=f.kind, title=f.title, detail=f.detail))
            save(store, memory)
    return run


def with_moved_paths(items: list[ChangeItem], store: Store) -> list[ChangeItem]:
    """The items for a reader: each open one says which questions take another join after it.

    Example: with the join on ``store_id`` gone, "by region" would mean the region of the store
    that ships. The answer depends on the live model and on the other findings that wait, so it
    is computed at each read and never stored. A join that another waiting finding retires does
    not count as the new path: its column is gone from the source too.
    """
    gone: dict[str, set[str]] = {}
    for p in store.graph.pending():
        if isinstance(p.change, RetireChange) and p.change.kind == "Relationship" and (g := group_id(p)):
            gone.setdefault(g, set()).add(p.change.id)
    if not gone:
        return items
    model = store.graph.model()
    every = set().union(*gone.values())
    moved = moved_paths(model, model.model_copy(update={
        "relationships": [r for r in model.relationships if r.name not in every]}))
    out = []
    for item in items:
        mine = [m for m in moved if gone.get(item.id, set()) & set(m[2])]
        if mine and item.status == "open":
            text = "".join(
                f" Warning: questions about {start} by {target} then use the join {', '.join(new)} "
                f"in place of {', '.join(old)}, so their values can change."
                for start, target, old, new in mine)
            item = item.model_copy(update={
                "detail": item.detail + text,
                "affected_reports": sorted({*item.affected_reports, *_reports_across(mine, store)})})
        out.append(item)
    return out


def _reports_across(moved: list[tuple], store: Store) -> set[str]:
    """The reports that read both ends of a path that moves."""
    return {r for start, target, _, _ in moved
            for r in set(reports_using(start, store)) & set(reports_using(target, store))}


def _reports(changes, store: Store) -> list[str]:
    return sorted({r for c in changes for r in reports_using(c.id, store)})


def _close(items: list[ChangeItem], proposal_ids: set[str], ctx) -> None:
    for item in items:
        if item.status == "open" and item.proposal_id in proposal_ids:
            item.status = "done"
            save_item(item, ctx)


def _close_notices(items, source_id: str, findings: list[Finding], nodes, catalog: Catalog, ctx) -> None:
    """Close a card with no proposal when its cause is over: the new table is modeled or gone
    again, or the unreadable type is readable."""
    modeled = {n.payload["table"] for n in nodes if n.kind == "Dataset"}
    waiting = {t.table for t in catalog.tables} - modeled
    titles = {f.title for f in findings if not f.changes}
    for item in items:
        if item.status != "open" or item.subject.get("source") != source_id or item.proposal_id:
            continue
        over = (item.subject["table"] not in waiting if item.kind == "new_table"
                else item.kind == "changed_type" and item.title not in titles and not item.attention)
        if over:
            item.status = "done"
            save_item(item, ctx)


def sync_all(store: Store) -> None:
    """Check each configured source that the model uses. One failure does not stop the rest."""
    from living_reports.harness.builder import AskContext
    from living_reports.reports.store import ReportStore

    modeled = {d.source_id for d in store.graph.model().datasets}
    for source_id in sources():
        if source_id not in modeled:
            continue
        try:
            sync(source_id, AskContext(store=store, reports=ReportStore(store),
                                       source_id=source_id, user="sync"))
        except Exception:  # noqa: BLE001 - a timer has no caller; the log keeps the reason
            log.exception("The check of %s failed", source_id)


# What a person reads before the decision ------------------------------------------------

_NOUN = {"MetricBinding": "metric", "Relationship": "join", "Field": "field", "Dataset": "dataset"}


def effect(change: NodeChange | RetireChange, live: dict[str, dict]) -> str:
    noun = _NOUN.get(change.kind, change.kind)
    if isinstance(change, RetireChange):
        return f"Retires the {noun} {change.id}"
    old, new = live.get(change.id), change.payload
    if old is None:
        return f"Adds the {noun} {default_label(new['name'])} ({change.id}, {new.get('type', '')})"
    if change.kind == "Field" and old["type"] != new["type"]:
        return f"{change.id} changes from {old['type']} to {new['type']}"
    if change.kind == "Field" and old["column"] != new["column"]:
        return f"{change.id} reads {new['column']} in place of {old['column']}"
    if change.kind == "Dataset" and old["time_field"] != new["time_field"]:
        return f"{change.id} has no time field, so it has no trends"
    return f"The {noun} {change.id} uses the new columns"


def source_changes(store: Store) -> list[SourceChange]:
    """Every finding that waits for a decision."""
    live = {n.id: n.payload for n in store.graph.slice().nodes()}
    groups: dict[str, list[Proposal]] = {}
    for p in store.graph.pending():
        if (group := group_id(p)) is not None:
            groups.setdefault(group, []).append(p)
    items: dict[str, ChangeItem] = {}
    for group in groups:
        row = store.row("SELECT payload FROM changes WHERE id = ?", (group,))
        if row is not None:
            items[group] = ChangeItem.model_validate_json(row[0])
    out = []
    for item in with_moved_paths(list(items.values()), store):
        ps, first = groups[item.id], item.proposal_id
        ordered = sorted(ps, key=lambda p: (p.id != first, p.change.kind, p.change.id))
        out.append(SourceChange(
            proposal_id=first or ps[0].id, title=item.title, detail=item.detail,
            effects=[effect(p.change, live) for p in ordered],
            affected_reports=item.affected_reports,
        ))
    return sorted(out, key=lambda c: c.title)
