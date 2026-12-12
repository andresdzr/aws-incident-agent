"""Envía el diagnóstico a Telegram. El token y el chat_id se leen de SSM Parameter Store."""

import functools
import html
import json
import urllib.request

import boto3

from alarm import Alarm

SSM_PREFIX = "/incident-agent/telegram"
MAX_EVIDENCE_CHARS = 300


@functools.cache
def _credentials() -> tuple[str, str]:
    response = boto3.client("ssm").get_parameters(
        Names=[f"{SSM_PREFIX}/token", f"{SSM_PREFIX}/chat_id"],
        WithDecryption=True,
    )
    values = {p["Name"].rsplit("/", 1)[-1]: p["Value"] for p in response["Parameters"]}
    return values["token"], values["chat_id"]


def format_message(alarm: Alarm, result: dict) -> str:
    d = result["diagnostico"]
    evidences = "\n".join(
        f"• <code>{html.escape(line[:MAX_EVIDENCE_CHARS])}</code>" for line in d["evidencias"]
    )
    tools_used = (
        f" · {len(result['herramientas'])} herramientas" if "herramientas" in result else ""
    )
    runbook = d.get("runbook")
    runbook_line = f"Runbook: <code>{html.escape(runbook)}</code>\n\n" if runbook else ""
    return (
        f"<b>Incidencia en {html.escape(alarm.function_name)}</b>\n"
        f"Alarma: {html.escape(alarm.name)} · {alarm.timestamp:%Y-%m-%d %H:%M} UTC\n"
        f"Categoría: <b>{d['categoria']}</b> (confianza {d['confianza']})\n\n"
        f"<b>Causa probable</b>\n{html.escape(d['causa_probable'])}\n\n"
        f"<b>Evidencias</b>\n{evidences}\n\n"
        f"<b>Solución propuesta</b>\n{html.escape(d['solucion_propuesta'])}\n\n"
        f"{runbook_line}"
        f"<i>{result['modelo']} · {result['latencia_ms'] / 1000:.1f} s · "
        f"{result['tokens_entrada']}+{result['tokens_salida']} tokens · "
        f"{result['coste_usd']:.4f} $"
        f"{tools_used}</i>"
    )


def send(text: str) -> None:
    token, chat_id = _credentials()
    body = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
    ).encode()
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        result = json.load(response)
    if not result.get("ok"):
        raise RuntimeError(f"Telegram rechazó el mensaje: {result.get('description')}")
