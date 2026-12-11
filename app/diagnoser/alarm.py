"""Extrae de un evento de EventBridge los datos de la alarma que necesita el agente."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Alarm:
    name: str
    function_name: str
    metric_name: str
    reason: str
    timestamp: datetime


def parse_alarm(event: dict) -> Alarm:
    detail = event["detail"]
    state = detail["state"]
    if state["value"] != "ALARM":
        raise ValueError(f"Estado ignorado: {state['value']}")

    for metric in detail["configuration"]["metrics"]:
        stat = metric.get("metricStat")
        if not stat:
            continue
        dimensions = stat["metric"].get("dimensions", {})
        if "FunctionName" in dimensions:
            return Alarm(
                name=detail["alarmName"],
                function_name=dimensions["FunctionName"],
                metric_name=stat["metric"]["name"],
                reason=state.get("reason", ""),
                # CloudWatch manda "2026-12-10T17:02:41.123+0000"; %z acepta "+0000"
                timestamp=datetime.strptime(state["timestamp"], "%Y-%m-%dT%H:%M:%S.%f%z"),
            )
    raise ValueError("La alarma no tiene la dimensión FunctionName")
