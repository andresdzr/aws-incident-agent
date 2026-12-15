"""Calcula las cifras de eval/RESULTS.md a partir de los resultados y las notas.

Uso: python eval/report.py --run-id 2026-12-15  (imprime las tablas en Markdown)

- eval/results/<run_id>.jsonl: lo que guardó eval/run.py (un escenario por línea).
- eval/scores.csv: nota de causa raíz y de arreglo (0-2) de cada diagnóstico.
"""

import argparse
import csv
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROD_MODEL = "eu.amazon.nova-2-lite-v1:0"
# Orden y nombres de las variantes en las tablas
VARIANTS = {
    "v1-lite": "v1 (fixed evidence), Nova 2 Lite",
    "v2-sinrag-lite": "v2 tools, no RAG, Nova 2 Lite",
    "v2-micro": "v2 tools + RAG, Nova Micro",
    "v2-pro": "v2 tools + RAG, Nova Pro",
    "v2-lite": "v2 tools + RAG, Nova 2 Lite (production)",
}
CATEGORIES = [
    "timeout",
    "permisos",
    "throttling",
    "error_codigo",
    "configuracion",
    "desconocido",
]


def variant_key(version: str, model: str) -> str:
    short = {"eu.amazon.nova-micro-v1:0": "micro", "eu.amazon.nova-pro-v1:0": "pro"}
    suffix = short.get(model, "lite")
    return {"v1": "v1-lite", "v2-sin-rag": "v2-sinrag-lite"}.get(version, f"v2-{suffix}")


def load(run_id: str) -> tuple[list[dict], dict]:
    path = ROOT / "eval" / "results" / f"{run_id}.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    with (ROOT / "eval" / "scores.csv").open(encoding="utf-8") as f:
        scores = {(r["scenario"], r["variant"]): r for r in csv.DictReader(f)}
    return rows, scores


def diagnoses(rows: list[dict]) -> list[tuple[dict, str, dict]]:
    """(escenario, variante, diagnóstico). El de producción cuenta como v2-lite."""
    out = []
    for row in rows:
        for v in row.get("variants", []):
            out.append((row, variant_key(v["version"], v["modelo"]), v))
        if row.get("prod", {}).get("categoria"):
            out.append((row, "v2-lite", row["prod"]))
    return out


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(p * (len(ordered) - 1)))]


def summary_table(rows, scores) -> str:
    lines = [
        "| Variant | Exact root cause | Category | Traps (12) | Root cause (0-60) | Fix (0-60) "
        "| Right runbook | Mean cost | Median agent time |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    by_variant: dict[str, list] = {k: [] for k in VARIANTS}
    for row, key, d in diagnoses(rows):
        by_variant[key].append((row, d))
    for key, name in VARIANTS.items():
        items = by_variant[key]
        hits = sum(d["categoria"] in row["expected_category"] for row, d in items)
        traps = [(r, d) for r, d in items if r["trap"]]
        trap_hits = sum(d["categoria"] in r["expected_category"] for r, d in traps)
        cause = sum(int(scores[(r["scenario"], key)]["causa"]) for r, _ in items)
        exact = sum(scores[(r["scenario"], key)]["causa"] == "2" for r, _ in items)
        fix = sum(int(scores[(r["scenario"], key)]["arreglo"]) for r, _ in items)
        runbook = "n/a"
        if key not in ("v1-lite", "v2-sinrag-lite"):
            good = sum(
                (d.get("runbook") or "") in r["expected_runbooks"]
                or (not r["expected_runbooks"] and not d.get("runbook"))
                for r, d in items
            )
            runbook = f"{good}/{len(items)}"
        costs = [d["coste_usd"] for _, d in items if d.get("coste_usd") is not None]
        latency = [d["latencia_ms"] / 1000 for _, d in items if d.get("latencia_ms")]
        lines.append(
            f"| {name} | **{exact}/{len(items)}** | {hits}/{len(items)} "
            f"| {trap_hits}/{len(traps)} | {cause} | {fix} "
            f"| {runbook} | {statistics.mean(costs):.4f} USD | {statistics.median(latency):.1f} s |"
        )
    return "\n".join(lines)


def timing_table(rows) -> str:
    detection = [r["detection_s"] for r in rows if r.get("detection_s") is not None]
    total = [r["e2e_s"] for r in rows if r.get("e2e_s") is not None]
    agent = [r["prod"]["latencia_ms"] / 1000 for r in rows if r.get("prod", {}).get("latencia_ms")]
    lines = [
        f"| Time (n={len(total)} real incidents) | Median | p90 | Max |",
        "|---|---|---|---|",
    ]
    for name, values in (
        ("Fault -> alarm (CloudWatch)", detection),
        ("Agent (production)", agent),
        ("Fault -> diagnosis saved and sent", total),
    ):
        lines.append(
            f"| {name} | {statistics.median(values):.0f} s | {percentile(values, 0.9):.0f} s "
            f"| {max(values):.0f} s |"
        )
    return "\n".join(lines)


def confusion_table(rows, key: str = "v2-lite") -> str:
    head = "| Real \\ Predicted | " + " | ".join(CATEGORIES) + " |"
    lines = [head, "|---" * (len(CATEGORIES) + 1) + "|"]
    counts: dict[tuple[str, str], int] = {}
    labels = []
    for row, k, d in diagnoses(rows):
        if k != key:
            continue
        real = "+".join(row["expected_category"])
        labels.append(real)
        counts[(real, d["categoria"])] = counts.get((real, d["categoria"]), 0) + 1
    for real in dict.fromkeys(labels):
        cells = [str(counts.get((real, c), "")) for c in CATEGORIES]
        lines.append(f"| {real} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def total_cost(rows) -> float:
    return sum(d.get("coste_usd") or 0 for _, _, d in diagnoses(rows))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    rows, scores = load(args.run_id)
    print("## Accuracy and cost per variant\n")
    print(summary_table(rows, scores))
    print("\n## Time\n")
    print(timing_table(rows))
    print("\n## Confusion matrix (production: v2 + RAG, Nova 2 Lite)\n")
    print(confusion_table(rows))
    print(f"\nTotal Bedrock cost of the evaluation: {total_cost(rows):.2f} USD")


if __name__ == "__main__":
    main()
