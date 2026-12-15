import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import handler
from github_client import BranchAdvanced, GitHubError


class SynchronizationTests(unittest.TestCase):
    def setUp(self):
        self.state = {}
        self.head = {"sha": "source-sha"}
        self.readme = None
        self.events = []
        self.publications = 0
        self.github = Mock(organization="example-org")
        self.github.get_repository.return_value = {"default_branch": "main"}
        self.github.get_latest_commit.side_effect = lambda *args: dict(self.head)
        self.github.get_readme.side_effect = lambda *args: self.readme
        self.github.get_tree.return_value = [{"type": "blob", "path": "src/app.py", "size": 10}]
        self.github.get_file.return_value = "print('service')"
        self.github.compare_commits.return_value = {
            "status": "ahead", "files": [{"filename": "README.md", "status": "modified"}]
        }
        self.github.update_readme.side_effect = self.publish
        self.table = Mock()
        self.table.get_item.side_effect = lambda **kwargs: {"Item": dict(self.state)}
        self.table.update_item.side_effect = self.save_state
        self.s3 = Mock()
        self.s3.put_object.side_effect = lambda **kwargs: self.events.append("s3")
        generator = patch("handler.generate_documentation", return_value="# Generated README\n")
        self.generate = generator.start()
        self.addCleanup(generator.stop)

    def save_state(self, **kwargs):
        values = kwargs["ExpressionAttributeValues"]
        self.state["status"] = values[":status"]
        self.events.append(values[":status"])
        if ":source" in values:
            self.state.update(pending_source_sha=values[":source"], pending_readme_hash=values[":hash"])
        if ":head" in values:
            self.state.update(last_processed_commit_sha=values[":head"],
                              documentation_commit_sha=values[":doc"], last_sync_at=values[":now"])
            self.state.pop("pending_source_sha", None)
            self.state.pop("pending_readme_hash", None)

    def publish(self, repository, branch, expected_head, text, *, blob_sha=None):
        if self.head["sha"] != expected_head:
            raise BranchAdvanced("Branch advanced")
        self.assertEqual(self.state["status"], "pending_sync")
        self.events.append("github")
        self.publications += 1
        sha = f"doc-sha-{self.publications}"
        self.head = {"sha": sha, "parents": [{"sha": expected_head}], "files": [{"filename": "README.md"}]}
        self.readme = {"path": "README.md", "sha": "readme-blob", "content": text}
        return sha

    def run_repository(self):
        return handler.process_repository(self.github, self.table, self.s3, "payment-service", "test-bucket")

    def sync_then_reset_calls(self):
        self.assertEqual(self.run_repository(), "synced")
        for mock in (self.github, self.table, self.s3, self.generate):
            mock.reset_mock()
        self.events.clear()

    def test_initial_execution_persists_identical_readme_in_order(self):
        self.assertEqual(self.run_repository(), "synced")
        self.assertEqual(self.events, ["pending_sync", "github", "s3", "synced"])
        text = self.github.update_readme.call_args.args[3]
        self.assertEqual(self.s3.put_object.call_args.kwargs, {
            "Bucket": "test-bucket", "Key": "repositories/example-org/payment-service/README.md",
            "Body": text.encode(), "ContentType": "text/markdown; charset=utf-8",
        })
        self.assertEqual(self.state["last_processed_commit_sha"], "doc-sha-1")
        self.assertEqual(self.state["documentation_commit_sha"], "doc-sha-1")
        self.assertEqual(self.state["status"], "synced")
        self.assertIn("last_sync_at", self.state)
        self.assertNotIn("pending_readme_hash", self.state)
        self.table.get_item.assert_called_once_with(
            Key={"repository_id": "example-org/payment-service"}, ConsistentRead=True
        )

    def test_unchanged_head_and_own_documentation_commit_do_not_consume_tokens(self):
        self.sync_then_reset_calls()
        self.assertEqual(self.run_repository(), "skipped")
        self.generate.assert_not_called()
        self.github.get_readme.assert_not_called()
        self.github.update_readme.assert_not_called()
        self.s3.put_object.assert_not_called()

    def test_irrelevant_changes_skip_bedrock_and_advance_checkpoint(self):
        self.sync_then_reset_calls()
        self.head = {"sha": "irrelevant-sha"}
        self.github.compare_commits.return_value = {
            "status": "ahead", "files": [{"filename": ".env"}, {"filename": "image.png"}]
        }
        self.assertEqual(self.run_repository(), "skipped")
        self.generate.assert_not_called()
        self.s3.put_object.assert_not_called()
        self.assertEqual(self.state["last_processed_commit_sha"], "irrelevant-sha")

    def test_human_source_and_readme_edits_are_not_ignored_by_author_or_message(self):
        self.sync_then_reset_calls()
        for index, filename in enumerate(("src/app.py", "README.md")):
            with self.subTest(filename=filename):
                baseline = self.state["last_processed_commit_sha"]
                human_sha = f"human-sha-{index}"
                self.head = {"sha": human_sha, "commit": {"message": "docs(repomind): automated README update"}}
                self.github.compare_commits.return_value = {"status": "ahead", "files": [{"filename": filename}]}
                self.generate.return_value = f"# Updated for {filename}\n"
                self.assertEqual(self.run_repository(), "synced")
                self.generate.assert_called_once()
                self.github.compare_commits.assert_called_with("payment-service", baseline, human_sha)
                self.assertEqual(self.s3.put_object.call_args.kwargs["Body"], self.generate.return_value.encode())
                self.generate.reset_mock()
                self.github.reset_mock()

    def test_equal_generated_markdown_does_not_create_commit(self):
        self.readme = {"path": "README.md", "sha": "existing-blob", "content": self.generate.return_value}
        self.assertEqual(self.run_repository(), "synced")
        self.github.update_readme.assert_not_called()
        self.assertEqual(self.state["last_processed_commit_sha"], "source-sha")
        self.assertEqual(self.s3.put_object.call_args.kwargs["Body"], self.readme["content"].encode())

    def test_s3_failure_recovers_without_bedrock_or_another_commit(self):
        self.s3.put_object.side_effect = RuntimeError("simulated S3 failure")
        with self.assertRaises(RuntimeError):
            self.run_repository()
        self.assertEqual(self.state["status"], "pending_sync")
        self.assertNotIn("last_sync_at", self.state)
        self.s3.put_object.side_effect = None
        self.assertEqual(self.run_repository(), "recovered")
        self.assertEqual(self.generate.call_count, 1)
        self.assertEqual(self.github.update_readme.call_count, 1)
        self.assertEqual(self.state["status"], "synced")
        self.assertEqual(self.state["last_processed_commit_sha"], "doc-sha-1")
        self.assertNotIn("pending_source_sha", self.state)

    def test_lost_github_response_is_recovered_from_checkpoint(self):
        def publish_without_response(*args, **kwargs):
            self.publish(*args, **kwargs)
            raise GitHubError("GitHub timed out")

        self.github.update_readme.side_effect = publish_without_response
        with self.assertRaises(GitHubError):
            self.run_repository()
        self.s3.put_object.assert_not_called()
        self.assertEqual(self.run_repository(), "recovered")
        self.assertEqual(self.generate.call_count, 1)
        self.assertEqual(self.github.update_readme.call_count, 1)

    def test_final_dynamodb_failure_keeps_recovery_checkpoint(self):
        def fail_final_update(**kwargs):
            if ":head" in kwargs["ExpressionAttributeValues"]:
                raise RuntimeError("simulated final DynamoDB failure")
            self.save_state(**kwargs)

        self.table.update_item.side_effect = fail_final_update
        with self.assertRaises(RuntimeError):
            self.run_repository()
        self.assertEqual(self.state["status"], "pending_sync")
        self.assertEqual(self.s3.put_object.call_count, 1)
        self.table.update_item.side_effect = self.save_state
        self.assertEqual(self.run_repository(), "recovered")
        self.assertEqual(self.generate.call_count, 1)
        self.assertEqual(self.github.update_readme.call_count, 1)
        self.assertEqual(self.state["status"], "synced")

    def test_new_human_code_after_partial_failure_is_processed(self):
        self.s3.put_object.side_effect = RuntimeError("simulated failure")
        with self.assertRaises(RuntimeError):
            self.run_repository()
        self.head = {"sha": "human-code-sha", "parents": [{"sha": "doc-sha-1"}], "files": [{"filename": "src/app.py"}]}
        self.github.compare_commits.return_value = {
            "status": "ahead", "files": [{"filename": "README.md"}, {"filename": "src/app.py"}]
        }
        self.s3.put_object.side_effect = None
        self.generate.return_value = "# Updated for human code\n"
        self.assertEqual(self.run_repository(), "synced")
        self.assertEqual(self.generate.call_count, 2)
        self.assertEqual(self.github.update_readme.call_count, 2)
        self.assertEqual(self.state["last_processed_commit_sha"], "doc-sha-2")
        self.assertEqual(self.s3.put_object.call_args.kwargs["Body"], b"# Updated for human code\n")
        self.github.get_file.assert_called_with("payment-service", "src/app.py", "human-code-sha", max_bytes=20000)

    def test_human_readme_after_partial_failure_is_used_in_new_generation(self):
        self.s3.put_object.side_effect = RuntimeError("simulated failure")
        with self.assertRaises(RuntimeError):
            self.run_repository()
        self.head = {"sha": "human-readme-sha"}
        self.readme = {"path": "README.md", "sha": "human-blob", "content": "# Human README\n"}
        self.s3.put_object.side_effect = None
        self.generate.return_value = "# README including human changes\n"
        self.assertEqual(self.run_repository(), "synced")
        self.assertEqual(self.generate.call_args.args[0]["current_readme"], "# Human README\n")
        self.assertEqual(self.github.update_readme.call_args.kwargs["blob_sha"], "human-blob")

    def test_branch_advancing_during_generation_prevents_publication(self):
        def generate_after_human_commit(*args, **kwargs):
            self.head = {"sha": "human-sha"}
            return "# Stale generated README\n"

        self.generate.side_effect = generate_after_human_commit
        with self.assertRaises(BranchAdvanced):
            self.run_repository()
        self.assertNotIn("github", self.events)
        self.s3.put_object.assert_not_called()
        self.assertNotIn("last_sync_at", self.state)

    def test_branch_advancing_during_s3_write_does_not_mark_synced(self):
        self.s3.put_object.side_effect = lambda **kwargs: self.head.update(sha="human-sha")
        with self.assertRaises(BranchAdvanced):
            self.run_repository()
        self.assertEqual(self.state["status"], "pending_sync")
        self.assertNotIn("last_processed_commit_sha", self.state)

    def test_checkpoint_write_failure_prevents_github_side_effects(self):
        self.table.update_item.side_effect = RuntimeError("simulated DynamoDB failure")
        with self.assertRaises(RuntimeError):
            self.run_repository()
        self.github.update_readme.assert_not_called()
        self.s3.put_object.assert_not_called()

    def test_incomplete_or_rewritten_history_is_not_skipped(self):
        self.sync_then_reset_calls()
        for comparison in (
            {"status": "diverged", "files": []},
            {"status": "ahead", "files": [{"filename": "file.bin"}] * 300},
        ):
            self.assertTrue(handler._has_relevant_changes(comparison))
        self.assertTrue(handler._has_relevant_changes({
            "status": "ahead", "files": [{"filename": ".env", "previous_filename": "src/app.py"}]
        }))
        self.head = {"sha": "rewritten-sha"}
        self.github.compare_commits.side_effect = GitHubError("Missing base", status_code=404)
        self.generate.return_value = "# Rebuilt documentation\n"
        self.assertEqual(self.run_repository(), "synced")
        self.generate.assert_called_once()


