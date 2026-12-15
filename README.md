# repomind-ai

Herramientas de IA para la documentación y el conocimiento de los proyectos de trabajo.

## Componentes

| Carpeta | Descripción |
|---|---|
| `documentation-engine/` | Automatización de documentación de proyectos. |
| `knowledge-engine/` | Flujo de ingesta y consulta: S3 → Bedrock (embeddings) → S3 Vectors, con un agente que responde preguntas sobre los proyectos. |
| `docs/` | Documentación de despliegue y diagrama de arquitectura. |

## Arquitectura (knowledge-engine)

![Arquitectura](docs/architecture.png)

- **Ingesta:** un README subido a S3 dispara EventBridge, que llama a la Lambda `kb-proyectos-ingest`. Esta genera embeddings con Titan Text Embeddings V2, guarda los vectores en S3 Vectors y extrae un catálogo estructurado con Nova Micro.
- **Agente:** la Lambda `kb-proyectos-agente` responde preguntas con Nova Micro, usando dos herramientas: el catálogo (conteos y listados) y la búsqueda vectorial (descripciones).

Detalles de despliegue en [`docs/deployment.md`](docs/deployment.md).

## Inicio rápido

```bash
cd knowledge-engine
chmod +x deploy.sh
./deploy.sh
```

Antes de ejecutar, revisa [los requisitos](docs/deployment.md#requisitos) y reemplaza los placeholders (`<ACCOUNT_ID>`, `<TU_USUARIO>`) según tu cuenta.

## Seguridad

- No subas credenciales, números de cuenta ni archivos `.env` al repositorio.
- Revisa los READMEs con `gitleaks` o `trufflehog` antes de subirlos a S3.
