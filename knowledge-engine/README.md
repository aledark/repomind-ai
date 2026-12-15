# knowledge-engine

Sistema que permite hacer preguntas en lenguaje natural sobre los proyectos de trabajo de la organización, a partir de sus READMEs. Por ejemplo: *"¿Cuántos proyectos tienen un modelo de ML?"* o *"¿Qué hace el proyecto X?"*.

## Qué problema resuelve

Los READMEs describen los proyectos, pero buscarlos uno por uno no escala. Este componente indexa esa documentación y expone un agente que responde preguntas usando solo esa información.

## Cómo funciona

El sistema tiene dos flujos. Ambos comparten el bucket de documentos y el índice de vectores.

### 1. Ingesta (cuando se sube un README)

```
README.md en S3 → EventBridge → Lambda kb-proyectos-ingest
                                    ├─ divide el texto en fragmentos por secciones Markdown
                                    ├─ genera un embedding por fragmento (Titan Text Embeddings V2)
                                    ├─ guarda los vectores en S3 Vectors (índice "readmes")
                                    ├─ escribe un manifiesto en manifiestos/ (para poder reemplazar después)
                                    └─ si es un README, extrae un catálogo con Nova Micro → catalogo/<proyecto>.json
```

- **Fragmentos:** el texto se corta por encabezados (`#`, `##`, `###`) y, si una sección es larga, en bloques de 2000 caracteres con 200 de solapamiento.
- **Reingesta:** si un README se vuelve a subir, la Lambda borra primero sus vectores anteriores usando el manifiesto. Así no quedan fragmentos viejos.
- **Catálogo:** para cada README, Nova Micro devuelve un JSON con campos como `usa_ml`, `lenguajes`, `frameworks` y `servicios_aws`. Se guarda en `catalogo/`.

### 2. Consulta (agente)

Se puede preguntar desde la interfaz de chat de la raíz del repo (`app.py`) o desde la CLI con `aws lambda invoke`.

```
Pregunta → Lambda kb-proyectos-agente (Nova Micro con Converse + herramientas)
              ├─ consultar_catalogo(campo, valor)  → conteos y listados exactos
              └─ buscar_documentacion(consulta)    → fragmentos relevantes de S3 Vectors
           → Respuesta en español, citando el nombre del proyecto
```

El agente decide qué herramienta usar según la pregunta. Las reglas están en `agente/agente_sistema.txt`.

| Tipo de pregunta | Herramienta | Ejemplo |
|---|---|---|
| Conteo o listado | `consultar_catalogo` | "¿Cuántos proyectos tienen ML?" |
| Descripción o arquitectura | `buscar_documentacion` | "¿Qué hace el proyecto X?" |
| Combinada | Ambas | "¿Qué proyectos de NLP usan Python y qué resuelven?" |

## Por qué un catálogo además de búsqueda vectorial

Una búsqueda vectorial devuelve solo los fragmentos más parecidos (por ejemplo, 8). Si hay 30 proyectos de ML, el modelo vería algunos y contaría mal. Por eso los conteos salen del catálogo, que tiene un registro por proyecto, y la búsqueda vectorial se usa solo para preguntas descriptivas.

## Componentes

| Archivo | Función |
|---|---|
| `deploy.sh` | Crea los buckets, el índice, el rol IAM, las Lambdas y la regla de EventBridge. Es repetible. |
| `ingest/handler.py` | Lógica de ingesta: fragmentado, embeddings, vectores, manifiestos y catálogo. |
| `ingest/extraer_catalogo.txt` | Prompt que extrae el catálogo de cada README. |
| `agente/handler.py` | Lógica del agente: herramientas, bucle de Converse y límite de 6 vueltas. |
| `agente/agente_sistema.txt` | Prompt del agente: reglas de uso de herramientas, idioma y formato. |
| `../app.py` | Interfaz de chat local (Streamlit) que invoca al agente con boto3. |

## Modelos

| Uso | Modelo |
|---|---|
| Embeddings | `amazon.titan-embed-text-v2:0` (1024 dimensiones, normalizados) |
| Extracción de catálogo | `us.amazon.nova-micro-v1:0` |
| Agente | `us.amazon.nova-micro-v1:0` |

Cambiar el modelo de embeddings obliga a crear un índice nuevo y reindexar todo, porque la dimensión queda fija.

## Limitaciones conocidas

- **Calidad del catálogo:** Nova Micro puede marcar `usa_ml: true` por una simple mención. Revisa una muestra de `catalogo/` antes de confiar en los conteos. Si hace falta más precisión, cambia `EXTRACT_MODEL` a un modelo más grande.
- **Solo READMEs:** se procesan archivos `.md` y `.txt`. Otros formatos no se indexan.
- **Borrados no sincronizados:** eliminar un README de S3 no borra sus vectores ni su catálogo. Hay que hacerlo manualmente o agregar una regla para `Object Deleted`.
- **Nombre del proyecto:** se toma del nombre de la carpeta padre del README (`proyectos/<nombre>/README.md`). Si la carpeta tiene un nombre distinto al repositorio, el agente mostrará ese nombre.
- **Sin evaluación automática:** aún no hay un conjunto de preguntas con respuestas esperadas para medir cambios de prompts o chunking.

## Despliegue

Ver [`../docs/deployment.md`](../docs/deployment.md).
