"""Tests de la evaluación (fase 8): escenarios y piezas puras de eval/run.py."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

import report
import run
import scenarios


def test_real_scenarios_load_and_are_balanced():
    loaded = scenarios.load()
    assert len(loaded) == 30
    single = [s.category[0] for s in loaded if len(s.category) == 1]
    for category in ("timeout", "permisos", "throttling", "error_codigo", "configuracion"):
        assert single.count(category) >= 4
    assert sum(s.is_control for s in loaded) == 2


def test_ssm_value_joins_flags_and_keeps_app_healthy_for_config_faults():
    by_id = {s.id: s for s in scenarios.load()}
    assert by_id["iam-06"].ssm_value == "iam+misleading"
    assert by_id["throttle-01"].ssm_value == "none"
    assert by_id["config-05"].ssm_value == "none+noise"


def make(**overrides):
    base = {
        "id": "x",
        "fault": "iam",
        "category": ("permisos",),
        "runbooks": (),
        "root_cause": "r",
        "requests": 20,
    }
    return scenarios.Scenario(**{**base, **overrides})


@pytest.mark.parametrize(
    "overrides",
    [
        {"fault": "boom"},
        {"flags": ("loud",)},
        {"category": ("misc",)},
        {"runbooks": ("does-not-exist",)},
        {"requests": 500},
        {"fault": "config_missing", "flags": ("noise",)},
    ],
)
def test_validate_rejects_bad_scenarios(overrides):
    with pytest.raises(ValueError):
        scenarios.validate([make(**overrides)])


def test_validate_rejects_duplicated_ids():
    with pytest.raises(ValueError, match="repetidos"):
        scenarios.validate([make(), make()])


def test_find_prod_diagnosis_ignores_older_and_other_items():
    since = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    items = [
        {"pk": "DIAG#incident-agent-demo-app#2026-12-15T09:59:00+00:00"},
        {"pk": "DIAG#incident-agent-demo-app#2026-12-15T10:03:00+00:00"},
        {"pk": "DIAG#incident-agent-demo-app#2026-12-15T10:02:00+00:00"},
        {"pk": "EVAL#r#s#v2#m"},
        {"pk": "LOCK#incident-agent-demo-app"},
    ]
    found = run.find_prod_diagnosis(items, since)
    assert found["pk"].endswith("10:02:00+00:00")
    assert run.find_prod_diagnosis(items[:1], since) is None


def test_summarize_converts_decimals_and_keeps_errors():
    out = run.summarize(
        {
            "diagnostico": {"categoria": "timeout", "confianza": "alta", "runbook": None},
            "coste_usd": Decimal("0.0036"),
            "latencia_ms": Decimal("4200"),
        }
    )
    assert out["coste_usd"] == 0.0036 and isinstance(out["latencia_ms"], int)
    assert run.summarize({"error": "JSON inválido"})["error"] == "JSON inválido"


def test_done_ids_allows_resuming(tmp_path):
    path = tmp_path / "r.jsonl"
    assert run.done_ids(path) == set()
    path.write_text('{"scenario": "code-01"}\n{"scenario": "iam-02"}\n')
    assert run.done_ids(path) == {"code-01", "iam-02"}


def test_dry_run_needs_no_aws(capsys):
    assert run.main(["--run-id", "test", "--dry-run", "--only", "code-01,config-01"]) == 0
    out = capsys.readouterr().out
    assert "code-01" in out and "config-01" in out


# --- eval/report.py ---


def test_variant_key_maps_versions_and_models():
    assert report.variant_key("v1", "eu.amazon.nova-2-lite-v1:0") == "v1-lite"
    assert report.variant_key("v2-sin-rag", "eu.amazon.nova-2-lite-v1:0") == "v2-sinrag-lite"
    assert report.variant_key("v2", "eu.amazon.nova-pro-v1:0") == "v2-pro"
    assert report.variant_key("v2", "eu.amazon.nova-2-lite-v1:0") == "v2-lite"


def test_every_stored_diagnosis_has_a_score():
    rows, scores = report.load("2026-12-15")
    keys = {(row["scenario"], key) for row, key, _ in report.diagnoses(rows)}
    assert len(keys) == 150
    assert keys == set(scores)
    assert all(s["causa"] in "012" and s["arreglo"] in "012" for s in scores.values())
