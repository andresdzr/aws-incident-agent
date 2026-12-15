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
    assert result["coste_usd"] == pytest.approx(0.001695)  # 2000 x 0.374 + 300 x 3.157, redondeado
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


# --- llm.py v2: agente con herramientas ---


class ScriptedBedrock:
    """Devuelve una respuesta preparada por cada llamada a converse."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def tool_use_response(*names):
    content = [
        {"toolUse": {"toolUseId": f"t{i}", "name": name, "input": {"function": "incident-agent-x"}}}
        for i, name in enumerate(names)
    ]
    return {
        "stopReason": "tool_use",
        "output": {"message": {"role": "assistant", "content": content}},
        "usage": {"inputTokens": 100, "outputTokens": 10},
    }


FINAL = {
    "stopReason": "end_turn",
    "output": {"message": {"role": "assistant", "content": [{"text": GOOD_JSON}]}},
    "usage": {"inputTokens": 300, "outputTokens": 50},
}


def test_agent_runs_tools_and_returns_diagnosis(monkeypatch):
    fake = ScriptedBedrock([tool_use_response("get_logs"), FINAL])
    monkeypatch.setattr(llm, "_client", lambda: fake)
    monkeypatch.setattr(llm.tools, "run", lambda name, args, until: ({"result": ["x"]}, "success"))

    result = llm.diagnose_with_tools(ALARM, until=ALARM.timestamp)

    assert result["diagnostico"]["categoria"] == "timeout"
    assert result["herramientas"] == ["get_logs"]
    assert result["version"] == "v2"
    assert result["tokens_entrada"] == 400
    tool_result = fake.calls[1]["messages"][2]["content"][0]["toolResult"]
    assert tool_result == {
        "toolUseId": "t0",
        "content": [{"json": {"result": ["x"]}}],
        "status": "success",
    }


def test_agent_stops_running_tools_after_limit(monkeypatch):
    many = tool_use_response(*["get_logs"] * (llm.MAX_TOOL_CALLS + 2))
    fake = ScriptedBedrock([many, FINAL])
    monkeypatch.setattr(llm, "_client", lambda: fake)
    monkeypatch.setattr(llm.tools, "run", lambda name, args, until: ({"result": []}, "success"))

    result = llm.diagnose_with_tools(ALARM, until=ALARM.timestamp)

    assert len(result["herramientas"]) == llm.MAX_TOOL_CALLS
    statuses = [b["toolResult"]["status"] for b in fake.calls[1]["messages"][2]["content"]]
    assert statuses.count("error") == 2


def test_agent_gives_low_confidence_when_it_never_answers(monkeypatch):
    fake = ScriptedBedrock([tool_use_response("get_logs")] * llm.MAX_TURNS)
    monkeypatch.setattr(llm, "_client", lambda: fake)
    monkeypatch.setattr(llm.tools, "run", lambda name, args, until: ({"result": []}, "success"))

    result = llm.diagnose_with_tools(ALARM, until=ALARM.timestamp)

    assert result["diagnostico"]["categoria"] == "desconocido"
    assert result["diagnostico"]["confianza"] == "baja"
    assert len(fake.calls) == llm.MAX_TURNS


def test_runbook_must_come_from_search():
    assert llm.validate_runbook({"runbook": "inventado"}, {"real"})["runbook"] is None
    assert llm.validate_runbook({"runbook": "real"}, {"real"})["runbook"] == "real"
    assert llm.validate_runbook({}, set())["runbook"] is None


# --- varios modelos y variante sin RAG (fase 8) ---


def test_each_model_uses_its_own_price(monkeypatch):
    fake = FakeBedrock(bedrock_response())
    monkeypatch.setattr(llm, "_client", lambda: fake)

    result = llm.diagnose(ALARM, {}, model_id="eu.amazon.nova-micro-v1:0")

    assert fake.calls[0]["modelId"] == "eu.amazon.nova-micro-v1:0"
    assert result["modelo"] == "eu.amazon.nova-micro-v1:0"
    assert result["coste_usd"] == pytest.approx(0.000128)  # 2000 x 0.04 + 300 x 0.16


def test_model_without_price_is_rejected_before_calling_bedrock(monkeypatch):
    fake = FakeBedrock(bedrock_response())
    monkeypatch.setattr(llm, "_client", lambda: fake)
    with pytest.raises(ValueError):
        llm.diagnose(ALARM, {}, model_id="eu.amazon.nova-lite-v1:0")
    assert fake.calls == []


def test_without_rag_the_agent_never_sees_runbooks(monkeypatch):
    fake = ScriptedBedrock([FINAL])
    monkeypatch.setattr(llm, "_client", lambda: fake)

    result = llm.diagnose_with_tools(ALARM, until=ALARM.timestamp, use_rag=False)

    names = [t["toolSpec"]["name"] for t in fake.calls[0]["toolConfig"]["tools"]]
    assert "search_runbooks" not in names
    assert "runbook" not in fake.calls[0]["system"][0]["text"]
    assert result["version"] == "v2-sin-rag"


def test_with_rag_the_prompt_keeps_runbook_steps():
    assert "search_runbooks" in llm.tools_prompt(use_rag=True)
    names = [t["toolSpec"]["name"] for t in llm.tool_config(use_rag=True)["tools"]]
    assert "search_runbooks" in names


def test_prompt_separates_code_errors_from_configuration():
    for use_rag in (True, False):
        prompt = llm.tools_prompt(use_rag)
        assert "os.environ" in prompt and "error_codigo" in prompt
    assert "not from the title of a runbook" in llm.tools_prompt(use_rag=True)


def test_prompt_requires_a_real_failure_and_reports_every_fault():
    for use_rag in (True, False):
        prompt = llm.tools_prompt(use_rag)
        assert "make sure there is a real failure" in prompt
        assert "report both" in prompt
    assert "only after you found a real failure" in llm.tools_prompt(use_rag=True)
