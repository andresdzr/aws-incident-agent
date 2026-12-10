import importlib
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

TABLE = "test-items"
PARAM = "/test/fault_mode"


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
