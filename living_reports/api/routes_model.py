"""The model page: discovery, the proposals it made, confirmation, rename, and certify.

Every change is owner-only. Discovery and import propose; a person confirms.
"""
import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from folio_graph import GraphError, Proposal
from living_reports.api.auth import role_of
from living_reports.api.deps import Stores, stores
from living_reports.api.routes_graph import RejectBody, _pending
from living_reports.context.sync import SourceChange, SyncRun, source_changes, sync
from living_reports.discovery.answers import Answer, answer, answers, forget, open_words
from living_reports.discovery.confirm import (
    NO_SUCH,
    NOT_MODEL,
    ConfirmResult,
    certify_metric,
    confirm_proposals,
    rename_proposal,
)
from living_reports.discovery.parents import (
    ParentQuestions,
    TableColumn,
    answer_parent,
    forget_parent,
    questions,
)
from living_reports.discovery.run import (
    DiscoveryRun,
    ProposalView,
    discover,
    fresh_catalog,
    is_model_proposal,
    list_pending,
    propose_changes,
)
from living_reports.discovery.words import Role, UnknownWord
from living_reports.harness.builder import AskContext
from living_reports.reports import changes
from living_reports.reports.signoff import Conflict, Forbidden
from living_reports.semantic.kinds import SourcePayload
from living_reports.semantic.ossie import (
    ImportResult,
    document_to_changes,
    export_model,
    parse_document,
    unstated,
)
from living_reports.sources import SourceError
from living_reports.sources.registry import source_for, sources

router = APIRouter(prefix="/api/model")


class DiscoverBody(BaseModel):
    source_id: str
    include_rejected: bool = False


class SyncBody(BaseModel):
    source_id: str
    include_rejected: bool = False


class ConfirmBody(BaseModel):
    ids: list[str] | None = None


class WordAnswer(BaseModel):
    word: str
    role: Role


class ForgetBody(BaseModel):
    word: str


class ParentColumns(BaseModel):
    source_id: str
    columns: list[TableColumn]


class ParentAnswer(ParentColumns):
    parent: str


class RenameBody(BaseModel):
    label: str


class ImportBody(BaseModel):
    source_id: str
    document: str


class CertifyResult(BaseModel):
    id: str
    version: int
    certified: bool


def owner(s: Stores) -> None:
    if role_of(s.user) != "owner":
        raise Forbidden("Only an owner can change the model.")


def context_for(source_id: str, s: Stores) -> AskContext:
    if source_id not in sources():
        raise HTTPException(status_code=404, detail=f"No source is configured for {source_id}")
    return AskContext(store=s.store, reports=s.reports, source_id=source_id, user=s.user)


