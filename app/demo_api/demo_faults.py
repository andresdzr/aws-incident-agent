"""Rompe y arregla la app de demostración, como break.ps1, send-requests.ps1 y fix.ps1."""

import functools
import os
import time
import urllib.error
import urllib.request

import boto3

FAULTS = ("timeout", "iam", "throttle")
CACHE_WAIT_SECONDS = 6  # la demo-app guarda fault_mode 5 s en memoria
TRAFFIC_REQUESTS = 15
TRAFFIC_PAUSE_SECONDS = 2


@functools.cache
def _ssm():
    return boto3.client("ssm")


@functools.cache
def _lambda():
    return boto3.client("lambda")


def inject(fault: str) -> None:
    """Activa el fallo. throttle es de configuración (concurrencia 0), el resto de código."""
    if fault not in FAULTS:
        raise ValueError(f"Fallo desconocido: {fault}")
    if fault == "throttle":
        _lambda().put_function_concurrency(
            FunctionName=os.environ["DEMO_APP_FUNCTION"], ReservedConcurrentExecutions=0
        )
    else:
        _ssm().put_parameter(Name=os.environ["FAULT_PARAM"], Value=fault, Overwrite=True)


def fix() -> None:
    """Deja la demo sana sea cual sea el fallo. Se puede llamar varias veces sin problema."""
    _ssm().put_parameter(Name=os.environ["FAULT_PARAM"], Value="none", Overwrite=True)
    _lambda().delete_function_concurrency(FunctionName=os.environ["DEMO_APP_FUNCTION"])


def send_traffic(
    count: int = TRAFFIC_REQUESTS, pause: float = TRAFFIC_PAUSE_SECONDS
) -> dict[int, int]:
    """Peticiones GET a la demo durante ~1 min para que salten las alarmas. Devuelve {código: n}."""
    time.sleep(CACHE_WAIT_SECONDS)
    codes: dict[int, int] = {}
    for _ in range(count):
        try:
            with urllib.request.urlopen(os.environ["DEMO_APP_URL"], timeout=10) as res:
                code = res.status
        except urllib.error.HTTPError as err:  # 500 y 503 son lo esperado con el fallo
            code = err.code
        except (urllib.error.URLError, TimeoutError):
            code = 0
        codes[code] = codes.get(code, 0) + 1
        time.sleep(pause)
    return codes
