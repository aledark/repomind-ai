from datetime import datetime, timezone
import hashlib
import json
import logging
import os

import boto3
from botocore.config import Config

from documentation import build_context, generate_documentation, is_relevant_file
from github_client import BranchAdvanced, GitHubClient, GitHubError


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)


def _readme_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compare(github, repository, base, head):
    if base == head:
        return {"status": "identical", "files": []}
    if not base:
        return None
    try:
        return github.compare_commits(repository, base, head)
    except GitHubError as error:
        # A rewritten history can remove the recorded base commit.
        if error.status_code == 404:
            return None
        raise


def _has_relevant_changes(comparison, *, ignore_readme=False):
    if not comparison or comparison.get("status") not in ("ahead", "identical"):
        return True
    files = comparison.get("files")
    # GitHub's compare endpoint returns at most 300 changed files.
    if files is None or len(files) >= 300:
        return True
    return any(
        is_relevant_file(path) and not (ignore_readme and path == "README.md")
        for item in files
        for path in (item["filename"], item.get("previous_filename", item["filename"]))
    )


def _check_head(github, repository, branch, expected_head):
    if github.get_latest_commit(repository, branch)["sha"] != expected_head:
        raise BranchAdvanced("Branch advanced; synchronization deferred")


def _mark_synced(table, repository_id, head, documentation_sha):
    table.update_item(
        Key={"repository_id": repository_id},
        UpdateExpression=(
            "SET last_processed_commit_sha = :head, documentation_commit_sha = :doc, "
            "last_sync_at = :now, #status = :status "
            "REMOVE pending_source_sha, pending_readme_hash"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":head": head, ":doc": documentation_sha,
            ":now": datetime.now(timezone.utc).isoformat(), ":status": "synced",
        },
    )


def _put_readme(s3, bucket, repository_id, text):
    s3.put_object(
        Bucket=bucket,
        Key=f"repositories/{repository_id}/README.md",
        Body=text.encode("utf-8"),
        ContentType="text/markdown; charset=utf-8",
    )


def process_repository(
    github, table, s3, repository, bucket, *, model_id="amazon.nova-micro-v1:0",
    max_files=20, max_file_bytes=20000, max_context_bytes=100000, max_output_tokens=4096,
):
    repository_id = f"{github.organization}/{repository}"
    state = table.get_item(Key={"repository_id": repository_id}, ConsistentRead=True).get("Item", {})
    branch = github.get_repository(repository)["default_branch"]
    commit = github.get_latest_commit(repository, branch)
    head = commit["sha"]
    pending_source = state.get("pending_source_sha")
    pending_hash = state.get("pending_readme_hash")
    if not pending_hash and state.get("last_sync_at") and head == state.get("last_processed_commit_sha"):
        if state.get("status") != "synced":
            _mark_synced(table, repository_id, head, state.get("documentation_commit_sha", ""))
        return "skipped"

    readme = github.get_readme(repository, head)
    current_text = readme["content"] if readme else ""
    recovering = bool(pending_source and readme and _readme_hash(current_text) == pending_hash)
    comparison = _compare(
        github, repository, pending_source if recovering else state.get("last_processed_commit_sha"), head
    )
    documentation_sha = state.get("documentation_commit_sha", "")

    if recovering:
        _check_head(github, repository, branch, head)
        _put_readme(s3, bucket, repository_id, current_text)
        _check_head(github, repository, branch, head)
        if not _has_relevant_changes(comparison, ignore_readme=True):
            # Hash + parent + single-file change identify our exact pending output,
            # without trusting an author or commit message supplied by GitHub users.
            if ([parent["sha"] for parent in commit.get("parents", [])] == [pending_source]
                    and [item["filename"] for item in commit.get("files", [])] == ["README.md"]):
                documentation_sha = head
            _mark_synced(table, repository_id, head, documentation_sha)
            return "recovered"
        # A human changed code after publication. Recover the mirror first, then
        # generate from the new snapshot; leave the checkpoint intact on failure.

    elif state.get("last_sync_at") and not pending_hash and not _has_relevant_changes(comparison):
        _check_head(github, repository, branch, head)
        _mark_synced(table, repository_id, head, documentation_sha)
        return "skipped"

    context = build_context(
        github, repository, head, current_text, comparison,
        max_files=max_files, max_file_bytes=max_file_bytes, max_context_bytes=max_context_bytes,
    )
    text = generate_documentation(
        context, model_id=model_id, max_output_tokens=max_output_tokens,
        max_context_bytes=max_context_bytes,
    )
    # Checkpoint before any GitHub side effect: also covers a lost PUT response,
    # a Lambda interruption, or DynamoDB failing after the GitHub update.
    table.update_item(
        Key={"repository_id": repository_id},
        UpdateExpression="SET #status = :status, pending_source_sha = :source, pending_readme_hash = :hash",
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={":status": "pending_sync", ":source": head, ":hash": _readme_hash(text)},
    )
    if text != current_text or readme is None:
        head = github.update_readme(
            repository, branch, head, text, blob_sha=readme["sha"] if readme else None,
        )
        documentation_sha = head
    _check_head(github, repository, branch, head)
    _put_readme(s3, bucket, repository_id, text)
    _check_head(github, repository, branch, head)
    _mark_synced(table, repository_id, head, documentation_sha)
    return "synced"


def lambda_handler(event, context):
    """Process only configured repositories for both manual and scheduled events."""
    try:
        organization = os.environ["GITHUB_ORGANIZATION"]
        repositories = json.loads(os.environ["GITHUB_REPOSITORIES"])
        limits = {
            key: int(os.environ[key.upper()])
            for key in ("max_files", "max_file_bytes", "max_context_bytes", "max_output_tokens")
        }
        config = Config(connect_timeout=5, read_timeout=15, retries={"max_attempts": 1, "mode": "standard"})
        secrets = boto3.client("secretsmanager", config=config)
        secret = json.loads(secrets.get_secret_value(SecretId=os.environ["GITHUB_SECRET_NAME"])["SecretString"])
        token = secret["GITHUB_TOKEN"]
        if not isinstance(token, str) or not token:
            raise ValueError("Invalid GitHub secret")
        github = GitHubClient(token, organization, repositories, os.environ["ENGINE_REPOSITORY"])
        table = boto3.resource("dynamodb", config=config).Table(os.environ["REPOSITORIES_TABLE"])
        s3 = boto3.client("s3", config=config)
        bucket = os.environ["DOCUMENTATION_BUCKET"]
        model_id = os.environ["BEDROCK_MODEL_ID"]
    except Exception as error:
        LOGGER.error("Initialization failed (%s)", type(error).__name__)
        raise RuntimeError("Documentation Engine initialization failed") from None

    results = []
    for repository in repositories:
        repository_id = f"{organization}/{repository}"
        try:
            status = process_repository(github, table, s3, repository, bucket, model_id=model_id, **limits)
        except Exception as error:
            status = "deferred" if isinstance(error, BranchAdvanced) else "error"
            LOGGER.warning("Repository %s: %s (%s)", repository_id, status, type(error).__name__)
            try:
                table.update_item(
                    Key={"repository_id": repository_id},
                    UpdateExpression="SET #status = :status",
                    ExpressionAttributeNames={"#status": "status"},
                    ExpressionAttributeValues={":status": status},
                )
            except Exception as state_error:
                LOGGER.error("Could not record status for %s (%s)", repository_id, type(state_error).__name__)
        LOGGER.info("Repository %s: %s", repository_id, status)
        results.append({"repository_id": repository_id, "status": status})
    return {"repositories": results}
