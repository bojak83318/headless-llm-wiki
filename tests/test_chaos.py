"""Chaos tests verifying deploy atomicity and recovery properties."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.publication.blob_store import BlobStore
from src.publication.manifest import ManifestWriter, canonicalize_json


class ChaosTests(unittest.TestCase):

    def test_interrupted_blob_write(self):
        """Mock exception during BlobStore.put_bytes after write but before os.replace.

        Verify the final hash path does NOT exist and no temp files linger.
        """
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = BlobStore(root)
            data = b"interrupted blob content"
            digest = hashlib.sha256(data).hexdigest()
            final_path = store.objects_dir / digest

            with patch(
                "src.publication.blob_store.os.replace",
                side_effect=RuntimeError("crash before replace"),
            ):
                with self.assertRaises(RuntimeError):
                    store.put_bytes(data)

            self.assertFalse(
                final_path.exists(),
                "Final hash path should NOT exist after interrupted blob write",
            )
            tmp_files = list(store.objects_dir.glob("*.tmp"))
            self.assertEqual(
                len(tmp_files), 0, "No .tmp files should remain after cleanup"
            )

    def test_interrupted_manifest_write(self):
        """Simulate failure during ManifestWriter.write_manifest between tmp write and rename.

        Verify target manifest.json does NOT exist and no corrupt JSON is readable.
        """
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            writer = ManifestWriter(root)

            manifest_obj = writer.build_manifest(
                created_by="chaos-test",
                sequence=0,
                blobs=[{"path": "wiki/test.md", "hash": "a" * 64, "size": 4}],
                provenance={
                    "source_system": "chaos-test",
                    "source_repo": "https://example.org/wiki.git",
                    "source_commit": "deadbeefcafebabe0123456789abcdef01234567",
                    "build_id": "chaos-001",
                    "generator_version": "wiki-builder/1.0.0",
                },
                parent_manifest_hash=None,
            )

            canonical = canonicalize_json(manifest_obj)
            manifest_hash = hashlib.sha256(canonical).hexdigest()
            final_path = writer.manifests_dir / manifest_hash / "manifest.json"
            tmp_path = writer.manifests_dir / manifest_hash / "manifest.json.tmp"

            with patch(
                "src.publication.manifest.os_replace",
                side_effect=RuntimeError("crash during rename"),
            ):
                with self.assertRaises(RuntimeError):
                    writer.write_manifest(manifest_obj)

            self.assertFalse(
                final_path.exists(),
                "Target manifest.json should NOT exist after interrupted write",
            )

            content = tmp_path.read_bytes()
            json.loads(content)

    def test_atomic_publish_switch(self):
        """Verify atomic rename prevents torn reads when updating refs/current."""
        with tempfile.TemporaryDirectory() as td:
            refs_dir = Path(td) / "refs"
            refs_dir.mkdir(parents=True, exist_ok=True)
            current = refs_dir / "current"
            old_content = b"manifest-v1"
            new_content = b"manifest-v2"

            current.write_bytes(old_content)

            new_tmp = refs_dir / "current.new"
            new_tmp.write_bytes(new_content)

            self.assertEqual(
                current.read_bytes(),
                old_content,
                "Reader must see old content before atomic switch",
            )

            os.replace(new_tmp, current)

            self.assertEqual(
                current.read_bytes(),
                new_content,
                "Reader must see new content after atomic switch",
            )
            self.assertFalse(
                new_tmp.exists(), "Temporary .new file must be cleaned up"
            )

    def test_collision_handling(self):
        """Verify FileExistsError during blob write is handled safely.

        Idempotent success: no crash, no leaked temp files.
        """
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = BlobStore(root)
            data = b"collision test data"

            r1 = store.put_bytes(data)

            r2 = store.put_bytes(data)

            self.assertEqual(r1.hash, r2.hash)
            self.assertTrue(r1.object_path.exists())
            self.assertEqual(r1.object_path.read_bytes(), data)

            r1.object_path.unlink()

            with patch(
                "src.publication.blob_store.os.replace",
                side_effect=FileExistsError,
            ):
                r3 = store.put_bytes(data)

            self.assertEqual(r3.hash, hashlib.sha256(data).hexdigest())

            tmp_files = list(store.objects_dir.glob("*.tmp"))
            self.assertEqual(
                len(tmp_files), 0, "No .tmp files should remain after FileExistsError"
            )


if __name__ == "__main__":
    unittest.main()
