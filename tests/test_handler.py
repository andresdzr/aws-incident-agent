import json

import boto3
import pytest
from botocore.exceptions import ClientError
from conftest import set_fault_mode


def call(app, context, route, body=None):
    event = {"routeKey": route, "body": json.dumps(body) if body is not None else None}
    result = app.handler(event, context)
    return result["statusCode"], json.loads(result["body"])


def test_get_items_empty(app, context):
    status, body = call(app, context, "GET /items")
    assert status == 200
    assert body == {"items": []}


def test_post_then_get(app, context):
    status, created = call(app, context, "POST /items", {"name": "lápiz"})
    assert status == 201
    assert created["name"] == "lápiz"

    status, body = call(app, context, "GET /items")
    assert [item["id"] for item in body["items"]] == [created["id"]]


def test_post_without_name_is_400(app, context):
    status, _ = call(app, context, "POST /items", {"other": 1})
    assert status == 400


def test_post_invalid_json_is_400(app, context):
    result = app.handler({"routeKey": "POST /items", "body": "{no json"}, context)
    assert result["statusCode"] == 400


def test_unknown_route_is_404(app, context):
    status, _ = call(app, context, "DELETE /items")
    assert status == 404


def test_timeout_mode_calls_slow_dependency(app, context, monkeypatch):
    slept = []
    monkeypatch.setattr(app.time, "sleep", slept.append)
    set_fault_mode(app, "timeout")

    call(app, context, "GET /items")

    assert slept == [app.SLOW_DEPENDENCY_SECONDS]


def test_fault_mode_is_cached(app, context):
    assert app.get_fault_mode("r1") == "none"
    boto3.client("ssm").put_parameter(
        Name=app.FAULT_PARAM, Value="timeout", Type="String", Overwrite=True
    )
    assert app.get_fault_mode("r2") == "none"  # sigue en caché


def test_ssm_failure_falls_back_to_none(app, monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("ssm down")

    monkeypatch.setattr(app.ssm, "get_parameter", boom)
    assert app.get_fault_mode("r1") == "none"


def test_logs_are_json_with_request_id(app, context, capsys):
    call(app, context, "GET /items")
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert {line["message"] for line in lines} >= {"request_received", "request_completed"}
    assert all(line["request_id"] == "req-123" for line in lines)


def test_iam_mode_fails_with_access_denied(app, context, monkeypatch):
    def denied(**kwargs):
        error = {"Error": {"Code": "AccessDeniedException", "Message": "not authorized"}}
        raise ClientError(error, "UpdateItem")

    monkeypatch.setattr(app.table, "update_item", denied)
    set_fault_mode(app, "iam")

    with pytest.raises(ClientError, match="AccessDeniedException"):
        call(app, context, "GET /items")
