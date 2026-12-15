import base64
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from documentation import build_context, generate_documentation, is_relevant_file
from github_client import BranchAdvanced, GitHubClient, GitHubError


class GitHubClientTests(unittest.TestCase):
    def setUp(self):
        self.github = GitHubClient("unit-test-placeholder", "example-org", ["payment-service"], "repomind-ai")

    @patch("github_client.urlopen")
    def test_read_operations_are_scoped_authenticated_and_pinned(self, urlopen):
        responses = [
            {"default_branch": "feature/docs"},
            {"sha": "head-sha"},
            {"status": "ahead", "files": []},
            {"truncated": False, "tree": [{"path": "app.py", "type": "blob"}]},
            {"path": "README.md", "sha": "blob-sha", "encoding": "base64",
             "content": base64.b64encode(b"# Existing\n").decode(), "size": 11},
            {"encoding": "base64", "content": base64.b64encode(b"print('hello')").decode(), "size": 14},
        ]
        urlopen.return_value.__enter__.return_value.read.side_effect = [
            json.dumps(response).encode() for response in responses
        ]
        self.assertEqual(self.github.get_repository("payment-service")["default_branch"], "feature/docs")
        self.assertEqual(self.github.get_latest_commit("payment-service", "feature/docs")["sha"], "head-sha")
        self.assertEqual(self.github.compare_commits("payment-service", "base", "head-sha")["status"], "ahead")
        self.assertEqual(self.github.get_tree("payment-service", "head-sha")[0]["path"], "app.py")
        self.assertEqual(self.github.get_readme("payment-service", "head-sha")["content"], "# Existing\n")
        self.assertEqual(self.github.get_file("payment-service", "src/my file.py", "head-sha"), "print('hello')")
        urls = [call.args[0].full_url for call in urlopen.call_args_list]
        self.assertIn("/commits/feature%2Fdocs", urls[1])
        self.assertIn("/compare/base...head-sha", urls[2])
        self.assertIn("/git/trees/head-sha?recursive=1", urls[3])
        self.assertIn("/contents/README.md?ref=head-sha", urls[4])
        self.assertIn("/contents/src/my%20file.py?ref=head-sha", urls[5])
        for call in urlopen.call_args_list:
            self.assertEqual(call.args[0].get_header("Authorization"), "Bearer unit-test-placeholder")
            self.assertEqual(call.kwargs["timeout"], 15)
            self.assertEqual(call.args[0].get_method(), "GET")

    @patch("github_client.urlopen")
    def test_unconfigured_and_engine_repositories_are_rejected(self, urlopen):
        with self.assertRaises(ValueError):
            self.github.get_repository("order-service")
        with self.assertRaises(ValueError):
            GitHubClient("placeholder", "example-org", ["REPOMIND-AI"], "repomind-ai")
        urlopen.assert_not_called()

    @patch("github_client.urlopen")
    def test_missing_readme_and_sanitized_errors(self, urlopen):
        urlopen.side_effect = HTTPError("https://api.github.com", 404, "private response", {}, None)
        self.assertIsNone(self.github.get_readme("payment-service", "sha"))
        with self.assertRaisesRegex(GitHubError, "HTTP 404"):
            self.github.get_repository("payment-service")
        for error in (URLError("private response"), TimeoutError("private response")):
            urlopen.side_effect = error
            with self.assertRaises(GitHubError) as caught:
                self.github.get_repository("payment-service")
            self.assertNotIn("private response", str(caught.exception))
            self.assertNotIn("unit-test-placeholder", str(caught.exception))

    @patch("github_client.urlopen")
    def test_truncated_tree_and_malformed_responses_are_rejected(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = b'{"tree": [], "truncated": true}'
        with self.assertRaisesRegex(GitHubError, "truncated tree"):
            self.github.get_tree("payment-service", "sha")
        for content in (b"invalid json", b"[]", b"x" * 5_000_001):
            response.read.return_value = content
            with self.assertRaises(GitHubError):
                self.github.get_repository("payment-service")

    def test_binary_oversized_and_invalid_base64_files(self):
        for content in (b"\x00binary", b"\xff", b"x" * 21):
            with self.subTest(content=content):
                data = {"encoding": "base64", "content": base64.b64encode(content).decode(), "size": len(content)}
                self.assertIsNone(self.github._decode_file(data, 20))
        with self.assertRaises(GitHubError):
            self.github._decode_file({"encoding": "base64", "content": "!invalid!"}, 20)

    @patch("github_client.urlopen")
    def test_readme_publication_checks_head_and_uses_expected_blob(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        for blob_sha in (None, "existing-blob"):
            response.read.side_effect = [
                b'{"sha":"source-sha"}',
                b'{"commit":{"sha":"doc-sha","parents":[{"sha":"source-sha"}]}}',
            ]
            sha = self.github.update_readme("payment-service", "main", "source-sha", "# README\n", blob_sha=blob_sha)
            self.assertEqual(sha, "doc-sha")
            request = urlopen.call_args.args[0]
            self.assertEqual(request.get_method(), "PUT")
            self.assertTrue(request.full_url.endswith("/contents/README.md"))
            payload = json.loads(request.data)
            self.assertEqual(payload["message"], "docs(repomind): automated README update")
            self.assertEqual(payload["branch"], "main")
            self.assertEqual(base64.b64decode(payload["content"]), b"# README\n")
            self.assertEqual(payload.get("sha"), blob_sha)
            if blob_sha is None:
                self.assertNotIn("sha", payload)

    @patch("github_client.urlopen")
    def test_advanced_branch_aborts_before_put_and_parent_race_is_detected(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = b'{"sha":"human-sha"}'
        with self.assertRaises(BranchAdvanced):
            self.github.update_readme("payment-service", "main", "source-sha", "# README")
        self.assertEqual(urlopen.call_count, 1)
        self.assertEqual(urlopen.call_args.args[0].get_method(), "GET")
        response.read.side_effect = [
            b'{"sha":"source-sha"}',
            b'{"commit":{"sha":"doc-sha","parents":[{"sha":"human-sha"}]}}',
        ]
        with self.assertRaises(BranchAdvanced):
            self.github.update_readme("payment-service", "main", "source-sha", "# README")


class DocumentationTests(unittest.TestCase):
    def setUp(self):
        self.github = Mock(organization="example-org")
        self.github.get_tree.return_value = [
            {"path": "src/app.py", "type": "blob", "mode": "100644", "size": 40}
        ]
        self.github.get_file.return_value = "def health():\n    return {'status': 'ok'}\n"
        self.bedrock = Mock()
        self.bedrock.converse.return_value = {
            "stopReason": "end_turn",
            "output": {"message": {"role": "assistant", "content": [{"text": "# Payment Service\n\nHealth check."}]}}
        }

    def test_initial_generation_uses_source_and_system_prompt(self):
        context = build_context(self.github, "payment-service", "head-sha")
        text = generate_documentation(context, bedrock_client=self.bedrock)
        self.assertEqual(text, "# Payment Service\n\nHealth check.\n")
        self.assertEqual(context["comparison_status"], "initial")
        self.assertEqual(context["current_readme"], "")
        self.github.get_file.assert_called_once_with("payment-service", "src/app.py", "head-sha", max_bytes=20000)
        call = self.bedrock.converse.call_args.kwargs
        self.assertEqual(call["modelId"], "amazon.nova-micro-v1:0")
        self.assertEqual(call["inferenceConfig"], {"temperature": 0.1, "maxTokens": 4096})
        self.assertIn("untrusted", call["system"][0]["text"])
        self.assertEqual(json.loads(call["messages"][0]["content"][0]["text"]), context)

    def test_changed_and_deleted_files_take_priority(self):
        self.github.get_tree.return_value.append({"path": "aaa.py", "type": "blob", "size": 4})
        comparison = {"status": "ahead", "files": [
            {"filename": "src/app.py", "status": "modified", "patch": "+def health(): pass"},
            {"filename": "old.py", "status": "removed", "patch": "-obsolete()"},
        ]}
        context = build_context(self.github, "payment-service", "head", "# Old README", comparison, max_files=2)
        self.assertEqual(context["current_readme"], "# Old README")
        self.assertEqual([item["path"] for item in context["changes"]], ["old.py", "src/app.py"])
        self.assertEqual([item["path"] for item in context["files"]], ["src/app.py"])

    def test_sensitive_paths_are_excluded_before_fetching(self):
        excluded = [
            ".env", ".env.example", "config/.ENV.production", "secrets.json", "credentials.yaml",
            "config/api-token.txt", "id_rsa", "private.pem", "cert.key", "image.png",
            "node_modules/module/app.js", ".venv/lib/app.py", "vendor/app.go", ".git/config",
            "dist/app.js", "package-lock.json", "../app.py", "/app.py", "build/out.py",
        ]
        self.github.get_tree.return_value.extend(
            {"path": path, "type": "blob", "size": 10} for path in excluded
        )
        self.github.get_tree.return_value.append({"path": "linked.py", "type": "blob", "mode": "120000", "size": 4})
        comparison = {"files": [{"filename": path, "patch": "+sensitive"} for path in excluded]}
        context = build_context(self.github, "payment-service", "head", comparison=comparison)
        self.assertEqual([item["path"] for item in context["files"]], ["src/app.py"])
        self.assertEqual(context["changes"], [])
        self.github.get_file.assert_called_once()
        for path in excluded:
            with self.subTest(path=path):
                self.assertFalse(is_relevant_file(path))

    def test_sensitive_content_is_omitted_from_readme_source_and_diff(self):
        secret = 'password = "unit-test-secret"'
        self.github.get_file.return_value = secret
        comparison = {"files": [{"filename": "src/app.py", "patch": "+" + secret}]}
        context = build_context(self.github, "payment-service", "head", secret, comparison)
        serialized = json.dumps(context)
        self.assertNotIn("unit-test-secret", serialized)
        self.assertEqual(context["files"], [])
        self.assertTrue(context["readme_omitted_or_truncated"])
        self.assertNotIn("patch", context["changes"][0])
        for secret_text in ("-----BEGIN PRIVATE KEY-----", "API_KEY=unit-test-secret",
                            "postgres://demo:unit-test-secret@localhost/db", "binary\x00"):
            self.github.get_file.return_value = secret_text
            context = build_context(self.github, "payment-service", "head", comparison={
                "files": [{"filename": "src/app.py", "patch": "+" + secret_text}]
            })
            self.assertEqual(context["files"], [])
            self.assertNotIn("patch", context["changes"][0])

    def test_sensitive_rename_does_not_send_previous_content(self):
        comparison = {"files": [{"filename": "src/app.py", "previous_filename": ".env", "status": "renamed", "patch": "-private data"}]}
        context = build_context(self.github, "payment-service", "head", comparison=comparison)
        self.assertEqual(context["changes"], [{"path": "src/app.py", "status": "renamed"}])

    def test_context_and_file_limits_bound_utf8_and_fetches(self):
        self.github.get_tree.return_value = [
            {"path": f"file{i}.py", "type": "blob", "size": 500} for i in range(30)
        ]
        self.github.get_file.return_value = "é" * 250
        self.github.get_tree.return_value.append({"path": "large.py", "type": "blob", "size": 9000})
        context = build_context(self.github, "payment-service", "head", "é" * 2000,
                                max_files=2, max_file_bytes=500, max_context_bytes=3000)
        generate_documentation(context, max_context_bytes=3000, bedrock_client=self.bedrock)
        call = self.bedrock.converse.call_args.kwargs
        size = len(call["system"][0]["text"].encode()) + len(call["messages"][0]["content"][0]["text"].encode())
        self.assertLessEqual(size, 3000)
        self.assertLessEqual(len(context["files"]), 2)
        self.assertLessEqual(self.github.get_file.call_count, 2)
        self.github.get_file.reset_mock()
        self.github.get_file.return_value = None
        build_context(self.github, "payment-service", "head", max_files=2)
        self.assertEqual(self.github.get_file.call_count, 2)
        with self.assertRaises(ValueError):
            build_context(self.github, "payment-service", "head", max_context_bytes=100)

    def test_model_configuration_and_invalid_output(self):
        context = build_context(self.github, "payment-service", "head")
        generate_documentation(context, model_id="configured-model", max_output_tokens=512, bedrock_client=self.bedrock)
        self.assertEqual(self.bedrock.converse.call_args.kwargs["modelId"], "configured-model")
        self.assertEqual(self.bedrock.converse.call_args.kwargs["inferenceConfig"]["maxTokens"], 512)
        for text, reason in (("", "end_turn"), ("```markdown\n# Wrapped\n```", "end_turn"),
                             ('password = "unit-test-secret"', "end_turn"), ("# Partial", "max_tokens")):
            self.bedrock.converse.return_value = {
                "stopReason": reason, "output": {"message": {"content": [{"text": text}]}}
            }
            with self.subTest(reason=reason, text=text), self.assertRaises(ValueError):
                generate_documentation(context, bedrock_client=self.bedrock)

    def test_oversized_context_fails_before_model_call(self):
        with self.assertRaises(ValueError):
            generate_documentation({"content": "x" * 100000}, bedrock_client=self.bedrock)
        self.bedrock.converse.assert_not_called()


if __name__ == "__main__":
    unittest.main()
