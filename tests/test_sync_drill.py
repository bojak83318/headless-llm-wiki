"""Beta Milestone - Secure Sync Drill tests.

Verifies:
- Direct sync to 'main' raises SecurityPolicyError.
- Direct sync to 'production' raises SecurityPolicyError.
- Sync to a feature branch with valid lvp_ token and signed commit succeeds.
- Invalid token scope is rejected.
- Missing commit signature is rejected.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.sync.github_sync import SecurityPolicyError, SyncManager


class SyncDrillTests(unittest.TestCase):
    """Drill tests for SyncManager security policy enforcement."""

    def setUp(self) -> None:
        self.manager = SyncManager()
        self.repo = Path("/fake/repo")
        self.valid_token = "lvp_github_pat_abc123"
        self.feature_branch = "feature/secure-sync"

    def test_sync_to_main_raises_security_policy_error(self) -> None:
        """Direct sync to 'main' must be forbidden."""
        with self.assertRaises(SecurityPolicyError) as ctx:
            self.manager.sync_to_remote(
                repo_path=self.repo,
                branch="main",
                token=self.valid_token,
            )
        self.assertIn("main", str(ctx.exception))
        self.assertIn("PR-only policy", str(ctx.exception))

    def test_sync_to_production_raises_security_policy_error(self) -> None:
        """Direct sync to 'production' must be forbidden."""
        with self.assertRaises(SecurityPolicyError) as ctx:
            self.manager.sync_to_remote(
                repo_path=self.repo,
                branch="production",
                token=self.valid_token,
            )
        self.assertIn("production", str(ctx.exception))
        self.assertIn("PR-only policy", str(ctx.exception))

    def test_sync_to_feature_branch_with_valid_token_and_signature_succeeds(
        self,
    ) -> None:
        """Syncing to a feature branch with lvp_ token and signed commit must succeed."""
        with (
            patch.object(
                self.manager,
                "_do_push",
                return_value={"status": "synced", "branch": self.feature_branch, "repo": str(self.repo)},
            ) as mock_push,
            patch.object(
                self.manager,
                "_check_signed_commit",
                return_value=None,
            ) as mock_sig,
        ):
            result = self.manager.sync_to_remote(
                repo_path=self.repo,
                branch=self.feature_branch,
                token=self.valid_token,
            )

        mock_sig.assert_called_once_with(self.repo)
        mock_push.assert_called_once_with(self.repo, self.feature_branch, self.valid_token)
        self.assertEqual(result["status"], "synced")
        self.assertEqual(result["branch"], self.feature_branch)

    def test_invalid_token_raises_security_policy_error(self) -> None:
        """Token without 'lvp_' prefix must be rejected."""
        with self.assertRaises(SecurityPolicyError) as ctx:
            self.manager.sync_to_remote(
                repo_path=self.repo,
                branch=self.feature_branch,
                token="ghp_invalid_token",
            )
        self.assertIn("lvp_", str(ctx.exception))

    def test_missing_signature_raises_security_policy_error(self) -> None:
        """Missing commit signature must fail closed."""
        with (
            patch.object(
                self.manager,
                "_check_signed_commit",
                side_effect=SecurityPolicyError(
                    "Signed-commit verification failed: most recent commit is not signed"
                ),
            ),
            self.assertRaises(SecurityPolicyError) as ctx,
        ):
            self.manager.sync_to_remote(
                repo_path=self.repo,
                branch=self.feature_branch,
                token=self.valid_token,
            )
        self.assertIn("signed", str(ctx.exception).lower())

    def test_branch_check_happens_before_token_check(self) -> None:
        """Branch policy must be checked first (fail-fast)."""
        with (
            patch.object(self.manager, "_check_token_scope") as mock_token,
            self.assertRaises(SecurityPolicyError),
        ):
            self.manager.sync_to_remote(
                repo_path=self.repo,
                branch="main",
                token="bad_token",
            )
        mock_token.assert_not_called()

    def test_token_check_happens_before_signature_check(self) -> None:
        """Token validation must happen before signature check (fail-fast ordering)."""
        with (
            patch.object(self.manager, "_check_signed_commit") as mock_sig,
            self.assertRaises(SecurityPolicyError),
        ):
            self.manager.sync_to_remote(
                repo_path=self.repo,
                branch=self.feature_branch,
                token="bad_token",
            )
        mock_sig.assert_not_called()


class SyncDrillGitIntegrationTests(unittest.TestCase):
    """Integration-level tests using a real temp git repo."""

    def setUp(self) -> None:
        self.manager = SyncManager()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.repo_path = Path(self.tmpdir.name)

        subprocess.run(["git", "init"], cwd=self.repo_path, capture_output=True, check=True)
        subprocess.run(
            ["git", "config", "user.email", "drill@test.com"],
            cwd=self.repo_path,
            capture_output=True,
            check=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Drill Tester"],
            cwd=self.repo_path,
            capture_output=True,
            check=True,
        )

        readme = self.repo_path / "README.md"
        readme.write_text("# Sync Drill")
        subprocess.run(["git", "add", "README.md"], cwd=self.repo_path, capture_output=True, check=True)
        subprocess.run(
            ["git", "commit", "-m", "init", "--allow-empty"],
            cwd=self.repo_path,
            capture_output=True,
            check=True,
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_missing_signature_detected_in_real_repo(self) -> None:
        """A real repo without signed commits must fail the signature check."""
        with self.assertRaises(SecurityPolicyError) as ctx:
            self.manager._check_signed_commit(self.repo_path)
        self.assertIn("not signed", str(ctx.exception))

    def test_unsigned_commit_via_git_real_check(self) -> None:
        """Verify _check_signed_commit actually shells out to git."""
        with self.assertRaises(SecurityPolicyError):
            self.manager._check_signed_commit(self.repo_path)


if __name__ == "__main__":
    unittest.main()
