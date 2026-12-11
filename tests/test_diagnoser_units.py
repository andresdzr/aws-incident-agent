"""Tests de las piezas sin AWS: alarma, logs, respuesta del modelo y mensaje."""

import copy
from datetime import UTC, datetime

import pytest

import llm
import notify
from alarm import Alarm, parse_alarm
from evidence import dedupe_lines

ALARM = Alarm(
    name="incident-agent-demo-errors",
    function_name="incident-agent-demo",
    metric_name="Errors",
    reason="Threshold Crossed",
    timestamp=datetime(2026, 12, 10, 17, 2, tzinfo=UTC),
)

GOOD_JSON = """{"categoria": "timeout", "causa_probable": "La función supera su timeout de 3 s.",
"evidencias": ["REPORT ... Status: timeout"], "solucion_propuesta": "Subir el timeout.",
"confianza": "alta"}"""


# --- alarm.py ---


def test_parse_alarm_real_event(alarm_event):
    alarm = parse_alarm(alarm_event)
    assert alarm.function_name.startswith("incident-agent-")
    assert alarm.timestamp.tzinfo is not None


def test_parse_alarm_ignores_ok_state(alarm_event):
    event = copy.deepcopy(alarm_event)
    event["detail"]["state"]["value"] = "OK"
    with pytest.raises(ValueError):
        parse_alarm(event)


def test_parse_alarm_without_function_dimension(alarm_event):
    event = copy.deepcopy(alarm_event)
    for metric in event["detail"]["configuration"]["metrics"]:
        if "metricStat" in metric:
            metric["metricStat"]["metric"]["dimensions"] = {}
    with pytest.raises(ValueError):
        parse_alarm(event)


# --- evidence.py ---


def test_dedupe_groups_lines_that_differ_only_in_ids_and_numbers():
    lines = [
        "REPORT RequestId: 11111111-2222-3333-4444-555555555555 Duration: 3000.00 ms",
        "REPORT RequestId: aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee Duration: 3000.01 ms",
        "[ERROR] ValueError: boom",
    ]
    result = dedupe_lines(lines)
    assert len(result) == 2
    assert result[0].startswith("[x2] REPORT RequestId: 11111111")
    assert result[1] == "[x1] [ERROR] ValueError: boom"


# --- llm.py ---


def test_parse_diagnosis_accepts_json_inside_code_fence():
    data = llm.parse_diagnosis(f"Aquí tienes:\n```json\n{GOOD_JSON}\n```")
    assert data["categoria"] == "timeout"
    assert data["evidencias"] == ["REPORT ... Status: timeout"]


def test_parse_diagnosis_normalizes_unknown_values():
    text = GOOD_JSON.replace('"timeout"', '"misterio"').replace('"alta"', '"altísima"')
    data = llm.parse_diagnosis(text)
    assert data["categoria"] == "desconocido"
    assert data["confianza"] == "baja"


@pytest.mark.parametrize("text", ["sin json", "{roto", '{"categoria": "timeout"}'])
def test_parse_diagnosis_rejects_bad_answers(text):
    with pytest.raises(llm.DiagnosisError):
        llm.parse_diagnosis(text)


class FakeBedrock:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def bedrock_response(text=GOOD_JSON, stop_reason="end_turn"):
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
        "stopReason": stop_reason,
        "usage": {"inputTokens": 2000, "outputTokens": 300, "totalTokens": 2300},
    }


def test_diagnose_returns_metrics_and_cost(monkeypatch):
    fake = FakeBedrock(bedrock_response())
    monkeypatch.setattr(llm, "_client", lambda: fake)

    result = llm.diagnose(ALARM, {"logs": [], "metrics": [], "config": {}})

    assert result["diagnostico"]["categoria"] == "timeout"
    assert result["tokens_entrada"] == 2000
    assert result["coste_usd"] == pytest.approx(0.0014850)
    assert fake.calls[0]["inferenceConfig"]["temperature"] == 0
    assert "<evidencias>" in fake.calls[0]["messages"][0]["content"][0]["text"]


def test_diagnose_fails_when_answer_is_cut(monkeypatch):
    fake = FakeBedrock(bedrock_response(stop_reason="max_tokens"))
    monkeypatch.setattr(llm, "_client", lambda: fake)
    with pytest.raises(llm.DiagnosisError):
        llm.diagnose(ALARM, {})


# --- notify.py ---


def test_format_message_escapes_html():
    answer = GOOD_JSON.replace("Subir el timeout.", "Usar <b> & </b>")
    result = {
        "diagnostico": llm.parse_diagnosis(answer),
        "modelo": "nova",
        "latencia_ms": 1500,
        "tokens_entrada": 2000,
        "tokens_salida": 300,
        "coste_usd": 0.0015,
    }
    text = notify.format_message(ALARM, result)
    assert "Usar &lt;b&gt; &amp; &lt;/b&gt;" in text
    assert "incident-agent-demo" in text
