import hashlib
import json
import os
import re
import urllib.parse

import boto3

s3 = boto3.client("s3")
bedrock = boto3.client("bedrock-runtime")
s3v = boto3.client("s3vectors")

DOCS_BUCKET = os.environ["DOCS_BUCKET"]
VECTOR_BUCKET = os.environ["VECTOR_BUCKET"]
VECTOR_INDEX = os.environ["VECTOR_INDEX"]
EMBED_MODEL = os.environ.get("EMBED_MODEL", "amazon.titan-embed-text-v2:0")
EXTRACT_MODEL = os.environ.get("EXTRACT_MODEL", "us.amazon.nova-micro-v1:0")

DIMS = 1024
CHUNK_SIZE = 2000
OVERLAP = 200
CATALOG_PREFIX = "catalogo/"
MANIFEST_PREFIX = "manifiestos/"

PROMPT_EXTRACCION = open(
    os.path.join(os.path.dirname(__file__), "extraer_catalogo.txt"), encoding="utf-8"
).read()


def chunk_text(text):
    """Divide por secciones Markdown (#, ##, ###) y luego por tamaño con solapamiento."""
    secciones = [s.strip() for s in re.split(r"\n(?=#{1,3}\s)", text) if s.strip()]
    chunks = []
    for seccion in secciones:
        for inicio in range(0, len(seccion), CHUNK_SIZE - OVERLAP):
            pedazo = seccion[inicio:inicio + CHUNK_SIZE]
            if pedazo.strip():
                chunks.append(pedazo)
    return chunks


def embed(texto):
    resp = bedrock.invoke_model(
        modelId=EMBED_MODEL,
        body=json.dumps({"inputText": texto, "dimensions": DIMS, "normalize": True}),
        contentType="application/json",
        accept="application/json",
    )
    return json.loads(resp["body"].read())["embedding"]


def nombre_proyecto(key):
    partes = key.split("/")
    return partes[-2] if len(partes) >= 2 else "sin-proyecto"


def doc_id(key):
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def borrar_vectores_anteriores(key):
    """Si el README ya existía, borra sus vectores viejos (pueden haber cambiado de cantidad)."""
    manifest_key = f"{MANIFEST_PREFIX}{doc_id(key)}.json"
    try:
        previo = json.loads(s3.get_object(Bucket=DOCS_BUCKET, Key=manifest_key)["Body"].read())
    except s3.exceptions.NoSuchKey:
        return
    claves = [f"{doc_id(key)}#{i}" for i in range(previo["chunks"])]
    for i in range(0, len(claves), 500):
        s3v.delete_vectors(
            vectorBucketName=VECTOR_BUCKET, indexName=VECTOR_INDEX, keys=claves[i:i + 500]
        )


def extraer_catalogo(proyecto, texto):
    resp = bedrock.converse(
        modelId=EXTRACT_MODEL,
        messages=[{"role": "user", "content": [{"text": PROMPT_EXTRACCION + "\n\nREADME:\n" + texto[:12000]}]}],
        inferenceConfig={"maxTokens": 800, "temperature": 0},
    )
    raw = resp["output"]["message"]["content"][0]["text"]
    match = re.search(r"\{.*\}", raw, re.S)
    datos = json.loads(match.group(0)) if match else {}
    datos["proyecto"] = proyecto
    s3.put_object(
        Bucket=DOCS_BUCKET,
        Key=f"{CATALOG_PREFIX}{proyecto}.json",
        Body=json.dumps(datos, ensure_ascii=False).encode("utf-8"),
        ContentType="application/json",
    )


def lambda_handler(event, context):
    # Evento de EventBridge (S3 Object Created)
    bucket = event["detail"]["bucket"]["name"]
    key = urllib.parse.unquote_plus(event["detail"]["object"]["key"])

    if bucket != DOCS_BUCKET or not key.lower().endswith((".md", ".txt")):
        return {"ignorado": key}
    if key.startswith((CATALOG_PREFIX, MANIFEST_PREFIX)):
        return {"ignorado": key}

    texto = s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8", errors="ignore")
    proyecto = nombre_proyecto(key)
    chunks = chunk_text(texto)

    borrar_vectores_anteriores(key)

    vectores = [
        {
            "key": f"{doc_id(key)}#{i}",
            "data": {"float32": embed(chunk)},
            "metadata": {"source_key": key, "project": proyecto, "chunk": i, "text": chunk},
        }
        for i, chunk in enumerate(chunks)
    ]
    for i in range(0, len(vectores), 100):
        s3v.put_vectors(vectorBucketName=VECTOR_BUCKET, indexName=VECTOR_INDEX, vectors=vectores[i:i + 100])

    s3.put_object(
        Bucket=DOCS_BUCKET,
        Key=f"{MANIFEST_PREFIX}{doc_id(key)}.json",
        Body=json.dumps({"source_key": key, "chunks": len(chunks)}).encode("utf-8"),
    )

    if os.path.basename(key).lower().startswith("readme"):
        extraer_catalogo(proyecto, texto)

    return {"ok": key, "chunks": len(chunks)}
