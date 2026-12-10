import json


def summarize(event: dict) -> dict:
    """Extrae de un evento 'CloudWatch Alarm State Change' lo que le importa al agente."""
    detail = event.get("detail", {})
    state = detail.get("state", {})

    dimensions = {}
    for metric in detail.get("configuration", {}).get("metrics", []):
        dimensions.update(metric.get("metricStat", {}).get("metric", {}).get("dimensions", {}))

    return {
        "alarm_name": detail.get("alarmName"),
        "state": state.get("value"),
        "previous_state": detail.get("previousState", {}).get("value"),
        "reason": state.get("reason"),
        "function_name": dimensions.get("FunctionName"),
        "event_time": event.get("time"),
    }


def handler(event, context):
    summary = summarize(event)
    print(json.dumps({"level": "INFO", "message": "alarm_received", **summary}))
    print(json.dumps({"level": "INFO", "message": "raw_event", "event": event}))
    return summary
