"""Internal endpoints for data checks (.archcore/data-repair/data-checks-and-repair.spec.md).

The web server checks the user's role in the project and names them in ``X-User-Id``; this service trusts the internal
secret only. No endpoint accepts SQL, and the body that stores a run has no field for sample rows.
"""
from __future__ import annotations

import base64
import hashlib
import io
import zipfile
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from data_checks.draft import DraftFailed, DraftUnavailable, draft_check
from data_checks.model import Check, CheckError, parse_check
from data_checks.receipts import InvalidReceipt, verify
from data_checks.package import MAX_ROWS, render_package, write_files
from data_checks.repair import RULES, Repair, RepairError, parse_repair
from data_checks.sql import DIALECTS, RenderError, render_file
from data_checks.store import Conflict, DataCheckStore
from data_checks.suggest import suggest
from guardrails.secrets import GuardrailError
from telemetry.http import authorize_internal

router = APIRouter(prefix="/data-checks/projects/{project_id}", tags=["Data checks"],
                   dependencies=[Depends(authorize_internal)])

_SLUG = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$"
ProjectId = Annotated[str, Path(pattern=_SLUG)]
CheckId = Annotated[str, Path(pattern=r"^dc_[0-9a-f]{32}$")]
UserId = Annotated[str, Header(alias="X-User-Id", min_length=1, max_length=255)]
Origin = Annotated[str, Header(alias="X-Application-Origin", max_length=512)]
Text = Annotated[str, Field(min_length=1, max_length=512)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Count = Annotated[int, Field(ge=0)]
Moment = Annotated[str, Field(max_length=40, pattern=r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}:\d{2}(\.\d{1,9})?([+-]\d{2}(:?\d{2})?|Z)?)?$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SourceReference(Strict):
    file: Text
    line: int = Field(ge=1)
    symbol: Text | None = None


class NewCheck(Strict):
    definition: dict[str, Any]
    origin: Literal["database", "data_library", "drafted_by_ai", "manual"]
    revision_id: str = Field("", pattern=r"^(rev_[0-9a-f]{32})?$")
    source_references: list[SourceReference] = Field(default_factory=list, max_length=50)
    rule_document_id: Text | None = None


class ChangedCheck(Strict):
    definition: dict[str, Any]
    version: int = Field(ge=1)


class StatusChange(Strict):
    status: Literal["draft", "confirmed", "dismissed"]
    version: int = Field(ge=1)


class NewRepair(Strict):
    repair: dict[str, Any]
    version: int = Field(ge=1)


class PackageRequest(NewRepair):
    preview: dict[str, Any]
    row_limit: int = Field(ge=1)
    cause: Literal["fixed", "not_fixed", "unknown"]
    # Shown in the guide of the package, so it has to stay one plain word.
    cause_revision: str | None = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_./-]{0,127}$")


class ColumnFacts(Strict):
    name: Text
    type: str = Field(min_length=1, max_length=65_536)          # an enum lists all of its values
    collation: list[Text] | None = Field(None, min_length=1, max_length=2)


class PreviewSummary(Strict):
    """What the helper signs for a preview: counts and types, and no value of a row."""

    kind: Literal["preview"]
    rows_checked: Count
    bad_rows: Count
    rows_to_change: Count
    time_zone: str | None = Field(None, pattern=r"^[A-Za-z0-9_+:/-]{1,64}$")
    on_update: list[Text] = Field(max_length=64)
    references_known: bool
    key: list[ColumnFacts] = Field(min_length=1, max_length=32)
    column: ColumnFacts


class EnvironmentSetting(Strict):
    enabled: bool


class RunSummary(Strict):
    """What the renderer's summary statement returns. Anything else is refused, so no row value fits in."""

    kind: Literal["summary"]
    rows_checked: Count
    bad_rows: Count
    missing_parents: Count | None = None
    soft_deleted_parents: Count | None = None
    earliest: Moment | None = None
    latest: Moment | None = None


