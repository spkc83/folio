"""Who proposed a change: every proposer of a proposal's lineage (four eyes).

Discovery and import write one row for each proposal; a rename copies the list forward
and adds the renamer. No one in the list may confirm or reject the proposal. The list is
never read from the free-text reason.
"""
import json

from folio_graph import Proposal

# The proposers that are code, not people. ``SYSTEM`` also closes a proposal that a newer run
# replaces or that no longer applies.
SYSTEM = "system"
MACHINES = ("discovery", "sync", SYSTEM)

# A finding of a source check: ``sync:<source>:<run>-<number> <title>``. Its proposals share
# this reason, and a person decides on all of them at once.
SYNC = "sync:"

OWN = "The person who proposed a change cannot decide on it."


def proposers_of(store, p: Proposal) -> list[str]:
    """Everyone who proposed the content of ``p``, first proposer first.

    A proposal with no row has one proposer, its own.
    """
    row = store.row("SELECT proposers FROM proposal_lineage WHERE proposal_id = ?", (p.id,))
    return json.loads(row[0]) if row else [p.proposed_by]


def group_id(p: Proposal) -> str | None:
    """The finding that ``p`` is a part of, or ``None``. The proposer is checked too: a person
    writes the reason of their own proposal, and must not join it to a finding."""
    if p.proposed_by != "sync" or not p.reason.startswith(SYNC):
        return None
    return p.reason.split(" ", 1)[0]


def group_of(store, p: Proposal) -> list[Proposal]:
    """``p`` and the pending proposals of the same finding."""
    group = group_id(p)
    if group is None:
        return [p]
    return [q for q in store.graph.pending() if group_id(q) == group] or [p]


def record(store, proposal_id: str, proposers: list[str]) -> None:
    store.execute("INSERT INTO proposal_lineage VALUES (?, ?)",
                  (proposal_id, json.dumps(list(dict.fromkeys(proposers)))))
