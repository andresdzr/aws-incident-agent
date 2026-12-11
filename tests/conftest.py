import importlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

ROOT = Path(__file__).resolve().parent.parent

TABLE = "test-items"
PARAM = "/test/fault_mode"


# --- App de demostración (fase 2) ---


@pytest.fixture
def app(monkeypatch):
    """Importa el handler dentro de un AWS simulado con tabla y parámetro."""
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("TABLE_NAME", TABLE)
    monkeypatch.setenv("FAULT_PARAM", PARAM)

    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName=TABLE,
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        boto3.client("ssm").put_parameter(Name=PARAM, Value="none", Type="String")

        import handler

        importlib.reload(handler)  # clientes boto3 nuevos, dentro del mock
        yield handler


@pytest.fixture
def context():
    return SimpleNamespace(aws_request_id="req-123")


def set_fault_mode(app, value):
    """Cambia el parámetro y vacía la caché de 5 s."""
    boto3.client("ssm").put_parameter(Name=PARAM, Value=value, Type="String", Overwrite=True)
    app._fault_cache["expires"] = 0.0


# --- Agente diagnosticador (fase 4) ---


@pytest.fixture
def alarm_event() -> dict:
    path = ROOT / "tests" / "fixtures" / "alarm_event.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def aws_env(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("TABLE_NAME", "test-diagnoses")


@pytest.fixture
def table(aws_env):
    import store

    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="test-diagnoses",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        store._table.cache_clear()
        yield boto3.resource("dynamodb").Table("test-diagnoses")
        store._table.cache_clear()


@pytest.fixture
def diagnoser_handler():
    path = ROOT / "app" / "diagnoser" / "handler.py"
    spec = importlib.util.spec_from_file_location("diagnoser_handler", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