class RunProvenance(Strict):
    project_id: Text
    check_sha256: Digest
    environment: Text
    host_id: Text
    container_id: Digest
    image_id: Text
    engine: Text
    engine_version: Text
    database: Text
    ran_at: Moment


class SchemaColumn(Strict):
    name: Text
    type: Text


class SchemaKey(Strict):
    columns: list[Text] = Field(min_length=1, max_length=16)
    target_namespace: Text | None = None
    target_table: Text
    target_columns: list[Text] = Field(min_length=1, max_length=16)


class SchemaTable(Strict):
    namespace: Text | None = None
    name: Text
    columns: list[SchemaColumn] = Field(max_length=2000)
    primary_key: list[Text] = Field(default_factory=list, max_length=16)
    foreign_keys: list[SchemaKey] = Field(default_factory=list, max_length=200)
    enums: dict[Text, list[str]] = Field(default_factory=dict)


class DraftRequest(Strict):
    """The schema comes from the browser. It only narrows what a draft can name: a run compares it with the live catalog."""

    description: str = Field(min_length=5, max_length=2000)
    engine: str = Field(max_length=32)
    table: int = Field(ge=0)                 # its place in tables
    tables: list[SchemaTable] = Field(min_length=1, max_length=5000)


class PreviewProvenance(Strict):
    project_id: Text
    repair_sha256: Digest
    environment: Text
    host_id: Text
    container_id: Digest
    image_id: Text
    engine: Text
    engine_version: Text
    database: Text
    ran_at: Moment


def _store() -> DataCheckStore:
    return DataCheckStore()


def _definition(value: dict[str, Any]) -> Check:
    try:
        return parse_check(value)
    except CheckError as exc:
        raise HTTPException(422, str(exc)) from exc


def _found(action, *args, **kwargs) -> Any:
    """The store's answer, with its refusals as HTTP errors."""
    try:
        return action(*args, **kwargs)
    except KeyError as exc:
        raise HTTPException(404, "Data check not found.") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/checks")
def list_checks(project_id: ProjectId, namespace: str | None = Query(None, max_length=128),
                table: str | None = Query(None, max_length=128)) -> dict[str, Any]:
    return {"checks": _store().list(project_id, namespace=namespace, table=table)}


@router.post("/checks", status_code=201)
def create_check(project_id: ProjectId, body: NewCheck, user: UserId) -> dict[str, Any]:
    return {"check": _store().create(
        project_id, _definition(body.definition), origin=body.origin, actor=user, revision_id=body.revision_id,
        source_references=[item.model_dump() for item in body.source_references],
        rule_document_id=body.rule_document_id)}


@router.get("/checks/{check_id}")
def get_check(project_id: ProjectId, check_id: CheckId) -> dict[str, Any]:
    store = _store()
    check = _found(store.get, project_id, check_id)
    return {"check": check, "runs": _found(store.runs, project_id, check_id), "repair_rules": RULES[check["kind"]],
            "repairs": _found(store.repairs, project_id, check_id)}


@router.post("/checks/{check_id}/repair")
def check_repair(project_id: ProjectId, check_id: CheckId, body: NewRepair) -> dict[str, Any]:
    """Whether a repair rule fits this version of the check, and the digest that a preview of both is bound to."""
    check, repair = _repair(project_id, check_id, body)
    return {"repair": repair.definition, "digest": repair.digest(check)}


