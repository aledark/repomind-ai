#!/usr/bin/env bash
set -euo pipefail

REGION="us-east-1"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)

DOCS_BUCKET="repomind-docs-${ACCOUNT}"
VECTOR_BUCKET="repomind-vectors-${ACCOUNT}"
VECTOR_INDEX="readmes"
ROLE_NAME="kb-proyectos-lambda-role"
INGEST_FN="kb-proyectos-ingest"
AGENTE_FN="kb-proyectos-agente"
RULE_NAME="kb-proyectos-s3-object-created"
EMBED_MODEL="amazon.titan-embed-text-v2:0"
CHAT_MODEL="us.amazon.nova-micro-v1:0"
DIMS=1024

cd "$(dirname "$0")"
echo "Cuenta: $ACCOUNT | Región: $REGION"

# ---------------------------------------------------------------
# 1. Bucket de documentación con notificaciones a EventBridge
# ---------------------------------------------------------------
if ! aws s3api head-bucket --bucket "$DOCS_BUCKET" 2>/dev/null; then
  aws s3api create-bucket --bucket "$DOCS_BUCKET" --region "$REGION"
fi
aws s3api put-public-access-block --bucket "$DOCS_BUCKET" \
  --public-access-block-configuration "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
aws s3api put-bucket-notification-configuration --bucket "$DOCS_BUCKET" \
  --notification-configuration '{"EventBridgeConfiguration":{}}'
echo "✔ Bucket de documentos: $DOCS_BUCKET"

# ---------------------------------------------------------------
# 2. Bucket de vectores + índice (S3 Vectors)
# ---------------------------------------------------------------
aws s3vectors get-vector-bucket --vector-bucket-name "$VECTOR_BUCKET" --region "$REGION" >/dev/null 2>&1 \
  || aws s3vectors create-vector-bucket --vector-bucket-name "$VECTOR_BUCKET" --region "$REGION"

aws s3vectors get-index --vector-bucket-name "$VECTOR_BUCKET" --index-name "$VECTOR_INDEX" \
  --region "$REGION" >/dev/null 2>&1 \
  || aws s3vectors create-index \
       --vector-bucket-name "$VECTOR_BUCKET" \
       --index-name "$VECTOR_INDEX" \
       --data-type float32 \
       --dimension "$DIMS" \
       --distance-metric cosine \
       --metadata-configuration '{"nonFilterableMetadataKeys":["text"]}' \
       --region "$REGION"
echo "✔ Índice S3 Vectors: $VECTOR_BUCKET/$VECTOR_INDEX"

# ---------------------------------------------------------------
# 3. Rol IAM con mínimo privilegio
# ---------------------------------------------------------------
cat > /tmp/kb-trust.json <<'EOF'
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}
EOF

if ! aws iam get-role --role-name "$ROLE_NAME" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE_NAME" --assume-role-policy-document file:///tmp/kb-trust.json >/dev/null
  aws iam attach-role-policy --role-name "$ROLE_NAME" \
    --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
fi

cat > /tmp/kb-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:ListBucket"],
      "Resource": ["arn:aws:s3:::${DOCS_BUCKET}", "arn:aws:s3:::${DOCS_BUCKET}/*"]
    },
    {
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel"],
      "Resource": [
        "arn:aws:bedrock:*::foundation-model/*",
        "arn:aws:bedrock:*:${ACCOUNT}:inference-profile/*"
      ]
    },
    {
      "Effect": "Allow",
      "Action": ["s3vectors:PutVectors", "s3vectors:QueryVectors", "s3vectors:DeleteVectors", "s3vectors:GetVectors"],
      "Resource": "arn:aws:s3vectors:${REGION}:${ACCOUNT}:bucket/${VECTOR_BUCKET}/index/${VECTOR_INDEX}"
    }
  ]
}
EOF
aws iam put-role-policy --role-name "$ROLE_NAME" --policy-name kb-proyectos-acceso \
  --policy-document file:///tmp/kb-policy.json
ROLE_ARN=$(aws iam get-role --role-name "$ROLE_NAME" --query Role.Arn --output text)
echo "✔ Rol: $ROLE_ARN"
echo "  Esperando propagación de IAM..."; sleep 15

# ---------------------------------------------------------------
# 4. Empaquetar y desplegar las Lambdas
# ---------------------------------------------------------------
(cd ingest && rm -f ../ingest.zip && zip -q -r ../ingest.zip .)
(cd agente && rm -f ../agente.zip && zip -q -r ../agente.zip .)

if aws lambda get-function --function-name "$INGEST_FN" --region "$REGION" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$INGEST_FN" --zip-file fileb://ingest.zip --region "$REGION" >/dev/null
else
  aws lambda create-function --function-name "$INGEST_FN" --region "$REGION" \
    --runtime python3.12 --role "$ROLE_ARN" --handler handler.lambda_handler \
    --zip-file fileb://ingest.zip --timeout 900 --memory-size 1024 \
    --environment "Variables={DOCS_BUCKET=$DOCS_BUCKET,VECTOR_BUCKET=$VECTOR_BUCKET,VECTOR_INDEX=$VECTOR_INDEX,EMBED_MODEL=$EMBED_MODEL,EXTRACT_MODEL=$CHAT_MODEL}" >/dev/null
fi
aws lambda wait function-updated --function-name "$INGEST_FN" --region "$REGION"

if aws lambda get-function --function-name "$AGENTE_FN" --region "$REGION" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$AGENTE_FN" --zip-file fileb://agente.zip --region "$REGION" >/dev/null
else
  aws lambda create-function --function-name "$AGENTE_FN" --region "$REGION" \
    --runtime python3.12 --role "$ROLE_ARN" --handler handler.lambda_handler \
    --zip-file fileb://agente.zip --timeout 120 --memory-size 512 \
    --environment "Variables={DOCS_BUCKET=$DOCS_BUCKET,VECTOR_BUCKET=$VECTOR_BUCKET,VECTOR_INDEX=$VECTOR_INDEX,EMBED_MODEL=$EMBED_MODEL,CHAT_MODEL=$CHAT_MODEL}" >/dev/null
fi
aws lambda wait function-updated --function-name "$AGENTE_FN" --region "$REGION"
echo "✔ Lambdas desplegadas"

INGEST_ARN=$(aws lambda get-function --function-name "$INGEST_FN" --region "$REGION" --query Configuration.FunctionArn --output text)

# ---------------------------------------------------------------
# 5. Regla de EventBridge: Object Created en el bucket de docs
# ---------------------------------------------------------------
PATRON=$(cat <<EOF
{"source":["aws.s3"],"detail-type":["Object Created"],"detail":{"bucket":{"name":["${DOCS_BUCKET}"]}}}
EOF
)
aws events put-rule --name "$RULE_NAME" --region "$REGION" --event-pattern "$PATRON" >/dev/null
aws events put-targets --rule "$RULE_NAME" --region "$REGION" \
  --targets "Id=ingest,Arn=${INGEST_ARN}" >/dev/null

aws lambda add-permission --function-name "$INGEST_FN" --region "$REGION" \
  --statement-id eventbridge-s3-created --action lambda:InvokeFunction \
  --principal events.amazonaws.com \
  --source-arn "arn:aws:events:${REGION}:${ACCOUNT}:rule/${RULE_NAME}" >/dev/null 2>&1 || true
echo "✔ EventBridge conectado a la Lambda de ingesta"

echo ""
echo "Despliegue listo. Siguiente paso: sube tus READMEs con:"
echo "  aws s3 sync ./readmes s3://${DOCS_BUCKET}/proyectos/"
