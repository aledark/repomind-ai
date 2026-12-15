# Despliegue

## Requisitos

- AWS CLI v2 actualizada (`aws --version`) con S3 Vectors disponible.
- Credenciales configuradas (`aws configure` o perfil SSO) con permisos para crear S3, S3 Vectors, IAM, Lambda, EventBridge y CloudWatch Logs.
- `zip` instalado.
- Acceso a los modelos en la consola de Bedrock (Model access), región `us-east-1`:
  - Amazon Titan Text Embeddings V2
  - Amazon Nova Micro

## Placeholders

| Placeholder | Dónde se usa | Ejemplo |
|---|---|---|
| `<ACCOUNT_ID>` | Nombres de bucket y permisos de la Function URL | `123456789012` |
| `<TU_USUARIO>` | Permiso de la Function URL | `mi-usuario` |

`deploy.sh` obtiene el número de cuenta automáticamente, así que no necesita reemplazos. Si necesitas el valor para otros comandos, obténlo así:

```bash
aws sts get-caller-identity --query Account --output text
```

## Recursos que crea el script

| Recurso | Nombre |
|---|---|
| Bucket de documentos | `repomind-docs-<ACCOUNT_ID>` |
| Bucket de vectores | `repomind-vectors-<ACCOUNT_ID>` |
| Índice S3 Vectors | `readmes` (1024 dimensiones, coseno) |
| Rol IAM | `kb-proyectos-lambda-role` |
| Lambda de ingesta | `kb-proyectos-ingest` |
| Lambda del agente | `kb-proyectos-agente` |
| Regla EventBridge | `kb-proyectos-s3-object-created` |

## Pasos

1. Ejecutar el despliegue (es seguro repetirlo):
   ```bash
   cd knowledge-engine
   ./deploy.sh
   ```
2. Cargar la documentación. Cada archivo dispara la ingesta:
   ```bash
   aws s3 sync ./readmes s3://repomind-docs-<ACCOUNT_ID>/proyectos/
   ```
   La estructura esperada es `proyectos/<nombre-repo>/README.md`. El nombre de la carpeta es el nombre del proyecto en el agente.
3. Revisar la ingesta:
   ```bash
   aws logs tail /aws/lambda/kb-proyectos-ingest --follow --region us-east-1
   aws s3 ls s3://repomind-docs-<ACCOUNT_ID>/catalogo/
   ```
4. Verificar la notificación de S3 a EventBridge:
   ```bash
   aws s3api get-bucket-notification-configuration --bucket repomind-docs-<ACCOUNT_ID>
   ```
   Debe responder `"EventBridgeConfiguration": {}`.
5. Probar el agente:
   ```bash
   aws lambda invoke --function-name kb-proyectos-agente --region us-east-1 \
     --cli-binary-format raw-in-base64-out \
     --payload '{"pregunta":"¿Cuántos proyectos tienen un modelo de ML?"}' \
     respuesta.json && cat respuesta.json
   ```

## Estructura del bucket de documentos

```
repomind-docs-<ACCOUNT_ID>/
├── proyectos/           # creada por ti al subir los READMEs
│   └── <nombre-repo>/README.md
├── catalogo/            # generada por la Lambda de ingesta
└── manifiestos/         # generada por la Lambda de ingesta
```

No subas archivos manualmente a `catalogo/` ni `manifiestos/`.

## Interfaz de consulta (chat local)

La forma más simple de preguntarle al agente es la interfaz de Streamlit en la raíz del repo. Llama a la Lambda con boto3, así que no necesita Function URL ni API Gateway.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (PowerShell)
# source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
streamlit run app.py
```

Requiere credenciales de AWS con `lambda:InvokeFunction` sobre `kb-proyectos-agente`, que ya está incluido en la política de despliegue. Para cambiar los ejemplos de la barra lateral, edita `EJEMPLOS` en `app.py`.

## Exponer el agente como endpoint (opcional, para otras aplicaciones)

```bash
aws lambda create-function-url-config --function-name kb-proyectos-agente \
  --auth-type AWS_IAM --region us-east-1

aws lambda add-permission --function-name kb-proyectos-agente \
  --statement-id invocar-url --action lambda:InvokeFunctionUrl \
  --principal arn:aws:iam::<ACCOUNT_ID>:user/<TU_USUARIO> \
  --function-url-auth-type AWS_IAM --region us-east-1
```

Para llamarlo, usa `awscurl` con el `FunctionUrl` que devolvió el primer comando. Si el handler del agente se llama desde la URL, debe leer `event["body"]` en lugar de `event` directamente.

## Limpieza

Los comandos para borrar todos los recursos están en la sección de limpieza de la documentación del proyecto. Para borrar la regla y las Lambdas, usa `aws events remove-targets`, `aws events delete-rule`, `aws lambda delete-function`; para los buckets, `aws s3 rb --force` y `aws s3vectors delete-vector-bucket` (primero `delete-index`).
