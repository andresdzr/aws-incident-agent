"""Límites de la demo pública: una demo a la vez y un cupo diario, en DynamoDB."""

import functools
import os
import time
from datetime import UTC, datetime

import boto3
from botocore.exceptions import ClientError

DAILY_QUOTA = int(os.environ.get("DAILY_QUOTA", "10"))
# fallo + alarma (~80 s) + diagnóstico + arreglo (~4 min) + alarma de vuelta a OK, por
# encima de los 5 min de deduplicación, y lo bastante largo para que los logs de esta demo
# ya no entren en la ventana de 10 min del agente cuando salte la siguiente
LOCK_SECONDS = 13 * 60
LOCK_KEY = {"pk": "DEMO#LOCK"}


@functools.cache
def _table():
    return boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def _condition_failed(err: ClientError) -> bool:
    return err.response["Error"]["Code"] == "ConditionalCheckFailedException"


def acquire_lock(incident_id: str, now: int | None = None) -> bool:
    """True si no había otra demo en curso y el candado es ahora nuestro."""
    now = int(time.time()) if now is None else now
    try:
        _table().put_item(
            Item={**LOCK_KEY, "incident_id": incident_id, "expires_at": now + LOCK_SECONDS},
            ConditionExpression="attribute_not_exists(pk) OR expires_at < :now",
            ExpressionAttributeValues={":now": now},
        )
        return True
    except ClientError as err:
        if _condition_failed(err):
            return False
        raise


def current_demo(now: int | None = None) -> str | None:
    """El incident_id de la demo en curso, o None si no hay ninguna."""
    now = int(time.time()) if now is None else now
    item = _table().get_item(Key=LOCK_KEY, ConsistentRead=True).get("Item")
    if item and item["expires_at"] >= now:
        return item["incident_id"]
    return None


def release_lock(incident_id: str) -> None:
    """Suelta el candado solo si sigue siendo de esta demo."""
    try:
        _table().delete_item(
            Key=LOCK_KEY,
            ConditionExpression="incident_id = :id",
            ExpressionAttributeValues={":id": incident_id},
        )
    except ClientError as err:
        if not _condition_failed(err):
            raise


def take_quota(now: int | None = None) -> bool:
    """Suma una demo al contador de hoy (UTC). False si el cupo ya está gastado."""
    now = int(time.time()) if now is None else now
    day = datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%d")
    try:
        _table().update_item(
            Key={"pk": f"DEMO#QUOTA#{day}"},
            UpdateExpression="ADD used :one SET expires_at = :ttl",
            ConditionExpression="attribute_not_exists(used) OR used < :max",
            ExpressionAttributeValues={":one": 1, ":max": DAILY_QUOTA, ":ttl": now + 2 * 86400},
        )
        return True
    except ClientError as err:
        if _condition_failed(err):
            return False
        raise
