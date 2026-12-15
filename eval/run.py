"""Evaluación de la fase 8: rompe la demo, espera al diagnóstico, prueba variantes, arregla.

Uso (desde la raíz del repo, con la sesión SSO iniciada):
    python eval/run.py --run-id 2026-12-15a                 # los 30 escenarios
    python eval/run.py --run-id 2026-12-15a --only code-01  # uno o varios (coma)
    python eval/run.py --run-id prueba --dry-run            # solo valida y muestra el plan

Cada escenario: candado de la demo pública -> fallo -> tráfico -> diagnóstico de
producción (alarma real, Telegram) -> variantes en modo eval -> arreglo -> espera.
Los resultados se añaden a eval/results/<run_id>.jsonl, una línea por escenario; si se
corta, al relanzar con el mismo run_id se salta lo ya hecho.
"""

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

import boto3
from botocore.config import Config

import scenarios as sc

PROFILE = "incident-agent"
REGION = "eu-west-1"
PROJECT = "incident-agent"
DEMO_FN = f"{PROJECT}-demo-app"
DIAGNOSER_FN = f"{PROJECT}-diagnoser"
DIAG_TABLE = f"{PROJECT}-diagnoses"
ITEMS_TABLE = f"{PROJECT}-items"
FAULT_PARAM = f"/{PROJECT}/fault_mode"
ALARMS = [f"{DEMO_FN}-errors", f"{DEMO_FN}-duration", f"{DEMO_FN}-throttles"]
PROD_MODEL = "eu.amazon.nova-2-lite-v1:0"
# (variante, modelo) que se lanzan en modo eval además del diagnóstico de producción
# (que es v2 + RAG con Nova 2 Lite). En los escenarios de control también se lanza ese.
EVAL_VARIANTS = [
    ("v1", PROD_MODEL),
    ("v2-sin-rag", PROD_MODEL),
    ("v2", "eu.amazon.nova-micro-v1:0"),
    ("v2", "eu.amazon.nova-pro-v1:0"),
]
CACHE_WAIT_S = 6  # la demo app guarda el modo de fallo 5 s en memoria
TRAFFIC_PAUSE_S = 2
DIAGNOSIS_TIMEOUT_S = 6 * 60
# Ventana del agente (10 min) + margen: los logs de un escenario no deben verse en el
# siguiente. También cubre el candado de 5 min del diagnoser y la vuelta a OK.
COOLDOWN_S = 11 * 60
LOCK_ID_PREFIX = "eval-"
RESULTS_DIR = sc.ROOT / "eval" / "results"