@router.post("/checks/{check_id}/package")
def download_package(project_id: ProjectId, check_id: CheckId, body: PackageRequest, user: UserId, origin: Origin = "") -> dict[str, Any]:
    """The repair as SQL files, for a preview of exactly this check and rule that the helper signed for this user."""
    try:
        receipt = verify(body.preview, operation="preview", user=user, origin=origin)
        summary = PreviewSummary.model_validate(body.preview["summary"])
        provenance = PreviewProvenance.model_validate(body.preview["provenance"])
    except InvalidReceipt as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(422, "The signed preview does not have the expected form.") from exc
    if provenance.project_id != project_id:
        raise HTTPException(403, "This preview belongs to another project.")
    check, repair = _repair(project_id, check_id, body)
    if provenance.repair_sha256 != repair.digest(check):
        raise HTTPException(409, "The check or the repair changed after this preview. Make a new preview.")
    if body.row_limit > MAX_ROWS:
        raise HTTPException(422, f"A repair can change at most {MAX_ROWS:,} rows. Add a filter to the check, so that the work is split.")
    if (body.cause == "fixed") != (body.cause_revision is not None):
        raise HTTPException(422, "Name the revision or commit that fixed the cause, and only then.")
    repair_table = f"dia_repair_{hashlib.sha256(receipt.encode()).hexdigest()[:12]}"
    try:
        statements = render_package(check, repair, provenance.engine, [part.model_dump() for part in summary.key],
                                    summary.column.model_dump(), body.row_limit, repair_table, summary.time_zone,
                                    summary.on_update)
    except RenderError as exc:
        raise HTTPException(422, str(exc)) from exc
    files = write_files(statements, provenance.engine, limit=body.row_limit, expected=summary.rows_to_change, bad_rows=summary.bad_rows,
                        repair_table=repair_table, time_zone=summary.time_zone, untouched=summary.on_update,
                        references_known=summary.references_known,
                        table=check.table[1], cause=body.cause, revision=body.cause_revision, tested_on=provenance.environment)
    saved = _found(_store().record_repair, project_id, check_id, version=body.version, actor=user, digest=provenance.repair_sha256,
                   rule=repair.rule, column_name=repair.column, repair_table=repair_table, row_limit=body.row_limit,
                   rows_to_change=summary.rows_to_change, cause=body.cause, cause_revision=body.cause_revision,
                   environment=provenance.environment, engine=provenance.engine, database=provenance.database,
                   previewed_at=provenance.ran_at)
    return {"repair": saved, "files": files, "archive": {"name": f"{repair_table}.zip", "base64": _zip(files)}}


def _zip(files: list[dict[str, str]]) -> str:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in files:
            archive.writestr(item["name"], item["content"])
    return base64.b64encode(buffer.getvalue()).decode()


def _repair(project_id: str, check_id: str, body: NewRepair) -> tuple[Check, Repair]:
    saved = _found(_store().get, project_id, check_id)
    if saved["version"] != body.version:
        raise HTTPException(409, "Someone changed this check. Reload it and try again.")
    if saved["status"] != "confirmed":
        raise HTTPException(409, "Confirm the check before you repair its rows.")
    check = _definition(saved["definition"])
    try:
        return check, parse_repair(body.repair, check)
    except RepairError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/checks/{check_id}/query")
def download_query(project_id: ProjectId, check_id: CheckId, engine: Annotated[str, Query(max_length=32)],
                   key: Annotated[list[Text], Query(max_length=16)] = []) -> dict[str, Any]:
    """The query to run by hand where the helper cannot. ``key`` is the primary key, which the check does not know."""
    check = _found(_store().get, project_id, check_id)
    try:
        return {"filename": f"data-check-{check_id[3:11]}.sql", "sql": render_file(_definition(check["definition"]), engine, key)}
    except RenderError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/checks/{check_id}")
def change_check(project_id: ProjectId, check_id: CheckId, body: ChangedCheck, user: UserId) -> dict[str, Any]:
    return {"check": _found(_store().change, project_id, check_id, _definition(body.definition),
                            version=body.version, actor=user)}


@router.put("/checks/{check_id}/status")
def set_check_status(project_id: ProjectId, check_id: CheckId, body: StatusChange, user: UserId) -> dict[str, Any]:
    return {"check": _found(_store().set_status, project_id, check_id, body.status, version=body.version, actor=user)}


