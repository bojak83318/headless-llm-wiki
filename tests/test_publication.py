import hashlib
import tempfile
import unittest
from pathlib import Path

from src.publication.blob_store import BlobStore
from src.publication.manifest import ManifestWriter, canonicalize_json


class BlobStoreTests(unittest.TestCase):
    def test_sha256_consistency_and_write_once(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = BlobStore(root)

            data = b"headless llm wiki blob payload"
            expected_hash = hashlib.sha256(data).hexdigest()

            record1 = store.put_bytes(data)
            record2 = store.put_bytes(data)

            self.assertEqual(record1.hash, expected_hash)
            self.assertEqual(record2.hash, expected_hash)
            self.assertTrue(record1.object_path.exists())
            self.assertEqual(record1.object_path.read_bytes(), data)
            self.assertEqual(record1.object_path, record2.object_path)


class ManifestTests(unittest.TestCase):
    def test_jcs_round_trip_and_hash_stability(self) -> None:
        manifest_obj = {
            "manifest": {
                "blobs": [
                    {"hash": "a" * 64, "size": 5, "path": "wiki/a.md", "algo": "sha256", "encoding": "identity"}
                ],
                "created_at": "2026-05-13T12:34:56Z",
                "created_by": "ci",
                "parent_manifest": None,
                "provenance": {
                    "source_system": "headless-llm-wiki-builder",
                    "source_repo": "https://example.org/wiki.git",
                    "source_commit": "deadbeefcafebabe0123456789abcdef01234567",
                    "build_id": "ci-20260513-001",
                    "generator_version": "wiki-builder/2.3.1",
                    "parameters": {"model": "example-model"},
                },
                "sequence": 0,
            },
            "schema_version": "1.0.0",
        }

        c1 = canonicalize_json(manifest_obj)
        c2 = canonicalize_json(manifest_obj)

        self.assertEqual(c1, c2)
        self.assertEqual(hashlib.sha256(c1).hexdigest(), hashlib.sha256(c2).hexdigest())

    def test_manifest_chain_parent_hash_and_snapshot_sort(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            writer = ManifestWriter(td)
            blobs = [
                {"path": "wiki/z.md", "hash": "b" * 64, "size": 9},
                {"path": "wiki/a.md", "hash": "a" * 64, "size": 1},
            ]
            provenance = {
                "source_system": "headless-llm-wiki-builder",
                "source_repo": "https://example.org/wiki.git",
                "source_commit": "deadbeefcafebabe0123456789abcdef01234567",
                "build_id": "ci-20260513-002",
                "generator_version": "wiki-builder/2.3.1",
                "parameters": {"llm_model": "example-model-2026-04", "substrate": "cpu"},
            }

            m0 = writer.build_manifest(
                created_by="ci",
                sequence=0,
                blobs=blobs,
                provenance=provenance,
                parent_manifest_hash=None,
            )
            a0 = writer.write_manifest(m0)

            m1 = writer.build_manifest(
                created_by="ci",
                sequence=1,
                blobs=blobs,
                provenance=provenance,
                parent_manifest_hash=a0.manifest_hash,
            )
            a1 = writer.write_manifest(m1)

            self.assertEqual(a1.manifest["manifest"]["parent_manifest"]["hash"], a0.manifest_hash)
            self.assertEqual([b["path"] for b in a1.manifest["manifest"]["blobs"]], ["wiki/a.md", "wiki/z.md"])
            self.assertTrue(a0.manifest_path.exists())
            self.assertTrue(a1.manifest_path.exists())


if __name__ == "__main__":
    unittest.main()