def log(message: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


# --- Piezas puras (con tests) -------------------------------------------------


def find_prod_diagnosis(items: list[dict], since: datetime) -> dict | None:
    """El primer diagnóstico de producción de la demo app con alarma posterior a `since`."""
    prefix = f"DIAG#{DEMO_FN}#"
    found = []
    for item in items:
        if not item["pk"].startswith(prefix):
            continue
        alarm_time = datetime.fromisoformat(item["pk"].removeprefix(prefix))
        if alarm_time >= since:
            found.append((alarm_time, item))
    return min(found, key=lambda pair: pair[0])[1] if found else None


def summarize(result: dict) -> dict:
    """Lo que importa de un resultado del diagnoser para puntuar y para RESULTS.md."""
    diagnosis = result.get("diagnostico") or {}
    return {
        "version": result.get("version"),
        "modelo": result.get("modelo"),
        "categoria": diagnosis.get("categoria"),
        "confianza": diagnosis.get("confianza"),
        "causa_probable": diagnosis.get("causa_probable"),
        "solucion_propuesta": diagnosis.get("solucion_propuesta"),
        "runbook": diagnosis.get("runbook"),
        "herramientas": result.get("herramientas", []),
        "latencia_ms": _num(result.get("latencia_ms")),
        "coste_usd": _num(result.get("coste_usd")),
        "tokens_entrada": _num(result.get("tokens_entrada")),
        "tokens_salida": _num(result.get("tokens_salida")),
        "error": result.get("error"),
    }


def _num(value):
    """DynamoDB devuelve Decimal: a int o float para poder escribir JSON."""
    if value is None:
        return None
    number = float(value)
    return int(number) if number.is_integer() else number


def done_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {json.loads(line)["scenario"] for line in path.read_text().splitlines() if line}


def synthetic_alarm(now: datetime) -> dict:
    """Alarma de los escenarios de control: como la de Errors, pero sin fallo detrás."""
    return {
        "name": f"{DEMO_FN}-errors",
        "function_name": DEMO_FN,
        "metric_name": "Errors",
        "reason": (
            "Threshold Crossed: 1 datapoint [1.0] was greater than or equal to the threshold (1.0)."
        ),
        "timestamp": now.isoformat(),
    }


# --- AWS ---------------------------------------------------------------------


class Aws:
    def __init__(self, profile: str = PROFILE, region: str = REGION):
        session = boto3.Session(profile_name=profile, region_name=region)
        self.ssm = session.client("ssm")
        self.lambda_ = session.client(
            "lambda", config=Config(read_timeout=150, retries={"max_attempts": 0})
        )
        self.cloudwatch = session.client("cloudwatch")
        self.table = session.resource("dynamodb").Table(DIAG_TABLE)

    # Estado de la demo

    def table_name_env(self) -> str | None:
        env = self.lambda_.get_function_configuration(FunctionName=DEMO_FN)
        return env.get("Environment", {}).get("Variables", {}).get("TABLE_NAME")

    def set_env(self, table_name: str | None) -> None:
        variables = {"FAULT_PARAM": FAULT_PARAM}
        if table_name:
            variables["TABLE_NAME"] = table_name
        self.lambda_.update_function_configuration(
            FunctionName=DEMO_FN, Environment={"Variables": variables}
        )
        self.lambda_.get_waiter("function_updated_v2").wait(FunctionName=DEMO_FN)

    def alarm_states(self) -> dict[str, str]:
        alarms = self.cloudwatch.describe_alarms(AlarmNames=ALARMS)["MetricAlarms"]
        return {a["AlarmName"]: a["StateValue"] for a in alarms}

    def alarm_fields(self, name: str, alarm_time: datetime) -> dict:
        """Los mismos datos de alarma que recibió el diagnóstico de producción."""
        alarm = self.cloudwatch.describe_alarms(AlarmNames=[name])["MetricAlarms"][0]
        return {
            "name": name,
            "function_name": DEMO_FN,
            "metric_name": alarm["MetricName"],
            "reason": alarm["StateReason"],
            "timestamp": alarm_time.isoformat(),
        }

    # Candado de la demo pública: mientras corre la evaluación, nadie rompe la demo

    def hold_public_demo(self, run_id: str, seconds: int) -> None:
        self.table.put_item(
            Item={
                "pk": "DEMO#LOCK",
                "incident_id": LOCK_ID_PREFIX + run_id,
                "expires_at": int(time.time()) + seconds,
            }
        )

    def public_demo_busy(self, run_id: str) -> bool:
        item = self.table.get_item(Key={"pk": "DEMO#LOCK"}, ConsistentRead=True).get("Item")
        return bool(
            item
            and item["expires_at"] >= time.time()
            and item["incident_id"] != LOCK_ID_PREFIX + run_id
        )

    def release_public_demo(self, run_id: str) -> None:
        item = self.table.get_item(Key={"pk": "DEMO#LOCK"}, ConsistentRead=True).get("Item")
        if item and item["incident_id"] == LOCK_ID_PREFIX + run_id:
            self.table.delete_item(Key={"pk": "DEMO#LOCK"})

    # Romper y arreglar

    def inject(self, s: sc.Scenario) -> None:
        self.ssm.put_parameter(Name=FAULT_PARAM, Value=s.ssm_value, Overwrite=True)
        if s.fault == "throttle":
            self.lambda_.put_function_concurrency(
                FunctionName=DEMO_FN, ReservedConcurrentExecutions=0
            )
        elif s.fault == "config":
            self.set_env(f"{ITEMS_TABLE}-v2")
        elif s.fault == "config_missing":
            self.set_env(None)

    def fix(self) -> None:
        """Deja la demo sana. Solo toca la configuración si estaba cambiada, para que
        LastModified no cambie en cada arreglo y despiste al agente."""
        self.ssm.put_parameter(Name=FAULT_PARAM, Value="none", Overwrite=True)
        self.lambda_.delete_function_concurrency(FunctionName=DEMO_FN)
        if self.table_name_env() != ITEMS_TABLE:
            self.set_env(ITEMS_TABLE)

    # Diagnósticos

    def scan_diagnoses(self) -> list[dict]:
        items, kwargs = [], {"ProjectionExpression": "pk"}
        while True:
            page = self.table.scan(**kwargs)
            items += page["Items"]
            if "LastEvaluatedKey" not in page:
                return items
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def get_item(self, pk: str) -> dict:
        return self.table.get_item(Key={"pk": pk}, ConsistentRead=True)["Item"]

    def run_variant(self, payload: dict) -> dict:
        response = self.lambda_.invoke(
            FunctionName=DIAGNOSER_FN, Payload=json.dumps({"eval": payload}).encode()
        )
        body = json.loads(response["Payload"].read())
        if response.get("FunctionError"):
            return {"status": "error", "result": {"error": body.get("errorMessage", str(body))}}
        return body


def demo_url() -> str:
    out = subprocess.run(
        ["terraform", "-chdir=infra/main", "output", "-raw", "demo_api_url"],
        capture_output=True,
        text=True,
        check=True,
        cwd=sc.ROOT,
    )
    return out.stdout.strip() + "/items"


def send_traffic(url: str, count: int) -> dict[int, int]:
    codes: dict[int, int] = {}
    for _ in range(count):
        try:
            with urllib.request.urlopen(url, timeout=10) as res:
                code = res.status
        except urllib.error.HTTPError as err:
            code = err.code
        except (urllib.error.URLError, TimeoutError):
            code = 0
        codes[code] = codes.get(code, 0) + 1
        time.sleep(TRAFFIC_PAUSE_S)
    return codes


def wait_healthy(url: str, timeout_s: int = 60) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=10) as res:
                if res.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(2)
    raise RuntimeError("La demo no responde 200 tras el arreglo: revisa a mano")


