import json
from pathlib import Path, PurePosixPath
import re

import boto3
from botocore.config import Config


PROMPT_PATH = Path(__file__).with_name("prompt.txt")
EXCLUDED_DIRECTORIES = {
    ".git", ".aws", ".ssh", ".venv", "venv", "env", "node_modules", "vendor",
    "site-packages", "__pycache__", "dist", "build", "target", "coverage",
    ".next", ".terraform", "secrets", "credentials",
}
TEXT_EXTENSIONS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".cs",
    ".rb", ".php", ".kt", ".kts", ".swift", ".c", ".h", ".cpp", ".hpp",
    ".sh", ".ps1", ".sql", ".json", ".yaml", ".yml", ".toml", ".ini",
    ".cfg", ".xml", ".properties", ".md", ".rst", ".txt", ".graphql", ".proto",
}
EXCLUDED_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock"}
SENSITIVE_PATH = re.compile(
    r"(^|[._-])(env|secrets?|credentials?|passwords?|tokens?|keystore)([._-]|$)|^id_(rsa|dsa|ecdsa|ed25519)",
    re.IGNORECASE,
)
SENSITIVE_CONTENT = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]*PRIVATE KEY|OPENSSH PRIVATE KEY)-----"
    r"|\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    r"|[\"']?(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|secret[_-]?key|client[_-]?secret)"
    r"[\"']?\s*[:=]\s*[\"'][^\"'\r\n]+[\"']"
    r"|(?m:^[+ -]?[ \t]*[\w.-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)"
    r"[\w.-]*\s*[:=]\s*(?!os\.|process\.|System\.)[A-Za-z0-9/+._=-]{8,}[ \t]*$)"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{16,}"
    r"|\b[a-z][a-z0-9+.-]*://[^/\s:@\"']+:[^/\s@\"']+@",
    re.IGNORECASE,
)


def is_relevant_file(path):
    if not is_safe_text(path):
        return False
    parts = path.replace("\\", "/").split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        return False
    if any(part.lower() in EXCLUDED_DIRECTORIES or SENSITIVE_PATH.search(part) for part in parts):
        return False
    name = parts[-1].lower()
    if name in EXCLUDED_NAMES:
        return False
    return PurePosixPath(name).suffix in TEXT_EXTENSIONS or name in {
        "dockerfile", "makefile", "pipfile", "gemfile", "go.mod",
    }


def is_safe_text(text):
    return not SENSITIVE_CONTENT.search(text) and not any(
        ord(char) < 32 and char not in "\t\r\n\f" for char in text
    )


def _serialize(context):
    return json.dumps(context, ensure_ascii=False, separators=(",", ":"))


def _clip_text(text, max_bytes):
    return text.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")


def build_context(
    github, repository, commit_sha, current_readme="", comparison=None, *,
    max_files=20, max_file_bytes=20000, max_context_bytes=100000,
):
    if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0
           for value in (max_files, max_file_bytes, max_context_bytes)):
        raise ValueError("Context limits must be positive integers")
    available_bytes = max_context_bytes - len(PROMPT_PATH.read_bytes())
    readme = current_readme if is_safe_text(current_readme) else ""
    readme = _clip_text(readme, min(max_file_bytes, max(0, available_bytes // 4)))
    context = {
        "repository": f"{github.organization}/{repository}",
        "current_readme": readme,
        "readme_omitted_or_truncated": readme != current_readme,
        "comparison_status": comparison.get("status", "unknown") if comparison else "initial",
        "files": [],
        "changes": [],
    }

    def fits():
        return len(_serialize(context).encode("utf-8")) <= available_bytes

    if not fits():
        raise ValueError("max_context_bytes is too small for the prompt and repository metadata")

    changes = {
        item["filename"]: item for item in (comparison or {}).get("files", [])
        if is_relevant_file(item["filename"])
    }
    tree = {
        item["path"]: item for item in github.get_tree(repository, commit_sha)
        if item.get("type") == "blob" and item.get("mode") != "120000"
        and is_relevant_file(item["path"])
    }
    paths = sorted(set(changes) | set(tree), key=lambda path: (
        path not in changes,
        PurePosixPath(path).name.lower() not in {
            "pyproject.toml", "requirements.txt", "package.json", "pom.xml", "go.mod",
            "cargo.toml", "dockerfile", "makefile",
        },
        path,
    ))
    selected_files = 0
    files_read = 0
    for path in paths:
        if selected_files >= max_files or files_read >= max_files:
            break
        added = False
        if path in changes:
            change = changes[path]
            summary = {"path": path, "status": change.get("status", "modified")}
            patch = change.get("patch", "")
            previous = change.get("previous_filename")
            if previous and is_relevant_file(previous):
                summary["previous_path"] = previous
            if patch and is_safe_text(patch) and (not previous or is_relevant_file(previous)):
                summary["patch"] = _clip_text(patch, min(max_file_bytes, max(0, available_bytes // 4)))
            context["changes"].append(summary)
            if not fits():
                summary.pop("patch", None)
            if not fits():
                context["changes"].pop()
            else:
                added = True
        entry = tree.get(path)
        if entry and path.lower() != "readme.md" and entry.get("size", 0) <= max_file_bytes:
            files_read += 1
            text = github.get_file(repository, path, commit_sha, max_bytes=max_file_bytes)
            if text is not None and len(text.encode("utf-8")) <= max_file_bytes and is_safe_text(text):
                context["files"].append({"path": path, "content": text})
                if not fits():
                    context["files"].pop()
                else:
                    added = True
        if added:
            selected_files += 1
    return context


def generate_documentation(
    context, *, model_id="amazon.nova-micro-v1:0", max_output_tokens=4096,
    max_context_bytes=100000, bedrock_client=None,
):
    if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int) or max_output_tokens <= 0:
        raise ValueError("max_output_tokens must be a positive integer")
    prompt = PROMPT_PATH.read_text(encoding="utf-8")
    data = _serialize(context)
    if len(prompt.encode("utf-8")) + len(data.encode("utf-8")) > max_context_bytes:
        raise ValueError("Model context exceeds max_context_bytes")
    client = bedrock_client if bedrock_client is not None else boto3.client(
        "bedrock-runtime",
        config=Config(connect_timeout=5, read_timeout=90, retries={"max_attempts": 1, "mode": "standard"}),
    )
    response = client.converse(
        modelId=model_id,
        system=[{"text": prompt}],
        messages=[{"role": "user", "content": [{"text": data}]}],
        inferenceConfig={"temperature": 0.1, "maxTokens": max_output_tokens},
    )
    if response.get("stopReason") != "end_turn":
        raise ValueError("Bedrock did not return a complete document")
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    text = "".join(block.get("text", "") for block in blocks).strip()
    if not text or not is_safe_text(text) or (text.startswith("```") and text.endswith("```")):
        raise ValueError("Bedrock returned empty, sensitive, or wrapped documentation")
    return text + "\n"
