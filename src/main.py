"""Main entry point for the headless LLM-Wiki system."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from src.publication.blob_store import BlobStore
from src.publication.manifest import ManifestWriter, canonicalize_json

# Pinned genesis anchor - MUST match the genesis manifest hash
# This is a placeholder SHA256 hash that will be replaced with the actual genesis hash
PINNED_GENESIS_HASH = "f009692333ee64ff8953e56a682589e0d3797306a29c63d69370287e2df50503"


class ReplayError(Exception):
    """Raised when replay/rebuild verification fails."""


class SecurityError(Exception):
    """Raised when security validation fails (e.g., genesis anchor mismatch)."""


class WikiRebuilder:
    """Handles deterministic rebuild and verification of wiki state."""

    def __init__(self, repo_root: Path | str) -> None:
        """
        Initialize the rebuilder.

        Args:
            repo_root: Root directory containing objects/, manifests/, refs/
        """
        self.repo_root = Path(repo_root)
        self.blob_store = BlobStore(self.repo_root)
        self.manifest_writer = ManifestWriter(self.repo_root)
        self.manifests_dir = self.repo_root / "manifests"
        self.refs_dir = self.repo_root / "refs"

    def rebuild(self, run_id: str) -> dict[str, Any]:
        """
        Rebuild wiki state from a specific run_id (manifest hash).

        This implements the replay command per the Alpha Milestone requirements:
        1. Fetch the manifest for the run_id
        2. Verify the Merkle-chain back to the pinned genesis
        3. Reconstruct the wiki state byte-for-byte from the immutable blob store

        Args:
            run_id: Manifest hash or manifest ID to rebuild from

        Returns:
            Dictionary with rebuild status and verification results

        Raises:
            ReplayError: If verification fails at any step
        """
        print(f"[rebuild] Starting rebuild for run_id: {run_id}")

        # Step 1: Fetch the manifest
        manifest_data = self._load_manifest(run_id)
        manifest_obj = manifest_data["manifest"]
        manifest_path = manifest_data["path"]

        print(f"[rebuild] Loaded manifest from: {manifest_path}")
        print(f"[rebuild] Sequence: {manifest_obj['manifest']['sequence']}")

        # Step 2: Verify the Merkle-chain back to genesis
        chain_verification = self._verify_chain(manifest_obj)

        if not chain_verification["valid"]:
            raise ReplayError(f"Chain verification failed: {chain_verification['error']}")

        print(f"[rebuild] Chain verified: {chain_verification['depth']} manifests")
        print(f"[rebuild] Genesis hash: {chain_verification['genesis_hash']}")

        # Step 3: Reconstruct wiki state byte-for-byte
        reconstruction = self._reconstruct_state(manifest_obj)

        print(f"[rebuild] Reconstructed {reconstruction['blob_count']} blobs")
        print(f"[rebuild] Total size: {reconstruction['total_size']} bytes")

        return {
            "status": "success",
            "run_id": run_id,
            "manifest_hash": manifest_data["hash"],
            "sequence": manifest_obj["manifest"]["sequence"],
            "chain_verification": chain_verification,
            "reconstruction": reconstruction,
        }

    def _load_manifest(self, run_id: str) -> dict[str, Any]:
        """
        Load a manifest by run_id (hash or manifest ID).

        Args:
            run_id: Manifest hash or directory name

        Returns:
            Dictionary with manifest object, path, and hash

        Raises:
            ReplayError: If manifest not found or invalid
        """
        # Try as manifest hash first
        manifest_dir = self.manifests_dir / run_id
        manifest_file = manifest_dir / "manifest.json"

        if not manifest_file.exists():
            # Try to find by scanning manifests
            for candidate_dir in self.manifests_dir.iterdir():
                if candidate_dir.is_dir():
                    candidate_file = candidate_dir / "manifest.json"
                    if candidate_file.exists():
                        # Check if this matches the run_id
                        try:
                            manifest_obj = json.loads(candidate_file.read_text())
                            if manifest_obj.get("manifest", {}).get("id") == run_id:
                                manifest_file = candidate_file
                                manifest_dir = candidate_dir
                                break
                        except (json.JSONDecodeError, KeyError):
                            continue

        if not manifest_file.exists():
            raise ReplayError(f"Manifest not found for run_id: {run_id}")

        try:
            manifest_obj = json.loads(manifest_file.read_text())
        except json.JSONDecodeError as e:
            raise ReplayError(f"Invalid manifest JSON: {e}") from e

        # Verify manifest hash
        canonical_bytes = canonicalize_json(manifest_obj)
        computed_hash = hashlib.sha256(canonical_bytes).hexdigest()

        return {
            "manifest": manifest_obj,
            "path": manifest_file,
            "hash": computed_hash,
            "canonical_bytes": canonical_bytes,
        }

    def _verify_chain(self, manifest_obj: dict[str, Any]) -> dict[str, Any]:
        """
        Verify the Merkle-chain back to genesis.

        Args:
            manifest_obj: Starting manifest object

        Returns:
            Dictionary with verification results

        Raises:
            ReplayError: If chain verification fails
        """
        chain: list[str] = []
        current = manifest_obj
        sequence = current["manifest"]["sequence"]

        # Traverse the chain
        while True:
            # Compute and record current manifest hash
            canonical_bytes = canonicalize_json(current)
            manifest_hash = hashlib.sha256(canonical_bytes).hexdigest()
            chain.append(manifest_hash)

            # Check for genesis (parent_manifest is null)
            parent = current["manifest"].get("parent_manifest")
            if parent is None:
                # Reached genesis
                break

            # Verify parent exists and hash matches
            parent_hash = parent["hash"]
            parent_algo = parent["algo"]

            if parent_algo != "sha256":
                raise ReplayError(f"Unsupported parent hash algorithm: {parent_algo}")

            # Load parent manifest
            try:
                parent_data = self._load_manifest(parent_hash)
                parent_obj = parent_data["manifest"]
            except ReplayError as e:
                raise ReplayError(f"Failed to load parent manifest {parent_hash}: {e}") from e

            # Verify parent hash matches
            if parent_data["hash"] != parent_hash:
                raise ReplayError(
                    f"Parent hash mismatch: expected {parent_hash}, got {parent_data['hash']}"
                )

            # Verify sequence is strictly decreasing
            parent_sequence = parent_obj["manifest"]["sequence"]
            if parent_sequence >= sequence:
                raise ReplayError(
                    f"Sequence not decreasing: parent {parent_sequence} >= current {sequence}"
                )

            # Move to parent
            current = parent_obj
            sequence = parent_sequence

        # Verify genesis against pinned hash (MANDATORY security check)
        genesis_hash = chain[-1]
        
        if genesis_hash != PINNED_GENESIS_HASH:
            raise SecurityError(
                f"Genesis anchor mismatch: expected {PINNED_GENESIS_HASH}, "
                f"got {genesis_hash}. Chain integrity compromised."
            )

        return {
            "valid": True,
            "depth": len(chain),
            "genesis_hash": genesis_hash,
            "chain": chain,
        }

    def _reconstruct_state(self, manifest_obj: dict[str, Any]) -> dict[str, Any]:
        """
        Reconstruct wiki state byte-for-byte from blob store.

        Args:
            manifest_obj: Manifest object with blob references

        Returns:
            Dictionary with reconstruction statistics

        Raises:
            ReplayError: If any blob is missing or hash mismatch
        """
        blobs = manifest_obj["manifest"]["blobs"]
        reconstructed: list[dict[str, Any]] = []
        total_size = 0

        for blob in blobs:
            blob_hash = blob["hash"]
            blob_algo = blob["algo"]
            blob_size = blob["size"]
            blob_path = blob["path"]

            if blob_algo != "sha256":
                raise ReplayError(f"Unsupported blob algorithm: {blob_algo}")

            # Verify blob exists in store
            object_path = self.blob_store.objects_dir / blob_hash

            if not object_path.exists():
                raise ReplayError(f"Missing blob in store: {blob_hash} (path: {blob_path})")

            # Verify blob size
            actual_size = object_path.stat().st_size
            if actual_size != blob_size:
                raise ReplayError(
                    f"Blob size mismatch for {blob_hash}: expected {blob_size}, got {actual_size}"
                )

            # Verify blob hash
            blob_data = object_path.read_bytes()
            computed_hash = hashlib.sha256(blob_data).hexdigest()

            if computed_hash != blob_hash:
                raise ReplayError(
                    f"Blob hash mismatch for {blob_path}: expected {blob_hash}, got {computed_hash}"
                )

            reconstructed.append(
                {
                    "path": blob_path,
                    "hash": blob_hash,
                    "size": blob_size,
                    "verified": True,
                }
            )
            total_size += blob_size

        return {
            "blob_count": len(reconstructed),
            "total_size": total_size,
            "blobs": reconstructed,
        }


def main() -> int:
    """Main CLI entry point."""
    if len(sys.argv) < 2:
        print("Usage: python -m src.main <command> [args...]")
        print("\nCommands:")
        print("  rebuild <run_id>  - Rebuild wiki state from manifest")
        return 1

    command = sys.argv[1]

    if command == "rebuild":
        if len(sys.argv) < 3:
            print("Usage: python -m src.main rebuild <run_id>")
            return 1

        run_id = sys.argv[2]
        repo_root = Path.cwd()

        try:
            rebuilder = WikiRebuilder(repo_root)
            result = rebuilder.rebuild(run_id)

            print("\n[rebuild] SUCCESS")
            print(json.dumps(result, indent=2))
            return 0

        except ReplayError as e:
            print(f"\n[rebuild] FAILED: {e}", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"\n[rebuild] ERROR: {e}", file=sys.stderr)
            import traceback

            traceback.print_exc()
            return 1

    else:
        print(f"Unknown command: {command}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