class LambdaHandlerTests(unittest.TestCase):
    @patch.dict("os.environ", {
        "GITHUB_ORGANIZATION": "example-org", "GITHUB_REPOSITORIES": '["payment-service","order-service"]',
        "ENGINE_REPOSITORY": "repomind-ai", "GITHUB_SECRET_NAME": "repomind/github",
        "REPOSITORIES_TABLE": "repomind-repositories", "DOCUMENTATION_BUCKET": "test-bucket",
        "BEDROCK_MODEL_ID": "amazon.nova-micro-v1:0", "MAX_FILES": "20", "MAX_FILE_BYTES": "20000",
        "MAX_CONTEXT_BYTES": "100000", "MAX_OUTPUT_TOKENS": "4096",
    })
    @patch("handler.boto3.resource")
    @patch("handler.boto3.client")
    @patch("handler.process_repository")
    def test_configured_repositories_are_sequential_and_errors_are_isolated(self, process, client, resource):
        secrets = Mock()
        secrets.get_secret_value.return_value = {"SecretString": json.dumps({"GITHUB_TOKEN": "unit-test-placeholder"})}
        client.side_effect = lambda service, **kwargs: secrets if service == "secretsmanager" else Mock()
        for error, status in ((RuntimeError("unit-test-private-error"), "error"),
                              (BranchAdvanced("unit-test-private-error"), "deferred")):
            with self.subTest(status=status):
                process.reset_mock()
                secrets.reset_mock()
                process.side_effect = [error, "skipped"]
                with self.assertLogs("handler", level="INFO") as logs:
                    result = handler.lambda_handler({"repositories": ["unconfigured-service"]}, None)
                self.assertEqual(result, {"repositories": [
                    {"repository_id": "example-org/payment-service", "status": status},
                    {"repository_id": "example-org/order-service", "status": "skipped"},
                ]})
                self.assertEqual([call.args[3] for call in process.call_args_list], ["payment-service", "order-service"])
                secrets.get_secret_value.assert_called_once_with(SecretId="repomind/github")
                self.assertNotIn("unit-test-private-error", "\n".join(logs.output))
                self.assertNotIn("unit-test-placeholder", "\n".join(logs.output))
                self.assertEqual(process.call_args.kwargs["max_context_bytes"], 100000)
                self.assertEqual(resource.return_value.Table.return_value.update_item.call_args.kwargs[
                    "ExpressionAttributeValues"], {":status": status})


if __name__ == "__main__":
    unittest.main()
