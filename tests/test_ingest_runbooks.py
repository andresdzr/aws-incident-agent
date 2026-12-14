from pathlib import Path

from ingest_runbooks import chunk_runbook, load_chunks

SAMPLE = """# Lambda throttling caused by reserved concurrency

Category: throttling. Service: AWS Lambda.

## Symptoms
- `Throttles` > 0

## Fix
- delete-function-concurrency
"""

RUNBOOKS = Path(__file__).resolve().parents[1] / "runbooks"


def test_one_chunk_per_section():
    chunks = chunk_runbook("lambda-throttling", SAMPLE)
    assert [c["seccion"] for c in chunks] == ["Symptoms", "Fix"]


def test_keys_are_stable():
    keys = [c["key"] for c in chunk_runbook("lambda-throttling", SAMPLE)]
    assert keys == ["lambda-throttling#symptoms", "lambda-throttling#fix"]


def test_chunk_has_title_and_category_but_not_other_sections():
    texto = chunk_runbook("x", SAMPLE)[1]["texto"]
    assert texto.startswith("# Lambda throttling caused by reserved concurrency")
    assert "Category: throttling" in texto
    assert "delete-function-concurrency" in texto
    assert "`Throttles`" not in texto


def test_real_runbooks_have_five_sections_each():
    chunks = load_chunks(RUNBOOKS)
    assert len(chunks) == len(list(RUNBOOKS.glob("*.md"))) * 5
    assert all(len(c["texto"]) < 4000 for c in chunks)
