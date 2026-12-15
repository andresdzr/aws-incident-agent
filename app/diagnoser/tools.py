"""Herramientas que el modelo puede pedir durante el diagnóstico (API Converse, toolConfig)."""

import functools
import json
import os
from datetime import datetime, timedelta

import boto3

import evidence

PROJECT_PREFIX = "incident-agent-"
# Más atrás aparecen incidencias anteriores ya resueltas y confunden al agente
MAX_MINUTES = 10
METRIC_NAMES = ["Invocations", "Errors", "Throttles", "Duration", "ConcurrentExecutions"]
STATS = ["Sum", "Maximum", "Average"]
RUNBOOKS_BUCKET = os.environ.get("RUNBOOKS_BUCKET", "incident-agent-runbooks")
RUNBOOKS_INDEX = os.environ.get("RUNBOOKS_INDEX", "runbooks")
EMBED_MODEL_ID = "amazon.titan-embed-text-v2:0"
MAX_RUNBOOKS = 3


def _schema(properties: dict, required: list[str]) -> dict:
    return {"json": {"type": "object", "properties": properties, "required": required}}


FUNCTION = {"type": "string", "description": "Lambda function name (incident-agent-*)"}
ROLE = {"type": "string", "description": "IAM role name (incident-agent-*)"}
MINUTES = {
    "type": "integer",
    "description": f"Minutes back from now, at most {MAX_MINUTES}",
}

TOOL_CONFIG = {
    "tools": [
        {
            "toolSpec": {
                "name": "get_logs",
                "description": (
                    "Grouped log lines of the function (repeated lines show as [xN]). "
                    "Without pattern it looks for errors, exceptions, AccessDenied, throttling "
                    "and REPORT lines."
                ),
                "inputSchema": _schema(
                    {
                        "function": FUNCTION,
                        "pattern": {
                            "type": "string",
                            "description": "CloudWatch Logs filter pattern (optional)",
                        },
                        "minutes": MINUTES,
                    },
                    ["function"],
                ),
            }
        },
        {
            "toolSpec": {
                "name": "get_metrics",
                "description": "One AWS/Lambda metric of the function, one point per minute (UTC).",
                "inputSchema": _schema(
                    {
                        "function": FUNCTION,
                        "metric": {"type": "string", "enum": METRIC_NAMES},
                        "stat": {"type": "string", "enum": STATS},
                        "minutes": MINUTES,
                    },
                    ["function", "metric", "stat"],
                ),
            }
        },
        {
            "toolSpec": {
                "name": "get_function_config",
                "description": (
                    "Function configuration: runtime, timeout, memory, role, "
                    "reserved concurrency and environment variable names."
                ),
                "inputSchema": _schema({"function": FUNCTION}, ["function"]),
            }
        },
        {
            "toolSpec": {
                "name": "get_iam_policy_summary",
                "description": (
                    "Permissions of a function's role: actions and resources of its policies. "
                    "With action and resource, simulates whether the role can do that action."
                ),
                "inputSchema": _schema(
                    {
                        "role": ROLE,
                        "action": {"type": "string", "description": "E.g. dynamodb:UpdateItem"},
                        "resource": {"type": "string", "description": "Resource ARN"},
                    },
                    ["role"],
                ),
            }
        },
        {
            "toolSpec": {
                "name": "check_resource",
                "description": (
                    "Checks whether a DynamoDB table exists (name or ARN, incident-agent-*). "
                    "If it does not exist, also lists the project's tables that do exist. "
                    "Use it before blaming a missing permission on a table: IAM is checked "
                    "before existence, so a wrong table name also shows as AccessDenied."
                ),
                "inputSchema": _schema(
                    {"table": {"type": "string", "description": "Table name or ARN"}},
                    ["table"],
                ),
            }
        },
        {
            "toolSpec": {
                "name": "search_runbooks",
                "description": (
                    "Searches the team's runbooks (symptoms, how to confirm, causes, fix). "
                    "Describe the symptoms with the exact log and metric texts. Returns the "
                    "closest runbooks with their sections."
                ),
                "inputSchema": _schema(
                    {
                        "query": {"type": "string", "description": "Symptoms to search for"},
                        "k": {
                            "type": "integer",
                            "description": f"Runbooks to return, at most {MAX_RUNBOOKS}",
                        },
                    },
                    ["query"],
                ),
            }
        },
    ]
}


class ToolInputError(ValueError):
    """El modelo pidió algo que no está permitido o no tiene sentido."""


@functools.cache
def _iam():
    return boto3.client("iam")


@functools.cache
def _dynamodb():
    return boto3.client("dynamodb")


@functools.cache
def _bedrock():
    return boto3.client("bedrock-runtime")


@functools.cache
def _s3vectors():
    return boto3.client("s3vectors")


def _project_name(value) -> str:
    if not isinstance(value, str) or not value.startswith(PROJECT_PREFIX):
        raise ToolInputError(f"Only resources starting with {PROJECT_PREFIX} are allowed")
    return value


