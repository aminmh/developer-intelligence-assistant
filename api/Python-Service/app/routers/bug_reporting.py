"""Installation-wide reporting routes, called by the authenticated web proxy."""

import os
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Response

from infra.bug_reporting import external_event, reporter


def authorize(secret: str = Header(default="", alias="X-Internal-Secret")):
    expected = os.getenv("RAG_CALLBACK_SECRET", "")
    if not expected or expected == "change-me" or not secrets.compare_digest(secret.encode(), expected.encode()):
        raise HTTPException(401, "Unauthorized")


router = APIRouter(prefix="/bug-reporting", dependencies=[Depends(authorize)])


@router.get("")
def read_status():
    return reporter().status()


@router.put("")
def set_active(body: dict):
    if set(body) != {"active"} or type(body["active"]) is not bool:
        raise HTTPException(422, "Expected an active boolean")
    return reporter().configure(body["active"])


@router.post("/events", status_code=204)
def record_event(body: dict):
    generation = body.pop("generation", None)
    if (generation is not None or body.get("component") == "ui") and (type(generation) is not int or generation < 0):
        raise HTTPException(422, "Invalid consent generation")
    try:
        event = external_event(body)
    except ValueError as error:
        raise HTTPException(422, "Invalid event") from error
    reporter().capture(event, generation)
    return Response(status_code=204)
