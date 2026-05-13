from __future__ import annotations

import subprocess
from pathlib import Path


class SecurityPolicyError(Exception):
    """Raised when a security policy check fails during sync."""


class SyncManager:
    """Manages secure synchronization to GitHub with policy enforcement.

    Enforces:
    - PR-only policy: direct sync to 'main' or 'production' is forbidden.
    - Least-privilege token scope: token must start with 'lvp_'.
    - Signed-commit verification: commit must be signed.
    """

    PROTECTED_BRANCHES = frozenset({"main", "production"})

    def __init__(self) -> None:
        pass

    def sync_to_remote(
        self,
        repo_path: str | Path,
        branch: str,
        token: str,
    ) -> dict[str, object]:
        """Sync the repository to a remote GitHub branch with security checks.

        Args:
            repo_path: Local path to the git repository.
            branch: Target remote branch name.
            token: GitHub access token for authentication.

        Returns:
            Dictionary with sync result metadata.

        Raises:
            SecurityPolicyError: If any security baseline is not satisfied.
        """
        repo_path = Path(repo_path)

        # 1. Branch protection: fail if target is main or production
        self._check_branch_policy(branch)

        # 2. Token scope validation: must be least-privilege token
        self._check_token_scope(token)

        # 3. Signed-commit verification
        self._check_signed_commit(repo_path)

        # 4. Perform the sync (simulated)
        result = self._do_push(repo_path, branch, token)
        return result

    def _check_branch_policy(self, branch: str) -> None:
        """Enforce PR-only policy: no direct pushes to protected branches."""
        if branch in self.PROTECTED_BRANCHES:
            raise SecurityPolicyError(
                f"Direct sync to '{branch}' is forbidden by PR-only policy. "
                f"Use a feature branch and create a pull request."
            )

    def _check_token_scope(self, token: str) -> None:
        """Verify token uses least-privilege scope (starts with 'lvp_')."""
        if not token.startswith("lvp_"):
            raise SecurityPolicyError(
                "Token scope validation failed: token must be a least-privilege token "
                "(must start with 'lvp_')"
            )

    def _check_signed_commit(self, repo_path: Path) -> None:
        """Verify the most recent commit is signed.

        Fail-closed: any error (missing git, no commits, unsigned) raises.
        """
        try:
            result = subprocess.run(
                ["git", "log", "-1", "--format=%GG"],
                capture_output=True,
                text=True,
                check=True,
                cwd=repo_path,
            )
            sig_output = result.stdout.strip()
        except (subprocess.CalledProcessError, FileNotFoundError) as exc:
            raise SecurityPolicyError(
                f"Signed-commit verification failed: unable to check signature ({exc})"
            ) from exc

        if not sig_output:
            raise SecurityPolicyError(
                "Signed-commit verification failed: most recent commit is not signed"
            )

    def _do_push(
        self,
        repo_path: Path,
        branch: str,
        token: str,
    ) -> dict[str, object]:
        """Execute the git push (simulated for compliance verification)."""
        remote_url = f"https://{token}@github.com/headless-llm-wiki/{repo_path.name}.git"
        try:
            subprocess.run(
                ["git", "push", remote_url, f"HEAD:{branch}"],
                capture_output=True,
                text=True,
                check=True,
                cwd=repo_path,
            )
        except subprocess.CalledProcessError as exc:
            raise SecurityPolicyError(
                f"Git push failed: {exc.stderr.strip()}"
            ) from exc

        return {
            "status": "synced",
            "branch": branch,
            "repo": str(repo_path),
        }
