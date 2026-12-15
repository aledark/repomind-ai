import json
import os

import boto3

s3 = boto3.client("s3")
bedrock = boto3.client("bedrock-runtime")
s3v = boto3.client("s3vectors")

DOCS_BUCKET = os.environ["DOCS_BUCKET"]
VECTOR_BUCKET = os.environ["VECTOR_BUCKET"]
VECTOR_INDEX = os.environ["VECTOR_INDEX"]
EMBED_MODEL = os.environ.get("EMBED_MODEL", "amazon.titan-embed-text-v2:0")
CHAT_MODEL = os.environ.get("CHAT_MODEL", "us.amazon.nova-micro-v1:0")
DIMS = 1024

SYSTEM_PROMPT = open(
    os.path.join(os.path.dirname(__file__), "agente_sistema.txt"), encoding="utf-8"
).read()

TOOL_CONFIG = {
    "tools": [
        {
            "toolSpec": {
                "name": "buscar_documentacion",
                "description": (
                    "Busca fragmentos relevantes en los READMEs de los proyectos. Úsala para preguntas "
                    "sobre qué hace un proyecto, cómo funciona, su arquitectura o sus tecnologías."
                ),
                "inputSchema": {"json": {
                    "type": "object",
                    "properties": {"consulta": {"type": "string", "description": "Pregunta o tema a buscar"}},
                    "required": ["consulta"],
                }},
            }
        },
        {
            "toolSpec": {
                "name": "consultar_catalogo",
                "description": (
                    "Devuelve el total y la lista de proyectos cuyo campo del catálogo coincide con el valor. "
                    "Úsala para contar o listar proyectos. Ejemplos: campo 'usa_ml' valor 'true'; "
                    "campo 'lenguajes' valor 'python'; campo 'servicios_aws' valor 'lambda'."
                ),
                "inputSchema": {"json": {
                    "type": "object",
                    "properties": {
                        "campo": {"type": "string"},
                        "valor": {"type": "string"},
                    },
                    "required": ["campo", "valor"],
                }},
            }
        },
    ]
}


def embed(texto):
    resp = bedrock.invoke_model(
        modelId=EMBED_MODEL,
        body=json.dumps({"inputText": texto, "dimensions": DIMS, "normalize": True}),
        contentType="application/json",
        accept="application/json",
    )
    return json.loads(resp["body"].read())["embedding"]


def buscar_documentacion(consulta, top_k=8):
    resp = s3v.query_vectors(
        vectorBucketName=VECTOR_BUCKET,
        indexName=VECTOR_INDEX,
        queryVector={"float32": embed(consulta)},
        topK=top_k,
        returnMetadata=True,
        returnDistance=True,
    )
    return {"fragmentos": [
        {
            "proyecto": v["metadata"]["project"],
            "fragmento": v["metadata"]["text"],
            "distancia": v["distance"],
        }
        for v in resp["vectors"]
    ]}


def _coincide(valor_catalogo, valor):
    v = valor.strip().lower()
    if isinstance(valor_catalogo, list):
        return any(v in str(x).lower() for x in valor_catalogo)
    return str(valor_catalogo).lower() == v


def consultar_catalogo(campo, valor):
    proyectos = []
    paginador = s3.get_paginator("list_objects_v2")
    for pagina in paginador.paginate(Bucket=DOCS_BUCKET, Prefix="catalogo/"):
        for obj in pagina.get("Contents", []):
            item = json.loads(s3.get_object(Bucket=DOCS_BUCKET, Key=obj["Key"])["Body"].read())
            if campo in item and _coincide(item[campo], valor):
                proyectos.append(item["proyecto"])
    return {"total": len(proyectos), "proyectos": sorted(proyectos)}


def ejecutar_herramienta(nombre, entrada):
    if nombre == "buscar_documentacion":
        return buscar_documentacion(entrada["consulta"])
    if nombre == "consultar_catalogo":
        return consultar_catalogo(entrada["campo"], entrada["valor"])
    return {"error": f"herramienta desconocida: {nombre}"}


def lambda_handler(event, context):
    pregunta = event["pregunta"]
    mensajes = [{"role": "user", "content": [{"text": pregunta}]}]

    for _ in range(6):  # límite de vueltas para evitar bucles
        resp = bedrock.converse(
            modelId=CHAT_MODEL,
            system=[{"text": SYSTEM_PROMPT}],
            messages=mensajes,
            toolConfig=TOOL_CONFIG,
            inferenceConfig={"maxTokens": 1024, "temperature": 0},
        )
        msg = resp["output"]["message"]
        mensajes.append(msg)

        if resp["stopReason"] != "tool_use":
            texto = "".join(b.get("text", "") for b in msg["content"])
            return {"pregunta": pregunta, "respuesta": texto}

        resultados = []
        for bloque in msg["content"]:
            if "toolUse" in bloque:
                tu = bloque["toolUse"]
                salida = ejecutar_herramienta(tu["name"], tu["input"])
                resultados.append({"toolResult": {
                    "toolUseId": tu["toolUseId"],
                    "content": [{"json": salida}],
                }})
        mensajes.append({"role": "user", "content": resultados})

    return {"pregunta": pregunta, "respuesta": "No pude completar la consulta. Intenta reformularla."}
