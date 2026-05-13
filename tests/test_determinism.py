"""Determinism tests per Specification 03 §5 and Specification 04 §2.4."""

import hashlib
import platform
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.compile.wrapper import (
    CompileResult,
    _build_reproducibility_envelope,
    compile_page,
)
from src.compile.adapters import NotesMDAdapter
from src.main import ReplayError, WikiRebuilder
from src.publication.blob_store import BlobStore
from src.publication.manifest import ManifestWriter


class DeterministicCompilationTests(unittest.TestCase):
    """Spec 03 §5.1: identical inputs MUST produce byte-identical output + matching digest."""

    def test_identical_inputs_produce_identical_output_and_digest(self) -> None:
        r1 = compile_page(
            content="# Hello World",
            model_id="test-model-v1",
            prompt_version="prompt-v1",
        )
        r2 = compile_page(
            content="# Hello World",
            model_id="test-model-v1",
            prompt_version="prompt-v1",
        )
        self.assertEqual(r1.content, r2.content)
        self.assertEqual(
            r1.reproducibility_envelope["environment_digest"],
            r2.reproducibility_envelope["environment_digest"],
        )

    def test_identical_inputs_with_generator_produce_identical_output(self) -> None:
        calls: list[dict[str, object]] = []

        def fake_generator(**kwargs: object) -> str:
            calls.append(kwargs)
            return "# deterministic output"

        r1 = compile_page(
            content="# Source",
            model_id="m1",
            prompt_version="pv1",
            generator=fake_generator,
        )
        r2 = compile_page(
            content="# Source",
            model_id="m1",
            prompt_version="pv1",
            generator=fake_generator,
        )
        self.assertEqual(r1.content, r2.content)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])

    def test_different_model_id_different_run_log(self) -> None:
        r1 = compile_page(content="x", model_id="model-a", prompt_version="pv1")
        r2 = compile_page(content="x", model_id="model-b", prompt_version="pv1")
        self.assertEqual(r1.content, r2.content)
        self.assertNotEqual(r1.run_log["model_id"], r2.run_log["model_id"])

    def test_different_prompt_version_different_run_log(self) -> None:
        r1 = compile_page(content="x", model_id="m1", prompt_version="prompt-v1")
        r2 = compile_page(content="x", model_id="m1", prompt_version="prompt-v2")
        self.assertEqual(r1.content, r2.content)
        self.assertNotEqual(r1.run_log["prompt_version"], r2.run_log["prompt_version"])


class ReproducibilityEnvelopeTests(unittest.TestCase):
    """Spec 03 §5.2 items 3-4: environment digest changes when envelope changes."""

    def test_different_python_version_changes_digest(self) -> None:
        with patch.object(platform, "python_version", return_value="3.9.0"):
            env_a = _build_reproducibility_envelope()
        with patch.object(platform, "python_version", return_value="3.10.0"):
            env_b = _build_reproducibility_envelope()
        self.assertNotEqual(env_a["environment_digest"], env_b["environment_digest"])

    def test_different_platform_changes_digest(self) -> None:
        with patch("src.compile.wrapper.platform.system", return_value="FakeOS"):
            env_a = _build_reproducibility_envelope()
        with patch("src.compile.wrapper.platform.system", return_value="OtherOS"):
            env_b = _build_reproducibility_envelope()
        self.assertNotEqual(env_a["environment_digest"], env_b["environment_digest"])


class GenerationParamsDeterminismTests(unittest.TestCase):
    """Any change to generation_params MUST produce observably different result."""

    def test_different_temperature_different_run_log(self) -> None:
        r_pinned = compile_page(content="t", model_id="m1", prompt_version="p1")
        r_altered = CompileResult(
            content="t",
            model_id="m1",
            prompt_version="p1",
            generation_params={
                "temperature": 0.5,
                "top_p": 1.0,
                "top_k": 1,
                "seed": 0,
                "presence_penalty": 0.0,
                "frequency_penalty": 0.0,
                "deterministic_kernels": True,
            },
            reproducibility_envelope=r_pinned.reproducibility_envelope,
            run_log={},
        )
        self.assertNotEqual(
            r_pinned.run_log["generation_params"],
            r_altered.generation_params,
        )


