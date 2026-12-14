"""Alarma -> candado -> evidencias -> Bedrock -> Telegram -> DynamoDB.

Además, modo evaluación (fase 8): eval/run.py invoca la función directamente con
{"eval": {...}} para probar variantes y modelos sin candado ni Telegram."""

import json
import logging
import os
from datetime import UTC, datetime

import evidence
import llm
import notify
import store
from alarm import Alarm, parse_alarm

logger = logging.getLogger()
logger.setLevel(logging.INFO)


VARIANTS = ("v1", "v2", "v2-sin-rag")


def handler(event, context):
    if "eval" in event:
        return run_eval(event["eval"])

    try:
        alarm = parse_alarm(event)
    except (KeyError, ValueError) as err:
        logger.warning("Evento ignorado: %s", err)
        return {"status": "ignored"}

    if not store.acquire_lock(alarm.function_name):
        logger.info("Incidencia ya en curso para %s (alarma %s)", alarm.function_name, alarm.name)
        return {"status": "duplicate"}

    try:
        now = datetime.now(UTC)
        if os.environ.get("AGENT_VERSION", "v2") == "v1":
            evidences = evidence.collect(alarm.function_name, until=now)
            result = llm.diagnose(alarm, evidences)
        else:
            result = llm.diagnose_with_tools(alarm, until=now)
    except Exception:
        store.release_lock(alarm.function_name)
        raise

    result["alarma"] = alarm.name
    result["notificado"] = False
    try:
        notify.send(notify.format_message(alarm, result))
        result["notificado"] = True
    except Exception:
        logger.exception("Fallo al enviar a Telegram; el diagnóstico se guarda igualmente")

    # Hora a la que el aviso ya ha salido: la evaluación mide el tiempo total con ella
    result["guardado_en"] = datetime.now(UTC).isoformat(timespec="seconds")
    store.save_diagnosis(alarm.function_name, alarm.timestamp.isoformat(), result)
    logger.info(json.dumps({"funcion": alarm.function_name, **result}, ensure_ascii=False))
    return {"status": "diagnosed", "categoria": result["diagnostico"]["categoria"]}


def run_eval(request: dict) -> dict:
    """Un diagnóstico de evaluación: misma lógica que producción, otra variante o modelo.

    request = {"run_id", "scenario", "variant", "model_id", "alarm": {name, function_name,
    metric_name, reason, timestamp ISO}}. Un JSON inválido se guarda como fallo: también
    cuenta en la evaluación.
    """
    variant = request["variant"]
    if variant not in VARIANTS:
        raise ValueError(f"Variante desconocida: {variant}")
    model_id = request.get("model_id") or llm.MODEL_ID
    fields = request["alarm"]
    alarm = Alarm(**{**fields, "timestamp": datetime.fromisoformat(fields["timestamp"])})

    now = datetime.now(UTC)
    try:
        if variant == "v1":
            evidences = evidence.collect(alarm.function_name, until=now)
            result = llm.diagnose(alarm, evidences, model_id=model_id)
        else:
            result = llm.diagnose_with_tools(
                alarm, until=now, model_id=model_id, use_rag=variant == "v2"
            )
        status = "evaluated"
    except llm.DiagnosisError as err:
        result = {"error": str(err), "version": variant, "modelo": model_id}
        status = "error"

    result["alarma"] = alarm.name
    pk = store.save_eval(request["run_id"], request["scenario"], variant, model_id, result)
    logger.info(json.dumps({"eval": pk, "status": status}, ensure_ascii=False))
    return {"status": status, "pk": pk, "result": result}
