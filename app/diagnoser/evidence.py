"""Recoge evidencias de la función afectada: logs, métricas y configuración."""

import functools
import re
from datetime import datetime, timedelta

import boto3

WINDOW = timedelta(minutes=15)
MAX_LOG_LINES = 40
MAX_LINE_CHARS = 500
LOG_PATTERN = (
    '?ERROR ?Exception ?Traceback ?"Status: timeout" '
    "?AccessDenied ?Throttling ?ThrottlingException ?REPORT"
)
METRICS = [
    ("Invocations", "Sum"),
    ("Errors", "Sum"),
    ("Throttles", "Sum"),
    ("Duration", "Maximum"),
]

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_NUMBER = re.compile(r"\d+(\.\d+)?")


@functools.cache
def _client(name: str):
    return boto3.client(name)


def collect(function_name: str, until: datetime) -> dict:
    since = until - WINDOW
    return {
        "logs": get_logs(function_name, since, until),
        "metrics": get_metrics(function_name, since, until),
        "config": get_config(function_name),
    }


def get_logs(
    function_name: str, since: datetime, until: datetime, pattern: str = LOG_PATTERN
) -> list[str]:
    paginator = _client("logs").get_paginator("filter_log_events")
    pages = paginator.paginate(
        logGroupName=f"/aws/lambda/{function_name}",
        startTime=int(since.timestamp() * 1000),
        endTime=int(until.timestamp() * 1000),
        filterPattern=pattern,
        PaginationConfig={"MaxItems": 500},
    )
    messages = [event["message"].strip() for page in pages for event in page["events"]]
    return dedupe_lines(messages)


def dedupe_lines(messages: list[str]) -> list[str]:
    groups: dict[str, list] = {}
    for message in messages:
        key = _NUMBER.sub("N", _UUID.sub("<id>", message))
        if key in groups:
            groups[key][1] += 1
        else:
            groups[key] = [message[:MAX_LINE_CHARS], 1]
    lines = [f"[x{count}] {example}" for example, count in groups.values()]
    return lines[:MAX_LOG_LINES]


def get_metrics(
    function_name: str, since: datetime, until: datetime, metrics: list = METRICS
) -> list[str]:
    queries = [
        {
            "Id": name.lower(),
            "Label": f"{name} ({stat})",
            "MetricStat": {
                "Metric": {
                    "Namespace": "AWS/Lambda",
                    "MetricName": name,
                    "Dimensions": [{"Name": "FunctionName", "Value": function_name}],
                },
                "Period": 60,
                "Stat": stat,
            },
        }
        for name, stat in metrics
    ]
    response = _client("cloudwatch").get_metric_data(
        MetricDataQueries=queries,
        StartTime=since,
        EndTime=until,
        ScanBy="TimestampAscending",
    )
    lines = []
    for result in response["MetricDataResults"]:
        points = ", ".join(
            f"{ts:%H:%M}={value:g}"
            for ts, value in zip(result["Timestamps"], result["Values"], strict=True)
        )
        lines.append(f"{result['Label']} por minuto (UTC): {points or 'sin datos'}")
    return lines


def get_config(function_name: str) -> dict:
    lambda_client = _client("lambda")
    config = lambda_client.get_function_configuration(FunctionName=function_name)
    # Sin concurrencia reservada, la respuesta no trae la clave: usa el límite de la cuenta
    reserved = lambda_client.get_function_concurrency(FunctionName=function_name).get(
        "ReservedConcurrentExecutions"
    )
    return {
        "runtime": config.get("Runtime"),
        "timeout_s": config["Timeout"],
        "memory_mb": config["MemorySize"],
        "role": config["Role"].split("/")[-1],
        "last_modified": config["LastModified"],
        "env_var_names": sorted(config.get("Environment", {}).get("Variables", {})),
        "reserved_concurrency": "sin reservar" if reserved is None else reserved,
    }