def _since(args: dict, until: datetime) -> datetime:
    minutes = int(args.get("minutes", MAX_MINUTES))
    return until - timedelta(minutes=max(1, min(minutes, MAX_MINUTES)))


def get_logs(args: dict, until: datetime):
    function = _project_name(args.get("function"))
    pattern = args.get("pattern") or evidence.LOG_PATTERN
    return evidence.get_logs(function, _since(args, until), until, pattern)


def get_metrics(args: dict, until: datetime):
    function = _project_name(args.get("function"))
    metric, stat = args.get("metric"), args.get("stat")
    if metric not in METRIC_NAMES or stat not in STATS:
        raise ToolInputError(f"metric must be one of {METRIC_NAMES} and stat one of {STATS}")
    return evidence.get_metrics(function, _since(args, until), until, [(metric, stat)])


def get_function_config(args: dict, until: datetime):
    return evidence.get_config(_project_name(args.get("function")))


def get_iam_policy_summary(args: dict, until: datetime):
    role = _project_name(args.get("role"))
    iam = _iam()
    statements = []
    for name in iam.list_role_policies(RoleName=role)["PolicyNames"]:
        document = iam.get_role_policy(RoleName=role, PolicyName=name)["PolicyDocument"]
        for st in document["Statement"]:
            statements.append(
                {"effect": st["Effect"], "actions": st["Action"], "resources": st.get("Resource")}
            )
    attached = iam.list_attached_role_policies(RoleName=role)["AttachedPolicies"]
    summary = {
        "inline_statements": statements,
        "managed_policies": [p["PolicyName"] for p in attached],
    }

    action, resource = args.get("action"), args.get("resource")
    if action:
        arn = iam.get_role(RoleName=role)["Role"]["Arn"]
        result = iam.simulate_principal_policy(
            PolicySourceArn=arn, ActionNames=[action], ResourceArns=[resource or "*"]
        )["EvaluationResults"][0]
        summary["simulation"] = {
            "action": action,
            "resource": resource or "*",
            "decision": result["EvalDecision"],  # allowed | implicitDeny | explicitDeny
        }
    return summary


def check_resource(args: dict, until: datetime):
    value = args.get("table")
    if isinstance(value, str) and ":table/" in value:
        value = value.split(":table/", 1)[1].split("/", 1)[0]  # ARN -> nombre
    table = _project_name(value)
    dynamodb = _dynamodb()
    try:
        status = dynamodb.describe_table(TableName=table)["Table"]["TableStatus"]
        return {"table": table, "exists": True, "status": status}
    except dynamodb.exceptions.ResourceNotFoundException:
        names = dynamodb.list_tables(Limit=100)["TableNames"]
        return {
            "table": table,
            "exists": False,
            "project_tables": [n for n in names if n.startswith(PROJECT_PREFIX)],
        }


def _embed(text: str) -> list[float]:
    response = _bedrock().invoke_model(
        modelId=EMBED_MODEL_ID,
        body=json.dumps({"inputText": text, "dimensions": 1024, "normalize": True}),
    )
    return json.loads(response["body"].read())["embedding"]


def group_by_runbook(hits: list[dict], k: int) -> list[dict]:
    """Agrupa los trozos por runbook, del más cercano al más lejano, y se queda con k."""
    groups: dict[str, dict] = {}
    for hit in sorted(hits, key=lambda h: h["distance"]):
        meta = hit["metadata"]
        group = groups.get(meta["runbook"])
        if group is None:
            if len(groups) == k:
                continue
            group = groups[meta["runbook"]] = {
                "runbook": meta["runbook"],
                "distancia": round(hit["distance"], 3),
                "secciones": [],
            }
        group["secciones"].append(meta["texto"])
    return list(groups.values())


def search_runbooks(args: dict, until: datetime):
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ToolInputError("query must be a text with the symptoms")
    k = max(1, min(int(args.get("k", MAX_RUNBOOKS)), MAX_RUNBOOKS))
    response = _s3vectors().query_vectors(
        vectorBucketName=RUNBOOKS_BUCKET,
        indexName=RUNBOOKS_INDEX,
        queryVector={"float32": _embed(query[:2000])},
        topK=8,
        returnDistance=True,
        returnMetadata=True,
    )
    return group_by_runbook(response["vectors"], k)


HANDLERS = {
    "get_logs": get_logs,
    "get_metrics": get_metrics,
    "get_function_config": get_function_config,
    "get_iam_policy_summary": get_iam_policy_summary,
    "check_resource": check_resource,
    "search_runbooks": search_runbooks,
}


def run(name: str, args: dict, until: datetime) -> tuple[dict, str]:
    """Ejecuta una herramienta. Devuelve (contenido para el modelo, "success" o "error")."""
    handler = HANDLERS.get(name)
    if handler is None:
        return {"error": f"Unknown tool: {name}"}, "error"
    try:
        return {"result": handler(args, until)}, "success"
    except Exception as err:  # el modelo ve el error y puede corregir la petición
        return {"error": f"{type(err).__name__}: {err}"}, "error"
