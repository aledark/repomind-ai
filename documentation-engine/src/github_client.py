import base64
import binascii
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


class GitHubError(RuntimeError):
    """A GitHub request failed without exposing its headers or response body."""

    def __init__(self, message, *, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class BranchAdvanced(GitHubError):
    """The snapshot is no longer the branch head; retry in a later invocation."""


class GitHubClient:
    def __init__(self, token, organization, repositories, engine_repository, timeout=15):
        if not token:
            raise ValueError("A GitHub token is required")
        if not isinstance(repositories, (list, tuple)):
            raise ValueError("repositories must be an explicit list")
        names = [organization, engine_repository, *repositories]
        if not repositories or not all(
            isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", name)
            and name not in (".", "..") for name in names
        ):
            raise ValueError("Explicit GitHub organization and repository names are required")
        if engine_repository.lower() in {name.lower() for name in repositories}:
            raise ValueError("The Documentation Engine must not process itself")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._token = token
        self.organization = organization
        self._repositories = {name.lower() for name in repositories}
        self.timeout = timeout

    def _repository_path(self, repository):
        if repository.lower() not in self._repositories:
            raise ValueError("Repository is not configured")
        return f"/repos/{quote(self.organization, safe='')}/{quote(repository, safe='')}"

    def _request(self, path, *, allow_missing=False, payload=None):
        request = Request(
            f"https://api.github.com{path}",
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
            method="PUT" if payload is not None else "GET",
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "RepoMind-Documentation-Engine",
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                # Bound even tree/compare responses before decoding JSON.
                content = response.read(5_000_001)
            if len(content) > 5_000_000:
                raise GitHubError("GitHub response exceeds the size limit")
            data = json.loads(content)
            if not isinstance(data, dict):
                raise GitHubError("Unexpected GitHub response")
            return data
        except HTTPError as error:
            if allow_missing and error.code == 404:
                return None
            raise GitHubError(f"GitHub request failed (HTTP {error.code})", status_code=error.code) from None
        except (URLError, TimeoutError, OSError):
            raise GitHubError("GitHub request failed or timed out") from None
        except (ValueError, UnicodeError):
            raise GitHubError("GitHub returned invalid JSON") from None

    def get_repository(self, repository):
        return self._request(self._repository_path(repository))

    def get_latest_commit(self, repository, ref):
        return self._request(f"{self._repository_path(repository)}/commits/{quote(ref, safe='')}")

    def compare_commits(self, repository, base_sha, head_sha):
        comparison = f"{quote(base_sha, safe='')}...{quote(head_sha, safe='')}"
        return self._request(f"{self._repository_path(repository)}/compare/{comparison}")

    def get_tree(self, repository, commit_sha):
        data = self._request(
            f"{self._repository_path(repository)}/git/trees/{quote(commit_sha, safe='')}?recursive=1"
        )
        if data.get("truncated"):
            raise GitHubError("GitHub returned a truncated tree; refusing incomplete context")
        return data["tree"]

    @staticmethod
    def _decode_file(data, max_bytes):
        if data.get("size", 0) > max_bytes:
            return None
        if data.get("encoding") != "base64":
            raise GitHubError("GitHub file content is not available as base64")
        try:
            content = base64.b64decode("".join(data["content"].split()), validate=True)
        except (KeyError, ValueError, binascii.Error):
            raise GitHubError("GitHub returned invalid file content") from None
        if len(content) > max_bytes:
            return None
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            return None
        if any(ord(char) < 32 and char not in "\t\r\n\f" for char in text):
            return None
        return text

    def get_file(self, repository, path, commit_sha, *, max_bytes=20000):
        query = urlencode({"ref": commit_sha})
        data = self._request(
            f"{self._repository_path(repository)}/contents/{quote(path, safe='/')}?{query}"
        )
        return self._decode_file(data, max_bytes)

    def get_readme(self, repository, commit_sha, *, max_bytes=1_000_000):
        query = urlencode({"ref": commit_sha})
        data = self._request(
            f"{self._repository_path(repository)}/contents/README.md?{query}", allow_missing=True
        )
        if data is None:
            return None
        text = self._decode_file(data, max_bytes)
        if text is None:
            raise GitHubError("README exceeds the size limit or is not UTF-8 text")
        return {"path": data["path"], "sha": data["sha"], "content": text}

    def update_readme(self, repository, branch, expected_head, text, *, blob_sha=None):
        if self.get_latest_commit(repository, branch)["sha"] != expected_head:
            raise BranchAdvanced("Branch advanced before README publication")
        payload = {
            "message": "docs(repomind): automated README update",
            "branch": branch,
            "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        }
        if blob_sha is not None:
            payload["sha"] = blob_sha
        response = self._request(
            f"{self._repository_path(repository)}/contents/README.md", payload=payload
        )
        commit = response["commit"]
        # Contents API also checks the README blob SHA. Detect a concurrent code
        # commit in the narrow interval between the head check and the PUT.
        if [parent["sha"] for parent in commit["parents"]] != [expected_head]:
            raise BranchAdvanced("Branch advanced during README publication")
        return commit["sha"]
