"""tusd asks before it stores a byte (.archcore/installation/public-server-mode.spec.md clause 14)."""
from __future__ import annotations

import pytest

from index.upload_service import upload_service
import main


@pytest.fixture
def upload():
    session = upload_service.create_tus_session("app.zip", 1000, "shop")
    return {"Size": 1000, "SizeIsDeferred": False, "MetaData": {
        "upload_kind": "rag-document", "upload_session_id": session["upload_session_id"], "upload_token": session["upload_token"]}}


def refused(upload) -> bool:
    answer = main.tusd_hook({"Type": "pre-create", "Event": {"Upload": upload}})
    assert answer == {} or (answer["RejectUpload"] is True and answer["HTTPResponse"]["StatusCode"] == 401)
    return answer != {}


def test_an_upload_with_its_session_starts(upload):
    assert not refused(upload)
    assert not refused({**upload, "Size": 10})


@pytest.mark.parametrize("change", [
    {"Size": 1001}, {"Size": None}, {"SizeIsDeferred": True}, {"MetaData": None}, {"MetaData": {}},
])
def test_an_upload_that_is_larger_undeclared_or_anonymous_is_refused(upload, change):
    assert refused({**upload, **change})


@pytest.mark.parametrize("change", [
    {"upload_token": "forged"}, {"upload_token": ""}, {"upload_session_id": "another"}, {"upload_kind": "zip"},
])
def test_an_upload_with_another_identity_is_refused(upload, change):
    assert refused({**upload, "MetaData": {**upload["MetaData"], **change}})


def test_a_token_signed_with_another_key_is_refused(upload, monkeypatch):
    monkeypatch.setattr("index.upload_service.settings.upload_token_secret", "another-secret-of-32-characters-!!")
    assert refused(upload)