@router.delete("/checks/{check_id}", status_code=204, response_model=None)
def delete_check(project_id: ProjectId, check_id: CheckId) -> None:
    _found(_store().delete, project_id, check_id)


@router.post("/checks/{check_id}/runs", status_code=201)
def store_run(project_id: ProjectId, check_id: CheckId, body: dict[str, Any], user: UserId,
              origin: Origin = "") -> dict[str, Any]:
    """Store the summary the helper signed for this user. An invalid signature stores nothing."""
    try:
        receipt = verify(body, operation="check", user=user, origin=origin)
    except InvalidReceipt as exc:
        raise HTTPException(403, str(exc)) from exc
    try:
        summary = RunSummary.model_validate(body["summary"])
        provenance = RunProvenance.model_validate(body["provenance"])
    except ValidationError as exc:
        # The input is left out of the message: it could hold a row value.
        raise HTTPException(422, "The signed result does not have the expected form.") from exc
    if provenance.project_id != project_id:
        raise HTTPException(403, "This result belongs to another project.")
    if provenance.engine not in DIALECTS or summary.bad_rows > summary.rows_checked:
        raise HTTPException(422, "The signed result does not have the expected form.")
    store = _store()
    check = _found(store.get, project_id, check_id)
    if not check["definition"]["parameters"]["time_column"] and (summary.earliest or summary.latest):
        raise HTTPException(422, "The result holds a time, but the check names no time column.")
    return {"run": _found(store.record_run, project_id, check_id, digest=provenance.check_sha256, receipt=receipt,
                          summary=summary.model_dump(), source=provenance.model_dump(), actor=user)}


@router.post("/suggestions")
def list_suggestions(project_id: ProjectId, body: dict[str, Any], user: UserId, origin: Origin = "") -> dict[str, Any]:
    """Checks to offer for the live catalog the helper just signed. Nothing is stored, and a check that the project
    already has, dismissed ones too, is not suggested again. A filter or time column added to it changes nothing there."""
    try:
        verify(body, operation="describe", user=user, origin=origin)
    except InvalidReceipt as exc:
        raise HTTPException(403, str(exc)) from exc
    catalog, provenance = body["summary"], body["provenance"]
    if provenance["project_id"] != project_id:
        raise HTTPException(403, "This result belongs to another project.")
    known = {_subject(check["definition"]) for check in _store().list(project_id)}
    return {"suggestions": [item for item in suggest(catalog["schema"], catalog["facts"], provenance["engine"])
                            if _subject(item["definition"]) not in known]}


def _subject(definition: dict[str, Any]) -> str:
    """What the check is about, without what a developer adds to narrow it."""
    parameters = {**definition["parameters"], "time_column": None}
    return Check({**definition, "parameters": parameters, "filter": None}).digest()


@router.post("/draft")
def draft(project_id: ProjectId, body: DraftRequest) -> dict[str, Any]:
    """A check drafted by the external model from a description. Nothing is stored until a person saves it."""
    if body.table >= len(body.tables):
        raise HTTPException(422, "Choose a table of the schema.")
    tables = [table.model_dump() for table in body.tables]
    try:
        return draft_check(project_id, body.description, tables[body.table], tables, body.engine)
    except (DraftUnavailable, GuardrailError) as exc:
        raise HTTPException(409, str(exc)) from exc
    except DraftFailed as exc:
        raise HTTPException(502, str(exc)) from exc
    except RenderError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/environments")
def list_environments(project_id: ProjectId) -> dict[str, Any]:
    return {"environments": _store().environments(project_id)}


@router.put("/environments/{environment}")
def set_environment(project_id: ProjectId, environment: Annotated[str, Path(pattern=_SLUG)], body: EnvironmentSetting,
                    user: UserId) -> dict[str, Any]:
    """The web server allows this for a project admin only, after they confirm that it is not production."""
    return {"environment": _store().set_environment(project_id, environment, body.enabled, actor=user)}