@router.post("/discover", response_model=DiscoveryRun)
def run_discovery(body: DiscoverBody, s: Stores = Depends(stores)) -> DiscoveryRun:
    owner(s)
    ctx = context_for(body.source_id, s)
    try:
        return discover(body.source_id, ctx, include_rejected=body.include_rejected)
    except SourceError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except (ValueError, GraphError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/sync", response_model=SyncRun)
def check_source(body: SyncBody, s: Stores = Depends(stores)) -> SyncRun:
    """Compare a source with the model, and propose the differences. No model call."""
    owner(s)
    ctx = context_for(body.source_id, s)
    try:
        return sync(body.source_id, ctx, include_rejected=body.include_rejected)
    except SourceError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.get("/source-changes", response_model=list[SourceChange])
def list_source_changes(s: Stores = Depends(stores)) -> list[SourceChange]:
    """The findings that wait for a decision. The graph routes confirm or reject each one."""
    return source_changes(s.store)


@router.get("/words", response_model=list[UnknownWord])
def list_open_words(source_id: str, s: Stores = Depends(stores)) -> list[UnknownWord]:
    """The words of the last discovery run that Folio does not know and nobody answered."""
    context_for(source_id, s)
    return open_words(s.store, source_id)


@router.post("/words", response_model=WordAnswer)
def answer_word(body: WordAnswer, s: Stores = Depends(stores)) -> WordAnswer:
    """Say what a word means. The next discovery run of every source uses it."""
    owner(s)
    try:
        answer(s.store, body.word, body.role, s.user)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return body


@router.get("/words/answers", response_model=list[Answer])
def list_answers(s: Stores = Depends(stores)) -> list[Answer]:
    """What owners said words mean, for every source."""
    return answers(s.store)


@router.post("/words/forget", response_model=ForgetBody)
def forget_word(body: ForgetBody, s: Stores = Depends(stores)) -> ForgetBody:
    """Remove an answer. Folio asks again after the next discovery run."""
    owner(s)
    forget(s.store, body.word)
    return body


@router.get("/parents", response_model=ParentQuestions)
def list_parent_questions(source_id: str, s: Stores = Depends(stores)) -> ParentQuestions:
    """The columns that match more than one table, with the answers of owners."""
    context_for(source_id, s)
    return questions(s.store, source_id)


@router.post("/parents", response_model=ParentAnswer)
def answer_parent_question(body: ParentAnswer, s: Stores = Depends(stores)) -> ParentAnswer:
    """Say which table the columns point to. The next discovery run uses it."""
    owner(s)
    context_for(body.source_id, s)
    try:
        answer_parent(s.store, body.source_id, body.columns, body.parent, s.user)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return body


@router.post("/parents/forget", response_model=ParentColumns)
def forget_parent_answer(body: ParentColumns, s: Stores = Depends(stores)) -> ParentColumns:
    """Remove the answers for these columns. Folio asks again after the next discovery run."""
    owner(s)
    context_for(body.source_id, s)
    forget_parent(s.store, body.source_id, body.columns)
    return body


@router.get("/proposals", response_model=list[ProposalView])
def proposals(s: Stores = Depends(stores)) -> list[ProposalView]:
    return list_pending(s.store)


@router.post("/proposals/confirm", response_model=ConfirmResult)
def confirm(body: ConfirmBody, s: Stores = Depends(stores)) -> ConfirmResult:
    owner(s)
    result = confirm_proposals(body.ids, s.user, s.store)
    if body.ids is not None and len(body.ids) == 1 and result.failed:
        why = result.failed[0][1]
        raise HTTPException(status_code=404 if why == NO_SUCH else 409, detail=why)
    return result


@router.post("/proposals/{proposal_id}/rename", response_model=Proposal)
def rename(proposal_id: str, body: RenameBody, s: Stores = Depends(stores)) -> Proposal:
    owner(s)
    try:
        return rename_proposal(proposal_id, body.label, s.user, s.store)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such proposal") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except GraphError as error:
        raise Conflict("This proposal is already closed.") from error


@router.post("/proposals/{proposal_id}/reject", response_model=Proposal)
def reject(proposal_id: str, body: RejectBody, s: Stores = Depends(stores)) -> Proposal:
    owner(s)
    proposal = s.graph.proposal(proposal_id)
    if proposal is not None and not is_model_proposal(proposal):
        raise HTTPException(status_code=409, detail=NOT_MODEL)
    try:
        return changes.reject_proposal(_pending(proposal_id, s), s.user, body.reason, s.store)
    except GraphError as error:
        raise Conflict("This proposal is already closed.") from error


@router.post("/metrics/{metric_id}/certify", response_model=CertifyResult)
def certify(metric_id: str, s: Stores = Depends(stores)) -> CertifyResult:
    owner(s)
    try:
        node = certify_metric(metric_id, s.user, s.store)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return CertifyResult(id=node.id, version=node.version, certified=True)


def attachment_name(name: str) -> str:
    """A file name safe inside a quoted Content-Disposition value."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name) + ".ossie.yaml"


@router.get("/export")
def export(source_id: str | None = None, s: Stores = Depends(stores)) -> Response:
    """The confirmed model as an Ossie document."""
    model = s.graph.model()
    if not model.datasets or (source_id is not None and model.source != source_id):
        raise HTTPException(status_code=404, detail="No confirmed model for that source.")
    headers = {"Content-Disposition": f'attachment; filename="{attachment_name(model.name)}"'}
    return Response(export_model(model), media_type="text/yaml", headers=headers)


@router.post("/import", response_model=ImportResult)
def import_document(body: ImportBody, s: Stores = Depends(stores)) -> ImportResult:
    """An Ossie document becomes proposals; the probes run as in discovery."""
    owner(s)
    ctx = context_for(body.source_id, s)
    try:
        source = source_for(body.source_id)
        doc = parse_document(body.document)
        payload = SourcePayload(
            name=body.source_id, dialect=source.dialect, supports_as_of=source.supports_as_of
        )
        changes, dropped = document_to_changes(doc, payload, fresh_catalog(source))
        # The importer is the proposer: another owner confirms (four eyes, as for rename).
        run = propose_changes(changes, body.source_id, ctx, by=s.user, reason_prefix="import",
                              dropped=dropped, unstated=unstated(doc), note=f"by {s.user}")
    except SourceError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except (ValueError, GraphError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return ImportResult(run=run, dropped=run.dropped)
