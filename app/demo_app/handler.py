"""Demo app: GET/POST /items con un interruptor de fallos en SSM.

Valor del parámetro: un modo base y, opcionalmente, banderas separadas por "+".
Por ejemplo "timeout", "iam_delete+noise" o "iam+misleading" (fase 8: evaluación).
"""

import json
import os
import random
import time
import uuid

import boto3

TABLE_NAME = os.environ["TABLE_NAME"]
FAULT_PARAM = os.environ["FAULT_PARAM"]
CACHE_SECONDS = 5
SLOW_DEPENDENCY_SECONDS = 5  # mayor que el timeout de la Lambda (3 s)
FAULT_MODES = {
    "none",
    "timeout",  # dependencia lenta en todas las peticiones
    "timeout_partial",  # dependencia lenta en ~la mitad de las peticiones
    "iam",  # auditoría con UpdateItem, permiso olvidado
    "iam_delete",  # limpieza de auditoría con DeleteItem, permiso olvidado
    "code_error",  # despliegue con bug: KeyError
    "code_error_type",  # despliegue con bug: TypeError
    "timeout_iam",  # dos fallos a la vez: unas peticiones lentas, otras denegadas
}
FAULT_FLAGS = {
    "noise",  # avisos sin relación con el fallo, para despistar
    "misleading",  # un aviso que habla de "timeout" aunque el fallo sea otro
}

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


def parse_fault(value):
    """'iam+noise' -> ('iam', {'noise'}). Lo desconocido se ignora con un aviso."""
    base, *flags = value.split("+")
    return base, set(flags)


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


def cleanup_old_audit(request_id):
    """Limpieza nueva de auditoría: también le falta su permiso IAM (modo iam_delete)."""
    log("INFO", "cleaning_old_audit", request_id)
    table.delete_item(Key={"id": "_audit_old"})


def call_slow_dependency(request_id):
    log("INFO", "calling_slow_dependency", request_id)
    time.sleep(SLOW_DEPENDENCY_SECONDS)


def apply_vat(items):
    """Bug del modo code_error: asume que todos los items tienen precio."""
    return [{**item, "price_with_vat": item["price"] * 1.21} for item in items]


def format_summary(items):
    """Bug del modo code_error_type: concatena texto con un entero."""
    return "Total items: " + len(items)


def log_noise(request_id):
    log("WARNING", "cache_hit_ratio_low", request_id, ratio=0.42)
    log("WARNING", "deprecated_setting_used", request_id, setting="LEGACY_PAGINATION")
    log("INFO", "cold_start_extensions_loaded", request_id, count=3)


def inject_fault(base, request_id):
    if base == "timeout":
        call_slow_dependency(request_id)
    elif base == "timeout_partial":
        if random.random() < 0.5:
            call_slow_dependency(request_id)
    elif base == "timeout_iam":
        if random.random() < 0.5:
            call_slow_dependency(request_id)
        else:
            record_audit(request_id)
    elif base == "iam":
        record_audit(request_id)
    elif base == "iam_delete":
        cleanup_old_audit(request_id)
    elif base == "code_error":
        log("INFO", "applying_vat", request_id)
        apply_vat([{"id": "1", "name": "sample"}])
    elif base == "code_error_type":
        log("INFO", "building_summary", request_id)
        format_summary([])


def handler(event, context):
    request_id = context.aws_request_id
    route = event.get("routeKey", "")
    fault_mode = get_fault_mode(request_id)
    log("INFO", "request_received", request_id, route=route, fault_mode=fault_mode)

    base, flags = parse_fault(fault_mode)
    if base not in FAULT_MODES or not flags <= FAULT_FLAGS:
        log("WARNING", "unknown_fault_mode", request_id, fault_mode=fault_mode)
    else:
        if "noise" in flags:
            log_noise(request_id)
        if "misleading" in flags:
            log("WARNING", "upstream_timeout_retrying", request_id, upstream="pricing-cache")
        inject_fault(base, request_id)

    if route == "GET /items":
        result = list_items()
    elif route == "POST /items":
        result = create_item(event)
    else:
        result = response(404, {"error": "not found"})

    log("INFO", "request_completed", request_id, status=result["statusCode"])
    return result
