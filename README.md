# repomind-ai

Herramientas de IA para la documentación y el conocimiento de los proyectos de trabajo.

## Componentes

| Ruta | Descripción |
|---|---|
| `documentation-engine/` | Automatización de documentación de proyectos. |
| `knowledge-engine/` | Ingesta de READMEs y agente que responde preguntas sobre los proyectos (AWS). |
| `app.py` · `requirements.txt` | Interfaz de chat local (Streamlit) para preguntarle al agente. |
| `docs/` | Documentación de despliegue y diagrama de arquitectura. |

## Arquitectura

![Arquitectura](docs/architecture.png)

- **Flujo 1, documentación:** EventBridge programa una Lambda que lee DynamoDB y S3, genera el README con Nova Micro, lo publica en GitHub y guarda una copia en S3.
- **Flujo 2, base de conocimiento:** un README que llega a S3 dispara la Lambda de ingesta, que genera embeddings con Titan V2 y los guarda en S3 Vectors. Nova Micro también extrae un catálogo por proyecto.
- **Flujo 3, consulta:** el agente responde preguntas en lenguaje natural usando búsqueda vectorial y el catálogo.

Detalles de cada componente en [`knowledge-engine/README.md`](knowledge-engine/README.md) y de despliegue en [`docs/deployment.md`](docs/deployment.md).

## Inicio rápido

### 1. Desplegar la infraestructura (AWS)

```bash
cd knowledge-engine
chmod +x deploy.sh
./deploy.sh
```

Requisitos y pasos completos en [`docs/deployment.md`](docs/deployment.md).

### 2. Abrir la interfaz de consulta

Desde la raíz del repo:

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (PowerShell)
# source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
streamlit run app.py
```

Se abre en `http://localhost:8501`. Necesitas credenciales de AWS configuradas con permiso `lambda:InvokeFunction` sobre `kb-proyectos-agente`. Si usas un perfil, define `AWS_PROFILE` antes de ejecutar.

## Cómo usar la interfaz

1. Abre la interfaz con `streamlit run app.py` (desde la raíz del repo).
2. Escribe tu pregunta en la caja de texto inferior, o haz clic en un ejemplo de la barra lateral.
3. Espera unos segundos mientras el agente consulta la documentación. Verás un mensaje de carga.
4. Para empezar de cero, usa **Limpiar conversación** en la barra lateral.

### Tipos de preguntas que puedes hacer

| Tipo | Ejemplo |
|---|---|
| Qué hace un proyecto | "¿Qué hace el proyecto de pagos?" |
| Tecnologías | "¿Qué tecnologías usa el proyecto de pedidos?" |
| Arquitectura o funcionamiento | "¿Cómo se comunican los microservicios de pagos y pedidos?" |
| Listados | "¿Qué proyectos usan Lambda?" |
| Conteos | "¿Cuántos proyectos tienen un modelo de ML?" |
| Preguntas combinadas | "¿Qué proyectos de NLP usan Python y qué problema resuelven?" |

El agente solo responde con base en los READMEs cargados. Si la información no está en la documentación, te lo dirá en lugar de inventar una respuesta.

### Consultar desde la terminal (sin interfaz)

```bash
aws lambda invoke --function-name kb-proyectos-agente --region us-east-1 \
  --cli-binary-format raw-in-base64-out \
  --payload '{"pregunta":"¿Qué proyectos usan Lambda?"}' respuesta.json
cat respuesta.json
```

## Solución de problemas

| Problema | Causa probable | Solución |
|---|---|---|
| `python` no se reconoce | Python no está en el PATH | Reinstala Python y marca "Add Python to PATH". Cierra y abre la terminal. |
| `No module named streamlit` | El entorno virtual no está activo | Ejecuta `.venv\Scripts\activate` (Windows) o `source .venv/bin/activate` (macOS/Linux) y vuelve a instalar. |
| `Unable to locate credentials` | AWS CLI no está configurada | Ejecuta `aws configure` o `aws sso login`. |
| `AccessDeniedException` al preguntar | Falta `lambda:InvokeFunction` | Pide a quien administra la cuenta que agregue el permiso sobre `kb-proyectos-agente`. |
| `ResourceNotFoundException` | La Lambda no está desplegada en esa región | Ejecuta `deploy.sh` y revisa que la región sea `us-east-1`. |
| La respuesta dice que no encuentra información | La documentación aún no se ha cargado o no se procesó | Revisa los logs con `aws logs tail /aws/lambda/kb-proyectos-ingest --since 10m --region us-east-1`. |
| La respuesta tarda mucho o da timeout | El agente o Bedrock están lentos | Vuelve a intentarlo. Si pasa siempre, revisa los logs de `kb-proyectos-agente`. |

## Seguridad

- No subas credenciales, números de cuenta ni archivos `.env` al repositorio.
- Usa `<ACCOUNT_ID>` como placeholder en cualquier documentación.
- Revisa los READMEs con `gitleaks` o `trufflehog` antes de subirlos a S3.
