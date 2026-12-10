import importlib.util
import json
from pathlib import Path

HANDLER_PATH = Path(__file__).resolve().parents[1] / "app" / "diagnoser" / "handler.py"
_spec = importlib.util.spec_from_file_location("diagnoser_handler", HANDLER_PATH)
diagnoser = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(diagnoser)

EVENT = {
    "source": "aws.cloudwatch",
    "detail-type": "CloudWatch Alarm State Change",
    "time": "2026-12-10T15:31:00Z",
    "detail": {
        "alarmName": "incident-agent-demo-app-errors",
        "state": {"value": "ALARM", "reason": "Threshold Crossed"},
        "previousState": {"value": "OK"},
        "configuration": {
            "metrics": [
                {
                    "id": "m1",
                    "metricStat": {
                        "metric": {
                            "namespace": "AWS/Lambda",
                            "name": "Errors",
                            "dimensions": {"FunctionName": "incident-agent-demo-app"},
                        }
                    },
                }
            ]
        },
    },
}


def test_summary_extracts_alarm_and_function(capsys):
    result = diagnoser.handler(EVENT, None)

    assert result["alarm_name"] == "incident-agent-demo-app-errors"
    assert result["state"] == "ALARM"
    assert result["previous_state"] == "OK"
    assert result["function_name"] == "incident-agent-demo-app"
    assert '"alarm_received"' in capsys.readouterr().out


def test_summary_tolerates_missing_fields():
    result = diagnoser.summarize({})

    assert result["alarm_name"] is None
    assert result["function_name"] is None


FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "alarm_event.json"


def test_real_alarm_event_fixture():
    event = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    result = diagnoser.summarize(event)

    assert event["detail-type"] == "CloudWatch Alarm State Change"
    assert result["state"] == "ALARM"
    assert result["alarm_name"].startswith("incident-agent-")
    assert result["function_name"] == "incident-agent-demo-app"