def wait_alarms_ok(aws: Aws, timeout_s: int = 10 * 60) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        states = aws.alarm_states()
        if all(v == "OK" for v in states.values()):
            return
        time.sleep(15)
    raise RuntimeError(f"Las alarmas no vuelven a OK: {aws.alarm_states()}")


# --- Un escenario ------------------------------------------------------------


def run_scenario(aws: Aws, url: str, run_id: str, s: sc.Scenario) -> dict:
    record = {
        "run_id": run_id,
        "scenario": s.id,
        "fault": s.fault,
        "flags": list(s.flags),
        "expected_category": list(s.category),
        "expected_runbooks": list(s.runbooks),
        "root_cause": s.root_cause,
        "trap": s.trap,
    }
    started = datetime.now(UTC).replace(microsecond=0)
    record["started_at"] = started.isoformat()
    log(f"{s.id}: rompo ({s.fault} {'+'.join(s.flags)})")
    aws.inject(s)
    try:
        time.sleep(CACHE_WAIT_S)
        record["traffic"] = send_traffic(url, s.requests)
        log(f"{s.id}: tráfico {record['traffic']}")

        if s.is_control:
            alarm = synthetic_alarm(datetime.now(UTC))
            variants = [("v2", PROD_MODEL), *EVAL_VARIANTS]
        else:
            prod = wait_prod_diagnosis(aws, started)
            if prod is None:
                record["prod"] = {"error": f"Sin diagnóstico en {DIAGNOSIS_TIMEOUT_S} s"}
                log(f"{s.id}: no llegó el diagnóstico de producción")
                return record
            alarm_time = datetime.fromisoformat(prod["pk"].split("#", 2)[2])
            saved = datetime.fromisoformat(prod["guardado_en"]) if prod.get("guardado_en") else None
            record["prod"] = {"pk": prod["pk"], "alarma": prod.get("alarma"), **summarize(prod)}
            record["detection_s"] = round((alarm_time - started).total_seconds())
            if saved:
                record["e2e_s"] = round((saved - started).total_seconds())
            log(
                f"{s.id}: producción -> {record['prod']['categoria']} "
                f"(detección {record['detection_s']} s, total {record.get('e2e_s')} s)"
            )
            alarm = aws.alarm_fields(prod["alarma"], alarm_time)
            variants = EVAL_VARIANTS

        record["variants"] = []
        for variant, model in variants:
            payload = {
                "run_id": run_id,
                "scenario": s.id,
                "variant": variant,
                "model_id": model,
                "alarm": alarm,
            }
            out = aws.run_variant(payload)
            attempts = 1
            if out.get("status") == "error":
                # Como en producción, donde la Lambda reintenta una vez: si falla dos veces
                # cuenta como fallo de la variante
                out, attempts = aws.run_variant(payload), 2
            summary = {
                "pk": out.get("pk"),
                "status": out.get("status"),
                **summarize(out.get("result", {})),
            }
            summary["version"], summary["modelo"] = variant, model
            summary["intentos"] = attempts
            record["variants"].append(summary)
            outcome = summary["categoria"] or summary["error"]
            log(f"{s.id}: {variant} {model.split('.')[2]} -> {outcome}")
        return record
    finally:
        aws.fix()
        record["fixed_at"] = datetime.now(UTC).replace(microsecond=0).isoformat()
        log(f"{s.id}: arreglado")


