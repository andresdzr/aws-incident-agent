"""Tests de las herramientas del agente (fase 5)."""

import json
from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

import evidence
import tools

NOW = datetime(2026, 12, 11, 20, 0, tzinfo=UTC)
FN = "incident-agent-demo-app"
TABLE_ARN = "arn:aws:dynamodb:eu-west-1:123456789012:table/incident-agent-items"


def test_tool_config_matches_handlers():
    names = [tool["toolSpec"]["name"] for tool in tools.TOOL_CONFIG["tools"]]
    assert names == list(tools.HANDLERS)


def test_rejects_functions_outside_project():
    content, status = tools.run("get_function_config", {"function": "otra-funcion"}, NOW)
    assert status == "error"
    assert "incident-agent-" in content["error"]


def test_unknown_tool_is_error():
    content, status = tools.run("delete_everything", {}, NOW)
    assert status == "error"


def test_get_logs_caps_minutes_and_uses_default_pattern(monkeypatch):
    calls = []
    monkeypatch.setattr(evidence, "get_logs", lambda *args: calls.append(args) or ["[x1] ok"])

    content, status = tools.run("get_logs", {"function": FN, "minutes": 500}, NOW)

    assert status == "success"
    assert content == {"result": ["[x1] ok"]}
    function, since, until, pattern = calls[0]
    assert until - since == tools.timedelta(minutes=tools.MAX_MINUTES)
    assert pattern == evidence.LOG_PATTERN


def test_get_metrics_validates_metric():
    content, status = tools.run(
        "get_metrics", {"function": FN, "metric": "CPU", "stat": "Sum"}, NOW
    )
    assert status == "error"


@pytest.fixture
def iam_role(aws_env):
    with mock_aws():
        tools._iam.cache_clear()
        iam = boto3.client("iam")
        iam.create_role(RoleName=FN, AssumeRolePolicyDocument="{}")
        policy = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["dynamodb:Scan", "dynamodb:PutItem"],
                    "Resource": TABLE_ARN,
                }
            ],
        }
        iam.put_role_policy(RoleName=FN, PolicyName="demo-app", PolicyDocument=json.dumps(policy))
        yield FN
        tools._iam.cache_clear()


def test_iam_policy_summary_lists_statements(iam_role):
    content, status = tools.run("get_iam_policy_summary", {"role": iam_role}, NOW)

    assert status == "success"
    statement = content["result"]["inline_statements"][0]
    assert statement["actions"] == ["dynamodb:Scan", "dynamodb:PutItem"]


def test_iam_simulation_denies_missing_action(iam_role, monkeypatch):
    calls = []

    def fake_simulate(**kwargs):  # moto no implementa SimulatePrincipalPolicy
        calls.append(kwargs)
        return {"EvaluationResults": [{"EvalDecision": "implicitDeny"}]}

    monkeypatch.setattr(tools._iam(), "simulate_principal_policy", fake_simulate)
    args = {"role": iam_role, "action": "dynamodb:UpdateItem", "resource": TABLE_ARN}

    content, status = tools.run("get_iam_policy_summary", args, NOW)

    assert status == "success"
    assert content["result"]["simulation"]["decision"] == "implicitDeny"
    assert calls[0]["PolicySourceArn"].endswith(f"role/{iam_role}")


@pytest.fixture
def items_table(aws_env):
    with mock_aws():
        tools._dynamodb.cache_clear()
        boto3.client("dynamodb").create_table(
            TableName="incident-agent-items",
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        yield "incident-agent-items"
        tools._dynamodb.cache_clear()


def test_check_resource_existing_table(items_table):
    content, status = tools.run("check_resource", {"table": items_table}, NOW)

    assert status == "success"
    assert content["result"] == {"table": items_table, "exists": True, "status": "ACTIVE"}


def test_check_resource_missing_table_lists_project_tables(items_table):
    arn = "arn:aws:dynamodb:eu-west-1:123456789012:table/incident-agent-items-v2"

    content, status = tools.run("check_resource", {"table": arn}, NOW)

    assert status == "success"
    result = content["result"]
    assert result["table"] == "incident-agent-items-v2"  # el ARN se reduce al nombre
    assert result["exists"] is False
    assert result["project_tables"] == [items_table]  # test-diagnoses no es del proyecto


def test_check_resource_rejects_tables_outside_project(items_table):
    content, status = tools.run("check_resource", {"table": "otra-tabla"}, NOW)
    assert status == "error"
    assert "incident-agent-" in content["error"]


HITS = [
    {"distance": 0.40, "metadata": {"runbook": "a", "seccion": "Fix", "texto": "A fix"}},
    {"distance": 0.45, "metadata": {"runbook": "b", "seccion": "Symptoms", "texto": "B sym"}},
    {"distance": 0.50, "metadata": {"runbook": "a", "seccion": "Symptoms", "texto": "A sym"}},
    {"distance": 0.60, "metadata": {"runbook": "c", "seccion": "Fix", "texto": "C fix"}},
]


def test_group_by_runbook_keeps_order_and_limit():
    groups = tools.group_by_runbook(HITS, k=2)
    assert [g["runbook"] for g in groups] == ["a", "b"]
    assert groups[0]["secciones"] == ["A fix", "A sym"]
    assert groups[0]["distancia"] == 0.4


def test_search_runbooks_requires_query():
    content, status = tools.run("search_runbooks", {"query": "  "}, NOW)
    assert status == "error"


def test_search_runbooks_queries_index(monkeypatch):
    calls = []

    class FakeS3Vectors:
        def query_vectors(self, **kwargs):
            calls.append(kwargs)
            return {"vectors": HITS}

    monkeypatch.setattr(tools, "_embed", lambda text: [0.1] * 1024)
    monkeypatch.setattr(tools, "_s3vectors", lambda: FakeS3Vectors())

    content, status = tools.run("search_runbooks", {"query": "Throttles 503", "k": 9}, NOW)

    assert status == "success"
    assert len(content["result"]) == 3  # k se limita a MAX_RUNBOOKS
    assert calls[0]["returnMetadata"] is True
    assert calls[0]["indexName"] == tools.RUNBOOKS_INDEX
