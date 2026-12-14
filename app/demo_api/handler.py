"""API de la demo pública: romper, consultar el estado y arreglar (programado)."""

import base64
import functools
import json
import logging
import os
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr

import demo_faults
import demo_limits

logger = logging.getLogger()
logger.setLevel(logging.INFO)

FIX_AFTER_SECONDS = 4 * 60  # alarma (~80 s) + diagnóstico (~10 s) con margen
ALARM_SHOWN_SECONDS = 5  # cuánto se ve la fase "alarm" antes de pasar a "diagnosing"
DEMO_TTL_SECONDS = 86400
ID_PATTERN = re.compile(r"[0-9a-f]{32}")


@functools.cache
def _table():
    return boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


@functools.cache
def _client(name: str):
    return boto3.client(name)


def _json_default(value):
    if isinstance(value, Decimal):  # DynamoDB devuelve los números como Decimal
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"No serializable: {type(value)}")


def _response(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body, default=_json_default, ensure_ascii=False),
    }


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---------- POST /demo/break ----------


def _schedule_fix(incident_id: str, function_arn: str) -> None:
    """Programa el arreglo para dentro de 4 min, aunque el visitante cierre la página."""
    at = datetime.now(UTC) + timedelta(seconds=FIX_AFTER_SECONDS)
    _client("scheduler").create_schedule(
        Name=f"incident-agent-demo-fix-{incident_id}",
        ScheduleExpression=f"at({at:%Y-%m-%dT%H:%M:%S})",
        ScheduleExpressionTimezone="UTC",
        FlexibleTimeWindow={"Mode": "OFF"},
        ActionAfterCompletion="DELETE",  # se borra solo tras ejecutarse
        Target={
            "Arn": function_arn,
            "RoleArn": os.environ["SCHEDULER_ROLE_ARN"],
            "Input": json.dumps({"action": "fix", "incident_id": incident_id}),
        },
    )


def _break(event: dict, context) -> dict:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    try:
        fault = json.loads(raw).get("fault")
    except (ValueError, AttributeError):
        fault = None
    if fault not in demo_faults.FAULTS:
        return _response(400, {"error": f"fault debe ser uno de {list(demo_faults.FAULTS)}"})

    incident_id = uuid.uuid4().hex
    if not demo_limits.acquire_lock(incident_id):
        return _response(409, {"incident_id": demo_limits.current_demo()})
    if not demo_limits.take_quota():
        demo_limits.release_lock(incident_id)
        return _response(429, {"error": "Cupo diario de demos agotado"})

    _table().put_item(
        Item={
            "pk": f"DEMO#{incident_id}",
            "fault": fault,
            "started_at": _now_iso(),
            "expires_at": int(time.time()) + DEMO_TTL_SECONDS,
        }
    )
    # Primero el arreglo programado: si algo falla después, la demo se cura igual
    _schedule_fix(incident_id, context.invoked_function_arn)
    demo_faults.inject(fault)
    # El tráfico dura ~1 min: se lanza en segundo plano para responder ya
    _client("lambda").invoke(
        FunctionName=context.function_name,
        InvocationType="Event",
        Payload=json.dumps({"action": "traffic", "incident_id": incident_id}),
    )
    logger.info(json.dumps({"evento": "demo_iniciada", "incident_id": incident_id, "fault": fault}))
    return _response(202, {"incident_id": incident_id})


# ---------- GET /demo/status/{id} ----------


def _alarm_since(started_at: str) -> datetime | None:
    """Cuándo saltó una alarma de la demo-app después del inicio de esta demo."""
    alarms = _client("cloudwatch").describe_alarms(
        AlarmNamePrefix=f"{os.environ['DEMO_APP_FUNCTION']}-", StateValue="ALARM"
    )["MetricAlarms"]
    start = datetime.fromisoformat(started_at)
    times = [a["StateUpdatedTimestamp"] for a in alarms if a["StateUpdatedTimestamp"] >= start]
    return min(times) if times else None


def _find_diagnosis(started_at: str) -> dict | None:
    """El diagnóstico que guardó el diagnosticador para una alarma posterior al inicio."""
    prefix = f"DIAG#{os.environ['DEMO_APP_FUNCTION']}#"
    items = _table().scan(
        FilterExpression=Attr("pk").begins_with(prefix) & Attr("pk").gt(prefix + started_at)
    )["Items"]
    return min(items, key=lambda i: i["pk"]) if items else None


def _status(incident_id: str) -> dict:
    if not ID_PATTERN.fullmatch(incident_id or ""):
        return _response(404, {"error": "Demo no encontrada"})
    demo = _table().get_item(Key={"pk": f"DEMO#{incident_id}"}).get("Item")
    if not demo:
        return _response(404, {"error": "Demo no encontrada"})

    body = {"fault": demo["fault"], "started_at": demo["started_at"], "phase": "injected"}
    item = _find_diagnosis(demo["started_at"])
    if item:
        body["phase"] = "done"
        # hora de la alarma + lo que tardó el agente = cuándo estuvo listo el diagnóstico
        alarm_at = datetime.fromisoformat(item["pk"].rsplit("#", 1)[1])
        done_at = alarm_at + timedelta(milliseconds=float(item.get("latencia_ms") or 0))
        body["diagnosed_at"] = done_at.isoformat(timespec="seconds")
        body["diagnosis"] = {
            **item["diagnostico"],
            "latencia_ms": item.get("latencia_ms"),
            "coste_usd": item.get("coste_usd"),
            "herramientas": item.get("herramientas", []),
        }
    elif demo.get("fixed_at"):
        body["phase"] = "fixed"
    else:
        alarm_at = _alarm_since(demo["started_at"])
        if alarm_at:
            body["alarm_at"] = alarm_at.isoformat(timespec="seconds")
            waited = (datetime.now(UTC) - alarm_at).total_seconds()
            body["phase"] = "alarm" if waited < ALARM_SHOWN_SECONDS else "diagnosing"
    return _response(200, body)


# ---------- acciones internas (invocación asíncrona y Scheduler) ----------


def _traffic(incident_id: str) -> dict:
    codes = demo_faults.send_traffic()
    logger.info(json.dumps({"evento": "trafico", "incident_id": incident_id, "codigos": codes}))
    return {"status": "traffic_sent", "codes": codes}


def _fix(incident_id: str) -> dict:
    demo_faults.fix()
    _table().update_item(
        Key={"pk": f"DEMO#{incident_id}"},
        UpdateExpression="SET fixed_at = :t",
        ExpressionAttributeValues={":t": _now_iso()},
    )
    # El candado NO se suelta: la alarma tiene que volver a OK antes de la siguiente demo
    logger.info(json.dumps({"evento": "demo_arreglada", "incident_id": incident_id}))
    return {"status": "fixed"}


def lambda_handler(event: dict, context) -> dict:
    route = event.get("routeKey")
    if route == "POST /demo/break":
        return _break(event, context)
    if route == "GET /demo/status/{id}":
        return _status((event.get("pathParameters") or {}).get("id", ""))
    if event.get("action") == "traffic":
        return _traffic(event["incident_id"])
    if event.get("action") == "fix":
        return _fix(event["incident_id"])
    logger.warning("Evento desconocido: %s", json.dumps(event)[:500])
    return _response(404, {"error": "Ruta no encontrada"})
