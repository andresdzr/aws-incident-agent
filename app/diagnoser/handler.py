"""Alarma -> candado -> evidencias -> Bedrock -> Telegram -> DynamoDB."""

import json
import logging
from datetime import UTC, datetime

import evidence
import llm
import notify
import store
from alarm import parse_alarm

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event, context):
    try:
        alarm = parse_alarm(event)
    except (KeyError, ValueError) as err:
        logger.warning("Evento ignorado: %s", err)
        return {"status": "ignored"}

    if not store.acquire_lock(alarm.function_name):
        logger.info("Incidencia ya en curso para %s (alarma %s)", alarm.function_name, alarm.name)
        return {"status": "duplicate"}

    try:
        evidences = evidence.collect(alarm.function_name, until=datetime.now(UTC))
        result = llm.diagnose(alarm, evidences)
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

    store.save_diagnosis(alarm.function_name, alarm.timestamp.isoformat(), result)
    logger.info(json.dumps({"funcion": alarm.function_name, **result}, ensure_ascii=False))
    return {"status": "diagnosed", "categoria": result["diagnostico"]["categoria"]}
