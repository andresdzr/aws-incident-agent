"""Carga y valida eval/scenarios.toml (fase 8). Sin AWS: se puede probar en local."""

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCENARIOS_FILE = ROOT / "eval" / "scenarios.toml"
RUNBOOKS_DIR = ROOT / "runbooks"

# Modos que se activan con el parámetro SSM de la demo app
SSM_FAULTS = {
    "timeout",
    "timeout_partial",
    "timeout_iam",
    "iam",
    "iam_delete",
    "code_error",
    "code_error_type",
}
# Modos que cambian la configuración de la Lambda o no rompen nada
OTHER_FAULTS = {"throttle", "config", "config_missing", "none"}
FLAGS = {"noise", "misleading"}
CATEGORIES = {
    "timeout",
    "error_codigo",
    "permisos",
    "throttling",
    "dependencia",
    "configuracion",
    "desconocido",
}


@dataclass(frozen=True)
class Scenario:
    id: str
    fault: str
    category: tuple[str, ...]
    runbooks: tuple[str, ...]
    root_cause: str
    requests: int
    flags: tuple[str, ...] = ()
    trap: bool = False
    extra: dict = field(default_factory=dict, compare=False)

    @property
    def ssm_value(self) -> str:
        """Valor del parámetro de fallos: 'iam+noise'. Los fallos de configuración y el
        control dejan la app en 'none' (con banderas si las hay)."""
        base = self.fault if self.fault in SSM_FAULTS else "none"
        return "+".join([base, *self.flags])

    @property
    def is_control(self) -> bool:
        """Sin fallo real: no salta ninguna alarma, se usa una sintética."""
        return self.fault == "none"


def load(path: Path = SCENARIOS_FILE) -> list[Scenario]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    defaults = data.get("defaults", {})
    scenarios = []
    for raw in data["scenario"]:
        raw = {**defaults, **raw}
        runbook = raw.pop("runbook")
        scenarios.append(
            Scenario(
                id=raw.pop("id"),
                fault=raw.pop("fault"),
                category=tuple(raw.pop("category")),
                runbooks=tuple(
                    r for r in ([runbook] if isinstance(runbook, str) else runbook) if r
                ),
                root_cause=raw.pop("root_cause"),
                requests=int(raw.pop("requests")),
                flags=tuple(raw.pop("flags", [])),
                trap=bool(raw.pop("trap", False)),
                extra=raw,
            )
        )
    validate(scenarios)
    return scenarios


def validate(scenarios: list[Scenario]) -> None:
    """Falla con un mensaje claro antes de romper nada en AWS."""
    ids = [s.id for s in scenarios]
    duplicated = {i for i in ids if ids.count(i) > 1}
    if duplicated:
        raise ValueError(f"ids repetidos: {sorted(duplicated)}")
    known_runbooks = {p.stem for p in RUNBOOKS_DIR.glob("*.md")}
    for s in scenarios:
        problems = []
        if s.fault not in SSM_FAULTS | OTHER_FAULTS:
            problems.append(f"fault desconocido {s.fault}")
        if s.fault == "config_missing" and s.flags:
            problems.append("config_missing falla al arrancar: las banderas no se verían")
        if not set(s.flags) <= FLAGS:
            problems.append(f"banderas desconocidas {s.flags}")
        if not s.category or not set(s.category) <= CATEGORIES:
            problems.append(f"categoría desconocida {s.category}")
        if not set(s.runbooks) <= known_runbooks:
            problems.append(f"runbook inexistente {s.runbooks}")
        if not 5 <= s.requests <= 60:
            problems.append("requests debe estar entre 5 y 60")
        if s.extra:
            problems.append(f"claves desconocidas {sorted(s.extra)}")
        if problems:
            raise ValueError(f"{s.id}: {'; '.join(problems)}")
