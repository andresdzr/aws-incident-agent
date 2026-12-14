"""Tests de la API de la demo pública: límites, fallos y handler (DynamoDB simulado con moto)."""

import base64
import importlib.util
import json
import urllib.error
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest

import demo_faults
import demo_limits

ROOT = Path(__file__).resolve().parent.parent
DEMO_APP = "incident-agent-demo-app"
PARAM = "/test/fault_mode"


class FakeAws:
    """Sustituye a scheduler, lambda y cloudwatch: apunta las llamadas en vez de hacerlas."""

    def __init__(self):
        self.calls = []
        self.alarms = []

    def __call__(self, name):  # ocupa el lugar de handler._client(name)
        return self

    def create_schedule(self, **kwargs):
        self.calls.append(("create_schedule", kwargs))

    def invoke(self, **kwargs):
        self.calls.append(("invoke", kwargs))

    def describe_alarms(self, **kwargs):
        return {"MetricAlarms": self.alarms}


@pytest.fixture
def limits(table):
    """demo_limits contra la tabla simulada (la fixture table viene de conftest.py)."""
    demo_limits._table.cache_clear()
    yield demo_limits
    demo_limits._table.cache_clear()


@pytest.fixture
def api(limits, monkeypatch):
    """El handler de la demo con AWS falso; devuelve (módulo, FakeAws, fallos inyectados)."""
    monkeypatch.setenv("DEMO_APP_FUNCTION", DEMO_APP)
    monkeypatch.setenv("SCHEDULER_ROLE_ARN", "arn:aws:iam::123456789012:role/test-scheduler")
    path = ROOT / "app" / "demo_api" / "handler.py"
    spec = importlib.util.spec_from_file_location("demo_api_handler", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    fake = FakeAws()
    injected = []
    monkeypatch.setattr(module, "_client", fake)
    monkeypatch.setattr(demo_faults, "inject", injected.append)
    monkeypatch.setattr(demo_faults, "fix", lambda: injected.append("fixed"))
    return module, fake, injected


@pytest.fixture
def lambda_context():
    return SimpleNamespace(
        function_name="incident-agent-demo-api",
        invoked_function_arn="arn:aws:lambda:eu-west-1:123456789012:function:incident-agent-demo-api",
    )


def break_event(fault="timeout"):
    return {"routeKey": "POST /demo/break", "body": json.dumps({"fault": fault})}


def status_event(incident_id):
    return {"routeKey": "GET /demo/status/{id}", "pathParameters": {"id": incident_id}}


def start_demo(module, context, fault="timeout") -> str:
    res = module.lambda_handler(break_event(fault), context)
    assert res["statusCode"] == 202
    return json.loads(res["body"])["incident_id"]


def status(module, incident_id) -> tuple[int, dict]:
    res = module.lambda_handler(status_event(incident_id), None)
    return res["statusCode"], json.loads(res["body"])


def move_start_back(table, incident_id, seconds):
    """Hace como si la demo hubiera empezado hace un rato."""
    started = datetime.now(UTC) - timedelta(seconds=seconds)
    table.update_item(
        Key={"pk": f"DEMO#{incident_id}"},
        UpdateExpression="SET started_at = :s",
        ExpressionAttributeValues={":s": started.isoformat(timespec="seconds")},
    )
    return started


def save_diagnosis(table, alarm_time: datetime):
    table.put_item(
        Item={
            "pk": f"DIAG#{DEMO_APP}#{alarm_time.isoformat()}",
            "diagnostico": {
                "categoria": "timeout",
                "confianza": "alta",
                "causa_probable": "La función supera su timeout de 3 s",
                "evidencias": ["REPORT ... Status: timeout"],
                "solucion_propuesta": "Quitar la dependencia lenta",
                "runbook": "lambda-timeout",
            },
            "latencia_ms": 4200,
            "coste_usd": Decimal("0.0031"),
            "herramientas": ["get_logs", "search_runbooks"],
        }
    )


# --- demo_limits.py ---


def test_lock_allows_one_demo_until_it_expires(limits):
    assert limits.acquire_lock("a", now=1000) is True
    assert limits.acquire_lock("b", now=1100) is False
    assert limits.current_demo(now=1100) == "a"
    assert limits.acquire_lock("b", now=1000 + limits.LOCK_SECONDS + 1) is True


def test_release_lock_only_frees_own_demo(limits):
    limits.acquire_lock("a", now=1000)
    limits.release_lock("b")
    assert limits.current_demo(now=1000) == "a"
    limits.release_lock("a")
    assert limits.current_demo(now=1000) is None


def test_quota_stops_at_daily_limit_and_resets_next_day(limits):
    day = 1_797_000_000
    assert all(limits.take_quota(now=day) for _ in range(limits.DAILY_QUOTA))
    assert limits.take_quota(now=day) is False
    assert limits.take_quota(now=day + 86400) is True


# --- demo_faults.py ---


def test_inject_sets_fault_param_and_rejects_unknown(table, monkeypatch):
    monkeypatch.setenv("FAULT_PARAM", PARAM)
    demo_faults._ssm.cache_clear()
    ssm = boto3.client("ssm")
    ssm.put_parameter(Name=PARAM, Value="none", Type="String")

    demo_faults.inject("iam")
    assert ssm.get_parameter(Name=PARAM)["Parameter"]["Value"] == "iam"
    with pytest.raises(ValueError):
        demo_faults.inject("borrar-todo")
    demo_faults._ssm.cache_clear()


def test_send_traffic_counts_error_codes(monkeypatch):
    def broken_api(url, timeout):
        raise urllib.error.HTTPError(url, 500, "Internal Server Error", None, None)

    monkeypatch.setenv("DEMO_APP_URL", "https://example.invalid/items")
    monkeypatch.setattr(demo_faults.urllib.request, "urlopen", broken_api)
    monkeypatch.setattr(demo_faults.time, "sleep", lambda s: None)
    assert demo_faults.send_traffic(count=3) == {500: 3}


# --- handler.py: POST /demo/break ---


def test_break_injects_schedules_fix_and_sends_traffic(api, lambda_context, table):
    module, fake, injected = api
    incident_id = start_demo(module, lambda_context, "throttle")

    assert len(incident_id) == 32
    assert injected == ["throttle"]
    assert table.get_item(Key={"pk": f"DEMO#{incident_id}"})["Item"]["fault"] == "throttle"

    (name1, schedule), (name2, invoke) = fake.calls
    assert name1 == "create_schedule" and name2 == "invoke"
    assert schedule["Name"] == f"incident-agent-demo-fix-{incident_id}"
    assert schedule["ActionAfterCompletion"] == "DELETE"
    assert json.loads(schedule["Target"]["Input"]) == {"action": "fix", "incident_id": incident_id}
    assert invoke["InvocationType"] == "Event"
    assert json.loads(invoke["Payload"])["action"] == "traffic"


def test_break_accepts_base64_body(api, lambda_context):
    module, _, injected = api
    event = break_event("iam")
    event["body"] = base64.b64encode(event["body"].encode()).decode()
    event["isBase64Encoded"] = True
    assert module.lambda_handler(event, lambda_context)["statusCode"] == 202
    assert injected == ["iam"]


@pytest.mark.parametrize("body", ['{"fault": "rm -rf"}', "{}", "no es json", "[1, 2]"])
def test_break_rejects_bad_fault(api, lambda_context, body):
    module, fake, injected = api
    event = {"routeKey": "POST /demo/break", "body": body}
    assert module.lambda_handler(event, lambda_context)["statusCode"] == 400
    assert injected == [] and fake.calls == []


def test_second_break_follows_running_demo(api, lambda_context):
    module, _, injected = api
    first = start_demo(module, lambda_context)

    res = module.lambda_handler(break_event("iam"), lambda_context)
    assert res["statusCode"] == 409
    assert json.loads(res["body"]) == {"incident_id": first}
    assert injected == ["timeout"]


def test_break_without_quota_returns_429_and_frees_lock(api, lambda_context, limits):
    module, _, injected = api
    for _ in range(limits.DAILY_QUOTA):
        limits.take_quota()

    assert module.lambda_handler(break_event(), lambda_context)["statusCode"] == 429
    assert injected == []
    assert limits.current_demo() is None


# --- handler.py: GET /demo/status/{id} ---


@pytest.mark.parametrize("incident_id", ["no-existe", "a" * 32, "../DEMO#LOCK"])
def test_status_unknown_demo_is_404(api, incident_id):
    module, _, _ = api
    assert status(module, incident_id)[0] == 404


def test_status_goes_from_injected_to_done(api, lambda_context, table):
    module, fake, _ = api
    incident_id = start_demo(module, lambda_context)
    code, body = status(module, incident_id)
    assert code == 200 and body["phase"] == "injected" and body["fault"] == "timeout"

    started = move_start_back(table, incident_id, 120)
    alarm_time = started + timedelta(seconds=80)
    fake.alarms = [{"AlarmName": f"{DEMO_APP}-errors", "StateUpdatedTimestamp": alarm_time}]
    assert status(module, incident_id)[1]["phase"] == "diagnosing"

    fake.alarms[0]["StateUpdatedTimestamp"] = datetime.now(UTC)
    assert status(module, incident_id)[1]["phase"] == "alarm"

    save_diagnosis(table, alarm_time)
    _, body = status(module, incident_id)
    assert body["phase"] == "done"
    ready = alarm_time + timedelta(milliseconds=4200)
    assert body["diagnosed_at"] == ready.isoformat(timespec="seconds")
    assert body["diagnosis"]["categoria"] == "timeout"
    assert body["diagnosis"]["runbook"] == "lambda-timeout"
    assert body["diagnosis"]["coste_usd"] == 0.0031
    assert body["diagnosis"]["latencia_ms"] == 4200
    assert body["diagnosis"]["herramientas"] == ["get_logs", "search_runbooks"]


def test_status_ignores_old_alarms_and_diagnoses(api, lambda_context, table):
    module, fake, _ = api
    incident_id = start_demo(module, lambda_context)
    before = datetime.now(UTC) - timedelta(hours=1)
    fake.alarms = [{"AlarmName": f"{DEMO_APP}-errors", "StateUpdatedTimestamp": before}]
    save_diagnosis(table, before)

    assert status(module, incident_id)[1]["phase"] == "injected"


# --- handler.py: acciones internas ---


def test_fix_repairs_marks_demo_and_keeps_lock(api, lambda_context, limits):
    module, _, injected = api
    incident_id = start_demo(module, lambda_context)

    assert module.lambda_handler({"action": "fix", "incident_id": incident_id}, None) == {
        "status": "fixed"
    }
    assert injected == ["timeout", "fixed"]
    assert status(module, incident_id)[1]["phase"] == "fixed"
    assert limits.current_demo() == incident_id


def test_traffic_action_calls_send_traffic(api, monkeypatch):
    module, _, _ = api
    monkeypatch.setattr(demo_faults, "send_traffic", lambda: {500: 15})
    res = module.lambda_handler({"action": "traffic", "incident_id": "x"}, None)
    assert res == {"status": "traffic_sent", "codes": {500: 15}}


def test_unknown_event_is_404(api):
    module, _, _ = api
    assert module.lambda_handler({"foo": "bar"}, None)["statusCode"] == 404
