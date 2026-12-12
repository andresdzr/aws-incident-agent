"""Indexa los runbooks en S3 Vectors (fase 6).

Uso:
  python scripts/ingest_runbooks.py --bucket incident-agent-runbooks --index runbooks
  python scripts/ingest_runbooks.py ... --dry-run
  python scripts/ingest_runbooks.py ... --query "REPORT Status: timeout"
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import boto3

EMBED_MODEL_ID = "amazon.titan-embed-text-v2:0"
DIMENSIONS = 1024  # debe coincidir con el índice de Terraform
BATCH = 100  # put_vectors/delete_vectors admiten hasta 500 por llamada


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def chunk_runbook(name: str, markdown: str) -> list[dict]:
    """Un trozo por cada sección '## ', con el título e intro delante."""
    title = name
    intro: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    for line in markdown.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
        elif line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif sections:
            sections[-1][1].append(line)
        else:
            intro.append(line)

    header = "\n".join([f"# {title}", *intro]).strip()
    return [
        {
            "key": f"{name}#{slugify(section)}",
            "runbook": name,
            "seccion": section,
            "texto": f"{header}\n\n## {section}\n" + "\n".join(body).strip(),
        }
        for section, body in sections
    ]


def load_chunks(folder: Path) -> list[dict]:
    chunks: list[dict] = []
    for path in sorted(folder.glob("*.md")):
        chunks.extend(chunk_runbook(path.stem, path.read_text(encoding="utf-8")))
    keys = [c["key"] for c in chunks]
    if len(keys) != len(set(keys)):
        raise ValueError("Claves duplicadas: revisa secciones repetidas")
    return chunks


def embed(bedrock, text: str) -> tuple[list[float], int]:
    response = bedrock.invoke_model(
        modelId=EMBED_MODEL_ID,
        body=json.dumps({"inputText": text, "dimensions": DIMENSIONS, "normalize": True}),
    )
    payload = json.loads(response["body"].read())
    return payload["embedding"], payload["inputTextTokenCount"]


def existing_keys(s3v, bucket: str, index: str) -> set[str]:
    keys: set[str] = set()
    kwargs = {"vectorBucketName": bucket, "indexName": index}
    while True:
        page = s3v.list_vectors(**kwargs)
        keys.update(v["key"] for v in page.get("vectors", []))
        if not page.get("nextToken"):
            return keys
        kwargs["nextToken"] = page["nextToken"]


def ingest(s3v, bedrock, bucket: str, index: str, chunks: list[dict]) -> None:
    vectors, tokens = [], 0
    for c in chunks:
        embedding, n = embed(bedrock, c["texto"])
        tokens += n
        vectors.append(
            {
                "key": c["key"],
                "data": {"float32": embedding},
                "metadata": {"runbook": c["runbook"], "seccion": c["seccion"], "texto": c["texto"]},
            }
        )
    for i in range(0, len(vectors), BATCH):
        s3v.put_vectors(vectorBucketName=bucket, indexName=index, vectors=vectors[i : i + BATCH])

    stale = sorted(existing_keys(s3v, bucket, index) - {c["key"] for c in chunks})
    for i in range(0, len(stale), BATCH):
        s3v.delete_vectors(vectorBucketName=bucket, indexName=index, keys=stale[i : i + BATCH])

    print(f"Escritos {len(vectors)} vectores, borrados {len(stale)}, {tokens} tokens de embeddings")


def search(s3v, bedrock, bucket: str, index: str, query: str, k: int = 3) -> list[dict]:
    vector, _ = embed(bedrock, query)
    response = s3v.query_vectors(
        vectorBucketName=bucket,
        indexName=index,
        queryVector={"float32": vector},
        topK=k,
        returnDistance=True,
        returnMetadata=True,
    )
    return response["vectors"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default="runbooks")
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--index", required=True)
    parser.add_argument("--region", default="eu-west-1")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--query")
    args = parser.parse_args()

    bedrock = boto3.client("bedrock-runtime", region_name=args.region)
    s3v = boto3.client("s3vectors", region_name=args.region)

    if args.query:
        for hit in search(s3v, bedrock, args.bucket, args.index, args.query):
            print(f"{hit['distance']:.3f}  {hit['key']}")
        return

    chunks = load_chunks(Path(args.dir))
    print(f"{len(chunks)} trozos en {args.dir}/")
    if args.dry_run:
        for c in chunks:
            print(f"  {c['key']} ({len(c['texto'])} caracteres)")
        return
    ingest(s3v, bedrock, args.bucket, args.index, chunks)


if __name__ == "__main__":
    main()
