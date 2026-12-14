"""Tests del candado (DynamoDB simulado con moto) y del flujo completo del handler."""

import pytest

import store


def fake_result():
    return {
        "diagnostico": {
            "categoria": "timeout",
            "causa_probable": "Timeout de 3 s",
            "evidencias": ["REPORT ... Status: timeout"],
            "solucion_propuesta": "Subir el timeout",
            "confianza": "alta",
        },
        "modelo": "fake",
        "latencia_ms": 1200,
        "tokens_entrada": 2000,
        "tokens_salida": 300,
        "coste_usd": 0.0015,
    }


# --- store.py ---


def test_lock_blocks_second_alarm_for_five_minutes(table):
    assert store.acquire_lock("incident-agent-demo", now=1000) is True
    assert store.acquire_lock("incident-agent-demo", now=1033) is False
    assert store.acquire_lock("incident-agent-demo", now=1000 + 301) is True


def test_lock_is_per_function(table):
    assert store.acquire_lock("incident-agent-demo", now=1000) is True
    assert store.acquire_lock("incident-agent-other", now=1000) is True


def test_release_lock_allows_retry(table):
    assert store.acquire_lock("incident-agent-demo", now=1000) is True
    store.release_lock("incident-agent-demo")
    assert store.acquire_lock("incident-agent-demo", now=1001) is True


def test_save_diagnosis_converts_floats(table):
    store.save_diagnosis("incident-agent-demo", "2026-12-10T17:02:41+00:00", fake_result())
    item = table.get_item(Key={"pk": "DIAG#incident-agent-demo#2026-12-10T17:02:41+00:00"})["Item"]
    assert item["diagnostico"]["categoria"] == "timeout"
    assert float(item["coste_usd"]) == pytest.approx(0.0015)


# --- handler.py ---


@pytest.fixture
def wired(diagnoser_handler, monkeypatch):
    """Sustituye evidencias, Bedrock y Telegram por versiones falsas y apunta los envíos."""
    sent = []
    monkeypatch.setenv("AGENT_VERSION", "v1")
    monkeypatch.setattr(diagnoser_handler.evidence, "collect", lambda fn, until: {"logs": []})
    monkeypatch.setattr(diagnoser_handler.llm, "diagnose", lambda alarm, ev: fake_result())
    monkeypatch.setattr(diagnoser_handler.notify, "send", sent.append)
    return diagnoser_handler, sent


def test_two_alarms_same_function_give_one_message(table, wired, alarm_event):
    handler, sent = wired
    assert handler.handler(alarm_event, None)["status"] == "diagnosed"
    assert handler.handler(alarm_event, None)["status"] == "duplicate"
    assert len(sent) == 1


def test_telegram_failure_still_saves_diagnosis(table, wired, alarm_event, monkeypatch):
    handler, _ = wired

    def broken_send(text):
        raise RuntimeError("Telegram caído")

    monkeypatch.setattr(handler.notify, "send", broken_send)
    assert handler.handler(alarm_event, None)["status"] == "diagnosed"

    items = table.scan()["Items"]
    diagnoses = [i for i in items if i["pk"].startswith("DIAG#")]
    assert len(diagnoses) == 1
    assert diagnoses[0]["notificado"] is False


def test_bedrock_failure_releases_lock_and_raises(table, wired, alarm_event, monkeypatch):
    handler, _ = wired

    def broken_diagnose(alarm, ev):
        raise handler.llm.DiagnosisError("JSON inválido")

    monkeypatch.setattr(handler.llm, "diagnose", broken_diagnose)
    with pytest.raises(handler.llm.DiagnosisError):
        handler.handler(alarm_event, None)

    assert not [i for i in table.scan()["Items"] if i["pk"].startswith("LOCK#")]


def test_ok_event_is_ignored_without_error(table, wired, alarm_event):
    handler, sent = wired
    alarm_event["detail"]["state"]["value"] = "OK"
    assert handler.handler(alarm_event, None)["status"] == "ignored"
    assert sent == []


def test_v2_uses_agent_with_tools(table, wired, alarm_event, monkeypatch):
    handler, sent = wired
    monkeypatch.setenv("AGENT_VERSION", "v2")
    result = {**fake_result(), "herramientas": ["get_logs"]}
    monkeypatch.setattr(handler.llm, "diagnose_with_tools", lambda alarm, until: result)

    assert handler.handler(alarm_event, None)["status"] == "diagnosed"
    assert "1 tool calls" in sent[0]


# --- modo evaluación (fase 8) ---


def eval_request(variant="v2", model_id="eu.amazon.nova-pro-v1:0"):
    return {
        "eval": {
            "run_id": "r1",
            "scenario": "timeout-01",
            "variant": variant,
            "model_id": model_id,
            "alarm": {
                "name": "incident-agent-demo-errors",
                "function_name": "incident-agent-demo",
                "metric_name": "Errors",
                "reason": "Threshold Crossed",
                "timestamp": "2026-12-14T20:00:00+00:00",
            },
        }
    }


def test_eval_skips_lock_and_telegram_and_saves_variant(table, wired, monkeypatch):
    handler, sent = wired
    calls = []

    def fake_agent(alarm, until, model_id, use_rag):
        calls.append((model_id, use_rag))
        return fake_result()

    monkeypatch.setattr(handler.llm, "diagnose_with_tools", fake_agent)
    store.acquire_lock("incident-agent-demo")  # una incidencia real en curso no bloquea

    out = handler.handler(eval_request("v2-sin-rag"), None)

    assert out["status"] == "evaluated"
    assert calls == [("eu.amazon.nova-pro-v1:0", False)]
    assert sent == []
    pk = "EVAL#r1#timeout-01#v2-sin-rag#eu.amazon.nova-pro-v1:0"
    assert out["pk"] == pk
    assert table.get_item(Key={"pk": pk})["Item"]["diagnostico"]["categoria"] == "timeout"


def test_eval_v1_passes_model(table, wired, monkeypatch):
    handler, _ = wired
    models = []
    monkeypatch.setattr(
        handler.llm,
        "diagnose",
        lambda alarm, ev, model_id: models.append(model_id) or fake_result(),
    )
    assert handler.handler(eval_request("v1"), None)["status"] == "evaluated"
    assert models == ["eu.amazon.nova-pro-v1:0"]


def test_eval_saves_invalid_answer_as_error(table, wired, monkeypatch):
    handler, _ = wired

    def broken(alarm, until, model_id, use_rag):
        raise handler.llm.DiagnosisError("JSON inválido")

    monkeypatch.setattr(handler.llm, "diagnose_with_tools", broken)
    out = handler.handler(eval_request(), None)

    assert out["status"] == "error"
    item = table.get_item(Key={"pk": out["pk"]})["Item"]
    assert item["error"] == "JSON inválido"


def test_eval_rejects_unknown_variant(table, wired):
    handler, _ = wired
    with pytest.raises(ValueError):
        handler.handler(eval_request("v3"), None)
