"""Demo app: GET/POST /items con un interruptor de fallos en SSM."""

import json
import os
import time
import uuid

import boto3

TABLE_NAME = os.environ["TABLE_NAME"]
FAULT_PARAM = os.environ["FAULT_PARAM"]
CACHE_SECONDS = 5
SLOW_DEPENDENCY_SECONDS = 5  # mayor que el timeout de la Lambda (3 s)

# Fuera del handler: se crean una vez por entorno y se reutilizan entre invocaciones
table = boto3.resource("dynamodb").Table(TABLE_NAME)
ssm = boto3.client("ssm")

_fault_cache = {"value": "none", "expires": 0.0}


def log(level, message, request_id, **fields):
    """Una línea JSON por evento, fácil de filtrar en CloudWatch."""
    print(
        json.dumps(
            {"level": level, "message": message, "request_id": request_id, **fields}, default=str
        )
    )


def get_fault_mode(request_id):
    now = time.monotonic()
    if now < _fault_cache["expires"]:
        return _fault_cache["value"]
    try:
        value = ssm.get_parameter(Name=FAULT_PARAM)["Parameter"]["Value"]
    except Exception as exc:  # si SSM falla, la app sigue funcionando
        log("WARNING", "fault_mode_read_failed", request_id, error=str(exc))
        value = "none"
    _fault_cache.update(value=value, expires=now + CACHE_SECONDS)
    return value


def response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, default=str),
    }


def list_items():
    items = table.scan(Limit=50).get("Items", [])
    return response(200, {"items": items})


def create_item(event):
    try:
        data = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return response(400, {"error": "body must be JSON"})
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        return response(400, {"error": "field 'name' is required"})
    item = {"id": str(uuid.uuid4()), "name": name.strip(), "created_at": int(time.time())}
    table.put_item(Item=item)
    return response(201, item)


def record_audit(request_id):
    """Función nueva de auditoría: en el despliegue se olvidó su permiso IAM (modo iam)."""
    log("INFO", "recording_audit", request_id)
    table.update_item(
        Key={"id": "_audit"},
        UpdateExpression="ADD hits :one",
        ExpressionAttributeValues={":one": 1},
    )


def handler(event, context):
    request_id = context.aws_request_id
    route = event.get("routeKey", "")
    fault_mode = get_fault_mode(request_id)
    log("INFO", "request_received", request_id, route=route, fault_mode=fault_mode)

    if fault_mode == "timeout":
        log("INFO", "calling_slow_dependency", request_id)
        time.sleep(SLOW_DEPENDENCY_SECONDS)
    elif fault_mode == "iam":
        record_audit(request_id)
    elif fault_mode != "none":
        log("WARNING", "unknown_fault_mode", request_id, fault_mode=fault_mode)

    if route == "GET /items":
        result = list_items()
    elif route == "POST /items":
        result = create_item(event)
    else:
        result = response(404, {"error": "not found"})

    log("INFO", "request_completed", request_id, status=result["statusCode"])
    return result
