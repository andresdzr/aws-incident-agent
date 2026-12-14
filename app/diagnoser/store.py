"""DynamoDB: candado de deduplicación y guardado de diagnósticos."""

import functools
import json
import os
import time
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

LOCK_SECONDS = 300


@functools.cache
def _table():
    return boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def acquire_lock(function_name: str, now: int | None = None) -> bool:
    """True si este evento es el primero de la función en los últimos 5 minutos."""
    now = int(time.time()) if now is None else now
    try:
        _table().put_item(
            Item={"pk": f"LOCK#{function_name}", "expires_at": now + LOCK_SECONDS},
            ConditionExpression="attribute_not_exists(pk) OR expires_at < :now",
            ExpressionAttributeValues={":now": now},
        )
        return True
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def release_lock(function_name: str) -> None:
    _table().delete_item(Key={"pk": f"LOCK#{function_name}"})


def _to_item(data: dict) -> dict:
    # boto3 no acepta float en DynamoDB: el ida y vuelta por JSON los convierte en Decimal
    return json.loads(json.dumps(data), parse_float=Decimal)


def save_diagnosis(function_name: str, alarm_time: str, data: dict) -> None:
    item = _to_item(data)
    item["pk"] = f"DIAG#{function_name}#{alarm_time}"
    _table().put_item(Item=item)


def save_eval(run_id: str, scenario: str, variant: str, model_id: str, data: dict) -> str:
    """Resultado de evaluación. Sin TTL: RESULTS.md enlaza a estas claves."""
    pk = f"EVAL#{run_id}#{scenario}#{variant}#{model_id}"
    item = _to_item(data)
    item["pk"] = pk
    _table().put_item(Item=item)
    return pk