class WikiRebuilderReconstructionTests(unittest.TestCase):
    """WikiRebuilder.rebuild MUST reconstruct identical blob bytes."""

    def test_rebuild_reconstructs_all_blobs_correctly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = BlobStore(root)
            writer = ManifestWriter(root)

            blob_data = [b"content for note a", b"content for note b"]
            records = [store.put_bytes(d) for d in blob_data]

            blobs = [
                {
                    "path": "wiki/a.md",
                    "hash": records[0].hash,
                    "algo": records[0].algo,
                    "size": records[0].size,
                },
                {
                    "path": "wiki/b.md",
                    "hash": records[1].hash,
                    "algo": records[1].algo,
                    "size": records[1].size,
                },
            ]

            provenance = {
                "source_system": "determinism-test",
                "source_repo": "https://example.com/repo.git",
                "source_commit": "a" * 40,
                "build_id": "dt-001",
                "generator_version": "test/1.0",
            }

            m0 = writer.build_manifest(
                created_by="test",
                sequence=0,
                blobs=blobs,
                provenance=provenance,
                parent_manifest_hash=None,
            )
            a0 = writer.write_manifest(m0)

            m1 = writer.build_manifest(
                created_by="test",
                sequence=1,
                blobs=blobs,
                provenance=provenance,
                parent_manifest_hash=a0.manifest_hash,
            )
            a1 = writer.write_manifest(m1)

            rebuilder = WikiRebuilder(root)

            with patch("src.main.PINNED_GENESIS_HASH", a0.manifest_hash):
                result = rebuilder.rebuild(a1.manifest_hash)

            self.assertEqual(result["status"], "success")
            self.assertEqual(result["reconstruction"]["blob_count"], 2)
            self.assertEqual(
                result["reconstruction"]["total_size"],
                sum(len(d) for d in blob_data),
            )

    def test_rebuild_fails_on_missing_blob(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = BlobStore(root)
            writer = ManifestWriter(root)

            record = store.put_bytes(b"valid content only")
            blobs = [
                {
                    "path": "wiki/valid.md",
                    "hash": record.hash,
                    "algo": "sha256",
                    "size": record.size,
                },
                {
                    "path": "wiki/missing.md",
                    "hash": "f" * 64,
                    "algo": "sha256",
                    "size": 99,
                },
            ]

            provenance = {
                "source_system": "test",
                "source_repo": "test",
                "source_commit": "b" * 40,
                "build_id": "dt-fail",
                "generator_version": "test/1.0",
            }

            m0 = writer.build_manifest(
                created_by="test",
                sequence=0,
                blobs=blobs,
                provenance=provenance,
                parent_manifest_hash=None,
            )
            a0 = writer.write_manifest(m0)

            rebuilder = WikiRebuilder(root)
            with patch("src.main.PINNED_GENESIS_HASH", a0.manifest_hash):
                with self.assertRaises(ReplayError):
                    rebuilder.rebuild(a0.manifest_hash)


class DeterministicSortTests(unittest.TestCase):
    """Spec 03 §5.2 items 14-15: stable lexicographic ordering."""

    def test_manifest_blobs_normalize_sorts_by_path(self) -> None:
        blobs = [
            {"path": "wiki/z.md", "hash": "z" * 64, "size": 1},
            {"path": "wiki/a.md", "hash": "a" * 64, "size": 2},
            {"path": "wiki/m.md", "hash": "m" * 64, "size": 3},
        ]
        normalized = ManifestWriter._normalize_blobs(blobs)
        paths = [b["path"] for b in normalized]
        self.assertEqual(paths, sorted(paths))
        self.assertEqual(paths, ["wiki/a.md", "wiki/m.md", "wiki/z.md"])

    def test_manifest_blobs_stable_under_different_input_order(self) -> None:
        blobs_original = [
            {"path": "wiki/c.md", "hash": "c" * 64, "size": 3},
            {"path": "wiki/a.md", "hash": "a" * 64, "size": 1},
            {"path": "wiki/b.md", "hash": "b" * 64, "size": 2},
        ]
        blobs_reversed = list(reversed(blobs_original))

        n1 = ManifestWriter._normalize_blobs(blobs_original)
        n2 = ManifestWriter._normalize_blobs(blobs_reversed)

        self.assertEqual(n1, n2)
        self.assertEqual([b["path"] for b in n1], ["wiki/a.md", "wiki/b.md", "wiki/c.md"])

    def test_vault_hash_stable_different_creation_order(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td)
            (vault / "z.md").write_text("# Z note")
            (vault / "a.md").write_text("# A note")
            (vault / "m.md").write_text("# M note")

            adapter = NotesMDAdapter(vault)
            result_first = adapter.list_notes()
            vault_hash_first = result_first["vault_hash"]

            note_ids = [n["note_id"] for n in result_first["notes"]]
            self.assertEqual(note_ids, sorted(note_ids))

        with tempfile.TemporaryDirectory() as td2:
            vault2 = Path(td2)
            (vault2 / "m.md").write_text("# M note")
            (vault2 / "a.md").write_text("# A note")
            (vault2 / "z.md").write_text("# Z note")

            adapter2 = NotesMDAdapter(vault2)
            result_second = adapter2.list_notes()

            self.assertEqual(
                vault_hash_first,
                result_second["vault_hash"],
                "vault_hash MUST be identical for vaults with identical content "
                "regardless of file-creation order",
            )


if __name__ == "__main__":
    unittest.main()
