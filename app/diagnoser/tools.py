"""Herramientas que el modelo puede pedir durante el diagnóstico (API Converse, toolConfig)."""

import functools
import json
import os
from datetime import datetime, timedelta

import boto3

import evidence

PROJECT_PREFIX = "incident-agent-"
MAX_MINUTES = 60
METRIC_NAMES = ["Invocations", "Errors", "Throttles", "Duration", "ConcurrentExecutions"]
STATS = ["Sum", "Maximum", "Average"]
RUNBOOKS_BUCKET = os.environ.get("RUNBOOKS_BUCKET", "incident-agent-runbooks")
RUNBOOKS_INDEX = os.environ.get("RUNBOOKS_INDEX", "runbooks")
EMBED_MODEL_ID = "amazon.titan-embed-text-v2:0"
MAX_RUNBOOKS = 3


def _schema(properties: dict, required: list[str]) -> dict:
    return {"json": {"type": "object", "properties": properties, "required": required}}


FUNCTION = {"type": "string", "description": "Nombre de la función Lambda (incident-agent-*)"}
ROLE = {"type": "string", "description": "Nombre del rol IAM (incident-agent-*)"}
MINUTES = {
    "type": "integer",
    "description": f"Minutos hacia atrás desde ahora, máximo {MAX_MINUTES}",
}

TOOL_CONFIG = {
    "tools": [
        {
            "toolSpec": {
                "name": "get_logs",
                "description": (
                    "Líneas de log de la función agrupadas (las repetidas salen como [xN]). "
                    "Sin pattern busca errores, excepciones, AccessDenied, throttling y REPORT."
                ),
                "inputSchema": _schema(
                    {
                        "function": FUNCTION,
                        "pattern": {
                            "type": "string",
                            "description": "Filter pattern de CloudWatch Logs (opcional)",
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
                "description": "Una métrica de AWS/Lambda de la función, punto por minuto (UTC).",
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
                    "Configuración de la función: runtime, timeout, memoria, rol, "
                    "concurrencia reservada y nombres de variables de entorno."
                ),
                "inputSchema": _schema({"function": FUNCTION}, ["function"]),
            }
        },
        {
            "toolSpec": {
                "name": "get_iam_policy_summary",
                "description": (
                    "Permisos del rol de una función: acciones y recursos de sus políticas. "
                    "Con action y resource, simula si el rol puede hacer esa acción."
                ),
                "inputSchema": _schema(
                    {
                        "role": ROLE,
                        "action": {"type": "string", "description": "Ej.: dynamodb:UpdateItem"},
                        "resource": {"type": "string", "description": "ARN del recurso"},
                    },
                    ["role"],
                ),
            }
        },
        {
            "toolSpec": {
                "name": "search_runbooks",
                "description": (
                    "Busca en los runbooks del equipo (síntomas, cómo confirmar, causas, "
                    "solución). Describe los síntomas en inglés con los textos exactos de "
                    "logs y métricas. Devuelve los runbooks más parecidos con sus secciones."
                ),
                "inputSchema": _schema(
                    {
                        "query": {"type": "string", "description": "Síntomas a buscar"},
                        "k": {
                            "type": "integer",
                            "description": f"Runbooks a devolver, máximo {MAX_RUNBOOKS}",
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
def _bedrock():
    return boto3.client("bedrock-runtime")


@functools.cache
def _s3vectors():
    return boto3.client("s3vectors")


def _project_name(value) -> str:
    if not isinstance(value, str) or not value.startswith(PROJECT_PREFIX):
        raise ToolInputError(f"Solo se permiten recursos que empiecen por {PROJECT_PREFIX}")
    return value


def _since(args: dict, until: datetime) -> datetime:
    minutes = int(args.get("minutes", 15))
    return until - timedelta(minutes=max(1, min(minutes, MAX_MINUTES)))


def get_logs(args: dict, until: datetime):
    function = _project_name(args.get("function"))
    pattern = args.get("pattern") or evidence.LOG_PATTERN
    return evidence.get_logs(function, _since(args, until), until, pattern)


def get_metrics(args: dict, until: datetime):
    function = _project_name(args.get("function"))
    metric, stat = args.get("metric"), args.get("stat")
    if metric not in METRIC_NAMES or stat not in STATS:
        raise ToolInputError(f"metric debe ser uno de {METRIC_NAMES} y stat uno de {STATS}")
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
        raise ToolInputError("query debe ser un texto con los síntomas")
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
    "search_runbooks": search_runbooks,
}


def run(name: str, args: dict, until: datetime) -> tuple[dict, str]:
    """Ejecuta una herramienta. Devuelve (contenido para el modelo, "success" o "error")."""
    handler = HANDLERS.get(name)
    if handler is None:
        return {"error": f"Herramienta desconocida: {name}"}, "error"
    try:
        return {"result": handler(args, until)}, "success"
    except Exception as err:  # el modelo ve el error y puede corregir la petición
        return {"error": f"{type(err).__name__}: {err}"}, "error"
