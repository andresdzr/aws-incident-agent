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
