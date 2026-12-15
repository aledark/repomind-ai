# RepoMind Documentation Engine

Automatically maintain root `README.md` files in explicitly configured GitHub
repositories using Amazon Bedrock. The same Markdown is mirrored to private S3,
with synchronization checkpoints in DynamoDB.

**Status:** deployed in `us-east-1` with the scheduler disabled. Initial README
generation, GitHub/S3 content equality, DynamoDB state, and an unchanged repeat
were validated live for both configured repositories. A user code change in
`order-service` also updated its README, followed by a successful no-change repeat.
This project implements Documentation Engine;
the sample payment/order services are documentation inputs and are never run here.
The deployed configuration now targets an existing, externally managed bucket.
README publication to this new destination remains pending a relevant repository
change and a subsequent Lambda invocation.

## Architecture

```mermaid
flowchart LR
    Schedule[EventBridge Scheduler] --> Processor[Lambda Documentation Engine]
    Manual[Manual invocation] --> Processor
    Secret[Secrets Manager] -->|GitHub PAT| Processor
    Processor <-->|Commits and README| GitHub[GitHub REST API]
    Processor <-->|Bounded context and Markdown| Bedrock[Bedrock Converse]
    Processor <-->|Synchronization state| State[DynamoDB]
    Processor -->|README.md| Bucket[Private versioned S3]
    Processor --> Logs[CloudWatch Logs]
    Bucket -->|Object events| Events[Default EventBridge bus]
```

One Python 3.12 Lambda processes repositories sequentially: 512 MB, 300-second
timeout, account unreserved concurrency, no VPC, and seven-day log retention. DynamoDB uses
on-demand billing. The S3 bucket and GitHub secret are imported, not created by the
stack. The bucket owner manages SSE-S3, versioning, public access blocking,
HTTPS-only access, and EventBridge notifications.

## Prerequisites

- Python 3.12, Node.js 22, and AWS CDK CLI >= 2.1149.0.
- For deployment/demo: AWS CLI v2 and an authenticated AWS profile with permissions
  to deploy the CDK stack, pass its roles, and inspect/invoke its resources.
- Access to the configured Bedrock Converse model in the selected region.
- An existing S3 bucket in the same account and region, configured with SSE-S3,
  versioning, public access blocking, HTTPS-only access, and EventBridge events.
  This stack references the bucket without changing its configuration or policy.
- A GitHub organization and explicit repository list. The fine-grained PAT must
  cover those repositories with Contents read/write and Metadata read-only; branch
  rules must allow the README update.
- Manually create the Secrets Manager secret `repomind/github` in the selected
  region as JSON with a `GITHUB_TOKEN` key. Enter its value directly in Secrets
  Manager, never in this repository, commands, logs, or environment variables.

Deployment access does not automatically grant manual invocation or inspection.
The operator needs `lambda:InvokeFunction` on the deployed function and read
permissions for any resources inspected during the demonstration.

## Local setup

