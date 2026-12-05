"""The host side of the tool channel. Credentials and data connections stay here."""
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from living_reports.engine import OutOfScope, Query, QueryRejected
from living_reports.metrics.runner import Fact, Result, run_query, to_facts
from living_reports.store import Store

MAX_ROWS = 20


class _Section(BaseModel):
    heading: str
    paragraphs: list[str]


@dataclass
class SandboxContext:
    store: Store
    source_id: str
    queries: list[tuple[Query, Result]] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)
    sections: list[dict[str, Any]] = field(default_factory=list)
    # The tools that the code may call. Empty: every tool (the one-shot code rung).
    tools: tuple[str, ...] = ()
    # The most queries that the code may run. None: no limit beyond the run time.
    max_queries: int | None = None
    # Wire names (bare field names) -> member ids, as in the router prompt.
    names: dict[str, str] = field(default_factory=dict)
    # find_values(member, text) -> values, for the agent loop.
    find: Callable[[str, str], list[str]] | None = None

    @property
    def tool_names(self) -> list[str]:
        return sorted(self.tools or HANDLERS)


def _metrics_query(args: dict, ctx: SandboxContext) -> dict[str, Any]:
    if ctx.max_queries is not None and len(ctx.queries) >= ctx.max_queries:
        raise ValueError("The query limit is reached.")
    if ctx.names and isinstance(args, dict):
        from living_reports.harness.router import _NAMES, _to_members
        token = _NAMES.set(ctx.names)
        try:
            args = _to_members(args)
        finally:
            _NAMES.reset(token)
    query = Query.model_validate(args)
    result = run_query(query, ctx.source_id, ctx.store)
    ref = f"q{len(ctx.queries) + 1}"
    facts = to_facts(result, ref)
    ctx.queries.append((query, result))
    ctx.facts += facts
    return {
        "columns": result.columns,
        "rows": result.rows[:MAX_ROWS],
        "row_count": result.row_count,
        "facts": [
            {"id": f.id, "label": f.label, "formatted": f.formatted} for f in facts[:MAX_ROWS]
        ],
    }


def _graph_lookup(args: dict, ctx: SandboxContext) -> dict[str, Any]:
    """One term from the vocabulary. Raw graph nodes never reach generated code."""
    wanted = str(args.get("id"))
    vocabulary = ctx.store.graph.vocabulary()
    for kind, terms in (("metric", vocabulary.metrics), ("dimension", vocabulary.dimensions)):
        for term in terms:
            if term.id == wanted:
                return {"kind": kind, **term.model_dump(mode="json")}
    raise ValueError("No such metric or dimension.")


def _add_section(args: dict, ctx: SandboxContext) -> dict[str, bool]:
    ctx.sections.append(_Section.model_validate(args).model_dump())
    return {"ok": True}


def _find_values(args: dict, ctx: SandboxContext) -> dict[str, Any]:
    if ctx.find is None:
        raise ValueError("find_values is not available.")
    dimension = str(args.get("dimension", ""))
    member = ctx.names.get(dimension, dimension)
    return {"values": ctx.find(member, str(args.get("text", "")))}


HANDLERS = {
    "metrics_query": _metrics_query,
    "graph_lookup": _graph_lookup,
    "report_add_section": _add_section,
    "find_values": _find_values,
}


def dispatch(tool: str, args: Any, ctx: SandboxContext) -> dict[str, Any]:
    """Run one tool. Any failure goes back to the generated code as an error message."""
    handler = HANDLERS.get(tool) if tool in ctx.tool_names else None
    if handler is None:
        return {"error": f"Unknown tool: {tool}"}
    try:
        return {"result": handler(args, ctx)}
    except ValidationError as error:
        return {"error": f"Invalid arguments: {error.error_count()} problem(s)"}
    except (OutOfScope, QueryRejected) as error:
        return {"error": error.reason}
    except ValueError as error:
        return {"error": str(error)}
    except Exception:  # generated code controls these arguments, so no input may crash the host
        return {"error": f"The tool {tool} could not run with these arguments."}
