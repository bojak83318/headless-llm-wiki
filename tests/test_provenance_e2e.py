"""End-to-end provenance validation per Specification 01 and 05."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.compile.adapters import NotesMDAdapter
from src.ingestion.adapters import ObsidianAdapter
from src.main import WikiRebuilder
from src.publication.blob_store import BlobStore
from src.publication.manifest import ManifestWriter


class ProvenanceEndToEndTests(unittest.TestCase):
    """End-to-end provenance validation: ingestion compile publish rebuild."""

    def test_full_provenance_pipeline(self) -> None:
        """Complete E2E provenance pipeline: ingest compile publish rebuild."""
        source_content = "# My Imported Note\n\nWith [[wikilink]] content.\n"

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vault_path = root / "vault"
            source_dir = root / "source"
            source_dir.mkdir()

            source_file = source_dir / "imported_note.md"
            source_file.write_text(source_content)
            source_uri = str(source_file.resolve())
            expected_source_hash = hashlib.sha256(
                source_content.encode("utf-8")
            ).hexdigest()

            # --- (a) Ingestion via ObsidianAdapter ---
            blob_store = BlobStore(root)
            obsidian = ObsidianAdapter(vault_path, blob_store)
            import_result = obsidian.import_note(
                source_uri=source_uri,
                target_path="imported_note.md",
                skip_validation=True,
            )

            self.assertEqual(import_result.source_hash, expected_source_hash)
            self.assertEqual(import_result.source_uri, source_uri)
            self.assertEqual(import_result.blob_record.algo, "sha256")

            # --- (b) Compile via NotesMDAdapter ---
            notes_md = NotesMDAdapter(vault_path)
            compile_result = notes_md.compile_note(
                note_id="imported_note",
                model_id="test-model-v1",
                prompt_version="prompt-v1",
            )

            self.assertIn("source_hash", compile_result.run_log)
            self.assertIn("source_uri", compile_result.run_log)
            self.assertEqual(
                compile_result.run_log["source_hash"], expected_source_hash
            )
            self.assertIn("model_id", compile_result.run_log)
            self.assertIn("generation_params", compile_result.run_log)
            self.assertIn("reproducibility_envelope", compile_result.run_log)

            compiled_content = compile_result.content

            compiled_file = root / "compiled" / "imported_note.md"
            compiled_file.parent.mkdir(parents=True, exist_ok=True)
            compiled_file.write_text(compiled_content)
            compile_blob = blob_store.put_file(compiled_file)

            # --- (c) Publish via ManifestWriter ---
            writer = ManifestWriter(root)

            provenance = {
                "source_system": "obsidian-headless",
                "source_repo": "https://example.com/wiki.git",
                "source_commit": "a" * 40,
                "build_id": "e2e-test-001",
                "generator_version": "test-model-v1/prompt-v1",
            }

            blobs = [
                {
                    "path": "raw/imported_note.md",
                    "hash": import_result.blob_record.hash,
                    "algo": import_result.blob_record.algo,
                    "size": import_result.blob_record.size,
                },
                {
                    "path": "compiled/imported_note.md",
                    "hash": compile_blob.hash,
                    "algo": compile_blob.algo,
                    "size": compile_blob.size,
                },
            ]

            genesis = writer.build_manifest(
                created_by="e2e-test-pipeline",
                sequence=0,
                blobs=blobs,
                provenance=provenance,
                parent_manifest_hash=None,
            )
            genesis_artifact = writer.write_manifest(genesis)

            g_manifest = genesis_artifact.manifest
            self.assertEqual(g_manifest["schema_version"], "1.0.0")
            self.assertIsNone(g_manifest["manifest"]["parent_manifest"])
            self.assertEqual(len(g_manifest["manifest"]["blobs"]), 2)

            g_prov = g_manifest["manifest"]["provenance"]
            for field in [
                "source_system",
                "source_repo",
                "source_commit",
                "build_id",
                "generator_version",
            ]:
                self.assertIn(field, g_prov)
                self.assertNotEqual(g_prov[field], "")

            for entry, expected in zip(g_manifest["manifest"]["blobs"], blobs):
                self.assertEqual(entry["algo"], expected["algo"])
                self.assertEqual(entry["hash"], expected["hash"])
                self.assertEqual(entry["size"], expected["size"])

            child = writer.build_manifest(
                created_by="e2e-test-pipeline",
                sequence=1,
                blobs=[
                    {
                        "path": "compiled/imported_note.md",
                        "hash": compile_blob.hash,
                        "algo": compile_blob.algo,
                        "size": compile_blob.size,
                    }
                ],
                provenance=provenance,
                parent_manifest_hash=genesis_artifact.manifest_hash,
            )
            child_artifact = writer.write_manifest(child)

            self.assertEqual(
                child_artifact.manifest["manifest"]["parent_manifest"]["hash"],
                genesis_artifact.manifest_hash,
            )
            self.assertEqual(child_artifact.manifest["manifest"]["sequence"], 1)

            # --- (d) Verify Rebuild ---
            rebuilder = WikiRebuilder(root)

            with patch(
                "src.main.PINNED_GENESIS_HASH",
                genesis_artifact.manifest_hash,
            ):
                result = rebuilder.rebuild(child_artifact.manifest_hash)

            self.assertEqual(result["status"], "success")
            self.assertEqual(result["manifest_hash"], child_artifact.manifest_hash)
            self.assertEqual(result["sequence"], 1)

            chain = result["chain_verification"]
            self.assertTrue(chain["valid"])
            self.assertEqual(chain["depth"], 2)
            self.assertEqual(chain["genesis_hash"], genesis_artifact.manifest_hash)

            reconstruction = result["reconstruction"]
            self.assertEqual(reconstruction["blob_count"], 1)
            self.assertEqual(
                reconstruction["blobs"][0]["hash"], compile_blob.hash
            )
            self.assertEqual(
                reconstruction["blobs"][0]["path"],
                "compiled/imported_note.md",
            )
            self.assertEqual(
                reconstruction["blobs"][0]["size"], compile_blob.size
            )

            with patch(
                "src.main.PINNED_GENESIS_HASH",
                genesis_artifact.manifest_hash,
            ):
                genesis_rebuild = rebuilder.rebuild(genesis_artifact.manifest_hash)

            self.assertEqual(genesis_rebuild["status"], "success")
            self.assertEqual(genesis_rebuild["sequence"], 0)
            self.assertEqual(genesis_rebuild["reconstruction"]["blob_count"], 2)

            self.assertTrue(
                BlobStore.verify_bytes(
                    compiled_content.encode("utf-8"), compile_blob.hash
                )
            )

    def test_provenance_completeness_rejected(self) -> None:
        """Incomplete provenance MUST be rejected by ManifestWriter."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            writer = ManifestWriter(root)

            incomplete = {
                "source_system": "test",
            }

            with self.assertRaises(ValueError) as ctx:
                writer.build_manifest(
                    created_by="test",
                    sequence=0,
                    blobs=[{"path": "test.md", "hash": "a" * 64, "size": 1}],
                    provenance=incomplete,
                    parent_manifest_hash=None,
                )
            self.assertIn("Missing required provenance fields", str(ctx.exception))

    def test_merkle_chain_fails_on_genesis_mismatch(self) -> None:
        """Merkle-chain MUST fail when genesis hash does not match."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = BlobStore(root)
            writer = ManifestWriter(root)

            record = store.put_bytes(b"test content")
            provenance = {
                "source_system": "test",
                "source_repo": "https://example.com/repo.git",
                "source_commit": "b" * 40,
                "build_id": "chain-fail",
                "generator_version": "test/1.0",
            }

            genesis = writer.build_manifest(
                created_by="test",
                sequence=0,
                blobs=[{"path": "test.md", "hash": record.hash, "algo": "sha256", "size": record.size}],
                provenance=provenance,
                parent_manifest_hash=None,
            )
            a0 = writer.write_manifest(genesis)

            child = writer.build_manifest(
                created_by="test",
                sequence=1,
                blobs=[{"path": "test.md", "hash": record.hash, "algo": "sha256", "size": record.size}],
                provenance=provenance,
                parent_manifest_hash=a0.manifest_hash,
            )
            a1 = writer.write_manifest(child)

            rebuilder = WikiRebuilder(root)

            with patch("src.main.PINNED_GENESIS_HASH", "f" * 64):
                with self.assertRaises(Exception):
                    rebuilder.rebuild(a1.manifest_hash)


if __name__ == "__main__":
    unittest.main()