Run from the project root. The commands below use PowerShell and CDK CLI 2.1150.0.
Dependencies are pinned in `requirements.txt`: AWS CDK v2/constructs for infrastructure
and Boto3 for AWS APIs. GitHub HTTP and tests use the Python standard library.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$documentationBucket = "YOUR_DOCUMENTATION_BUCKET" # Replace locally with your existing bucket.
npx --yes aws-cdk@2.1150.0 synth --no-lookups --quiet -c "documentation_bucket_name=$documentationBucket"
```

An installed compatible `cdk` CLI can replace `npx --yes aws-cdk@2.1150.0`.
On other operating systems, create the environment with `python3.12 -m venv .venv`
and activate it with `source .venv/bin/activate`. Synthesis writes local artifacts
to ignored `cdk.out/`; it does not deploy resources or invoke Bedrock.

## Configuration

Configure non-sensitive values in `cdk.json` or override them with CDK context:

```powershell
npx --yes aws-cdk@2.1150.0 synth --no-lookups -c "documentation_bucket_name=$documentationBucket" -c organization=YOUR_ORGANIZATION -c repositories=payment-service,order-service
```

| Context key | Default | Purpose |
| --- | --- | --- |
| `organization` | `repomind-ai-lab` | Organization containing the configured repositories. |
| `repositories` | `["payment-service", "order-service"]` | Explicit list; CLI overrides use comma-separated names. |
| `engine_repository` | `repomind-ai` | Repository excluded from processing; set to its actual name. |
| `secret_name` | `repomind/github` | Existing secret in the deployment region. |
| `documentation_bucket_name` | `YOUR_DOCUMENTATION_BUCKET` | Required override: existing destination bucket in the same account and region. |
| `model_id` | `amazon.nova-micro-v1:0` | Converse model; IAM is scoped to this model. |
| `region` | `us-east-1` | AWS deployment region. |
| `schedule_expression` | `cron(0 8 * * ? *)` | Daily at 08:00 in the configured time zone. |
| `schedule_timezone` | `America/Bogota` | Scheduler time zone. |
| `schedule_enabled` | `false` | Keep disabled during development and the manual demo. |
| `max_files` | `20` | Maximum selected paths and source file reads. |
| `max_file_bytes` | `20000` | Maximum bytes per source file; larger files are skipped. |
| `max_context_bytes` | `100000` | Combined system prompt and serialized repository context. |
| `max_output_tokens` | `4096` | Maximum generated tokens; incomplete output is rejected. |

Keep the real bucket name out of versioned files. Set `$documentationBucket` locally
and pass `-c "documentation_bucket_name=$documentationBucket"` on each synth, diff,
deploy, or destroy command. Synthesis rejects the example marker, a missing value,
or an empty value. CLI context overrides are not saved; repeat any other `-c`
overrides on subsequent commands as well. Lambda receives non-sensitive
configuration through environment variables and retrieves the PAT at runtime.
Region comes from the CDK environment. There is one stack, `RepoMindDocumentation`;
the DynamoDB table and daily schedule have fixed names, so use one installation
per account/region.

Context and file sizes use UTF-8 bytes. Changed files are prioritized, followed by manifests and
other supported source/configuration text. Sensitive paths, credential patterns,
binary content, symlinks, build artifacts, and downloaded dependencies are excluded.
Reads use a fixed commit SHA so the context represents one repository snapshot.

Bedrock uses Converse with temperature 0.1. Incomplete, empty, credential-bearing,
or whole-document code-fenced responses are rejected. The independent generation
instructions are in `src/prompt.txt`.

## Local tests

```powershell
python -m unittest discover -s tests -v
```

Tests mock GitHub HTTPS and Bedrock Converse; they do not contact remote services.

The Lambda runtime includes Boto3; the asset contains only files from `src/`.

## Authorized deployment

Bootstrap, deployment, Lambda invocations, and remote repository writes require
explicit authorization and can incur AWS charges. These commands are instructions;
local synthesis and unit tests do not execute deployment or live invocations.

After setting the real organization and repositories in `cdk.json`, select your
AWS profile and verify the intended account. Bootstrap only if that account/region
does not already have a compatible CDK bootstrap stack.

```powershell
$env:AWS_PROFILE = "YOUR_AWS_PROFILE"
$region = "us-east-1" # Match cdk.json.
$documentationBucket = "YOUR_DOCUMENTATION_BUCKET" # Replace with the existing bucket.
aws sts get-caller-identity
# Only if bootstrap is needed and separately authorized:
npx --yes aws-cdk@2.1150.0 bootstrap "aws://YOUR_ACCOUNT_ID/$region"
npx --yes aws-cdk@2.1150.0 deploy RepoMindDocumentation -c "documentation_bucket_name=$documentationBucket" -c schedule_enabled=false
```

Keep the scheduler disabled until the manual demonstration succeeds. To enable it,
redeploy with `-c schedule_enabled=true`; use `false` to disable it again. To change
the time, edit `schedule_expression`/`schedule_timezone` and redeploy. Deployment
requires normal CDK IAM-change approval; no PAT value is passed to CDK.

Changing `documentation_bucket_name` updates Lambda's destination, scoped write
permissions, and bucket outputs. The previously stack-created bucket is retained
when this update is deployed. Existing README objects are not copied and DynamoDB
checkpoints are preserved. To populate the new bucket, make a relevant change in
each repository and invoke Lambda manually; a push alone does not trigger it.
Unchanged repositories remain skipped. The scheduler stays disabled.

## Synchronization

Manual and scheduled invocations process the same explicit repository list; event
payloads cannot add repositories. The PAT is retrieved from Secrets Manager once
per invocation. Each repository is isolated so an error does not stop the next one.
Results report `synced`, `skipped`, `recovered`, `deferred`, or `error` per repository.

The engine compares the current branch head with DynamoDB. Unchanged snapshots
and complete comparisons containing only excluded files skip Bedrock. Human README
edits remain relevant regardless of commit author or message. An unchanged generated
README is mirrored to S3 without a GitHub commit.

Before publishing, DynamoDB stores `pending_source_sha` and `pending_readme_hash`.
The README update checks the branch head and existing README blob SHA. The returned
commit parent and subsequent head checks detect concurrent changes. An advanced
branch defers synchronization rather than recording the stale snapshot as synced.

S3 receives the exact UTF-8 README published to GitHub. Only after S3 succeeds and
the head is rechecked does DynamoDB record `status=synced`, `last_sync_at`, and
`last_processed_commit_sha` (the synchronized head, including an automated README
commit when created). `documentation_commit_sha` tracks the last confirmed engine
documentation commit. Using the synchronized head as the next comparison baseline
prevents automation loops without ignoring human changes.

If publication succeeds but S3 or the final state write fails, the next invocation
recognizes the expected README by its hash and retries the mirror without regenerating
it. A lost GitHub response is recoverable in the same way. New human code is still
processed, and a human-modified README becomes input to a new generation. Pending
fields are removed only after successful synchronization.

## Authorized demonstration

The following steps contact AWS and can update the configured GitHub repositories.
Run them only with deployment/cost/repository-write authorization. No service code
needs to be executed. Keep repository edits paused while comparing snapshots.

### 1. Resolve stack outputs and invoke manually

```powershell
$region = "us-east-1" # Match the deployed region.
$organization = "YOUR_ORGANIZATION"
$repository = "payment-service"
$outputs = aws cloudformation describe-stacks --stack-name RepoMindDocumentation --region $region --query "Stacks[0].Outputs" --output json | ConvertFrom-Json
$functionName = ($outputs | Where-Object OutputKey -eq "ProcessorFunctionName").OutputValue
$bucketName = ($outputs | Where-Object OutputKey -eq "DocumentationBucketName").OutputValue
aws lambda invoke --function-name $functionName --region $region --invocation-type RequestResponse --cli-binary-format raw-in-base64-out --payload '{}' --cli-read-timeout 310 "cdk.out/demo-result.json"
Get-Content -LiteralPath "cdk.out/demo-result.json"
```

The CLI HTTP status alone does not prove success: inspect the response payload and
any `FunctionError`. Initial synchronization should report `synced` per repository.
GitHub receives `docs(repomind): automated README update` only if Markdown changed.

### 2. Verify state and identical Markdown

```powershell
aws dynamodb get-item --table-name repomind-repositories --key "repository_id={S=$organization/$repository}" --consistent-read --region $region
aws s3 cp "s3://$bucketName/repositories/$organization/$repository/README.md" "cdk.out/README.s3.md" --region $region
$logGroup = aws lambda get-function-configuration --function-name $functionName --region $region --query "LoggingConfig.LogGroup" --output text
aws logs tail $logGroup --since 10m --region $region
```

Check `status=synced`, `last_processed_commit_sha`, `documentation_commit_sha`, and
`last_sync_at`; pending fields should be absent. From the authenticated GitHub web
UI, download the raw root README at `last_processed_commit_sha` and save it unchanged
as `cdk.out/README.github.md`. Compare its bytes with the S3 copy:

```powershell
(Get-FileHash "cdk.out/README.github.md" -Algorithm SHA256).Hash -eq (Get-FileHash "cdk.out/README.s3.md" -Algorithm SHA256).Hash
```

The result must be `True`. Repeat for `order-service` by changing `$repository`.

### 3. Repeat without changes, then demonstrate an update

Repeat the Lambda invocation from step 1 without editing either repository. Results
should be `skipped`, with no new documentation commit. In an isolated demonstration
window, the Bedrock `Invocations` metric for the selected model should not increase;
unit tests separately assert that generation is not called for unchanged snapshots.

With repository-write authorization, make a small user-visible code/configuration
change in one sample repository through the GitHub UI. Invoke Lambda again, inspect
the README against the new code, and repeat the GitHub/S3/state checks. A changed
generated README creates one documentation commit; identical output creates none.
Invoke once more to confirm `skipped` and absence of an automation loop.

Recovery from S3 failure, lost GitHub responses, and state-write failure is exercised
by local mocks. A live failure-injection experiment needs separate authorization;
it is not necessary to run the normal demonstration.

### Verified demonstration

Live validation in `us-east-1` on 2026-12-13:

| Invocation | payment-service | order-service |
| --- | --- | --- |
| Initial generation | `synced` | `synced` |
| No changes | `skipped` | `skipped` |
| User added shipment tracking | `skipped` | `synced` |
| Final no-change repeat | `skipped` | `skipped` |

The user added shipment tracking; the automated README update documented
`GET` and `PATCH /orders/{order_id}/tracking`. GitHub README blob hashes matched
the S3 bytes for both repositories, and DynamoDB had no pending checkpoints.
Bedrock recorded three model invocations: two initial generations and one update.
The scheduler remains disabled; phase acceptance results are in
`TASKS.md`.

## S3 handoff to Knowledge Engine

| Output | Use |
| --- | --- |
| `DocumentationBucketName` | Read the mirrored Markdown objects. |
| `DocumentationBucketArn` | Scope the consuming component's IAM permissions. |
| `ProcessorFunctionName` | Invoke and inspect the Documentation Engine. |
| `ScheduleArn` | Identify the daily schedule. |

Object key: `repositories/{organization}/{repository}/README.md`. Each update
overwrites the current object and creates an S3 version when bucket versioning is
enabled. Content type is `text/markdown; charset=utf-8`. The bucket owner must enable
EventBridge notifications to publish to the default bus in the same account/region.
A consumer can match `source=aws.s3`,
`detail-type=Object Created`, and `detail.bucket.name` equal to the bucket output,
then filter `detail.object.key` by the `repositories/` prefix and `/README.md` suffix.

The consuming team owns event rules, read permissions, indexing, and vectorization.
No consumer rule, Knowledge Base, vector store, or Query Engine is created here.

## Troubleshooting

| Result/symptom | Check |
| --- | --- |
| `deferred` | Branch changed during processing. Retry once edits have settled. |
| `error` with `GitHubError` | PAT scope, repository names, GitHub limits, and branch write rules. |
| `error` with `ClientError` | AWS IAM, model availability, region, bucket/table, and existing secret. |
| Initialization failure | Required configuration and the secret's JSON `GITHUB_TOKEN` key. |
| Incomplete generation or oversized input | Context/output limits and repository size; truncated trees are rejected. |

Logs include repository/status and exception class, not exception bodies or source
content. Per-repository failures are reported in the payload; retry manually or on
the next daily execution. Two repositories share the 300-second Lambda budget;
keep the explicit list and context small for this MVP.

## Authorized resource cleanup

Capture bucket name/ARN and function name before destroying the stack. Disable the
schedule and wait for any running invocation to finish. With explicit removal
authorization, destroy only the Documentation Engine stack:

```powershell
npx --yes aws-cdk@2.1150.0 deploy RepoMindDocumentation -c "documentation_bucket_name=$documentationBucket" -c schedule_enabled=false
npx --yes aws-cdk@2.1150.0 destroy RepoMindDocumentation -c "documentation_bucket_name=$documentationBucket"
```

Lambda, its IAM roles, Scheduler, and the log group are removed. The
`repomind-repositories` table uses **RETAIN** and continues to exist after stack
removal. The imported destination bucket is externally managed and is not deleted.
The previously stack-created bucket also remains retained after the bucket switch.
Any table or bucket cleanup requires separate authorization and coordination with
its owner and Knowledge Engine, including preservation of shared data and handling
of **all object versions and delete markers**.

The imported GitHub secret is not deleted. CDK bootstrap resources are separate and
may be shared; they are not removed by this stack's destroy command. GitHub README
commits remain in the test repositories. Retained resources can continue to incur
storage costs, and the fixed table name must be resolved before a fresh installation.

## Project structure

```text
app.py                       CDK entry point
cdk.json                     Non-sensitive context defaults
infrastructure/stack.py      Single AWS stack
src/handler.py               Sequential synchronization and checkpoints
src/github_client.py         Minimal GitHub REST operations
src/documentation.py         Context selection and Converse generation
src/prompt.txt               Independent generation instructions
tests/test_documentation.py  HTTP/context/model unit tests
tests/test_handler.py        Synchronization and recovery unit tests
AGENTS.md / TASKS.md          Development rules and phase acceptance evidence
```