def wait_prod_diagnosis(aws: Aws, started: datetime) -> dict | None:
    deadline = time.monotonic() + DIAGNOSIS_TIMEOUT_S
    while time.monotonic() < deadline:
        found = find_prod_diagnosis(aws.scan_diagnoses(), started)
        if found:
            return aws.get_item(found["pk"])
        time.sleep(10)
    return None


# --- Main --------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--only", help="ids separados por comas")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    scenarios = sc.load()
    if args.only:
        wanted = set(args.only.split(","))
        unknown = wanted - {s.id for s in scenarios}
        if unknown:
            parser.error(f"ids desconocidos: {sorted(unknown)}")
        scenarios = [s for s in scenarios if s.id in wanted]

    results = RESULTS_DIR / f"{args.run_id}.jsonl"
    pending = [s for s in scenarios if s.id not in done_ids(results)]
    minutes = len(pending) * 15
    log(f"{len(pending)} escenarios pendientes (~{minutes // 60} h {minutes % 60} min)")
    if args.dry_run:
        for s in pending:
            print(f"  {s.id:12} {s.ssm_value:24} {s.fault:16} -> {'/'.join(s.category)}")
        return 0

    aws = Aws()
    url = demo_url()
    if aws.public_demo_busy(args.run_id):
        log("Hay una demo pública en curso: espera a que termine (máx. 13 min)")
        return 1
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    try:
        aws.fix()  # parte de un estado sano aunque una ejecución anterior se cortara
        for i, s in enumerate(pending):
            aws.hold_public_demo(args.run_id, seconds=30 * 60)
            wait_alarms_ok(aws)
            record = run_scenario(aws, url, args.run_id, s)
            with results.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            wait_healthy(url)
            if i < len(pending) - 1:
                until = datetime.now() + timedelta(seconds=COOLDOWN_S)
                aws.hold_public_demo(args.run_id, seconds=COOLDOWN_S + 30 * 60)
                log(f"Espero hasta las {until:%H:%M:%S} para que no se mezclen los logs")
                time.sleep(COOLDOWN_S)
    except KeyboardInterrupt:
        log("Cortado a mano: arreglo la demo y salgo (relanza con el mismo --run-id)")
        aws.fix()
        return 130
    finally:
        aws.release_public_demo(args.run_id)

    log(f"Hecho: {results.relative_to(sc.ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
