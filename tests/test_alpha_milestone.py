"""Test script to verify CLI tools and adapter functionality."""

import subprocess
import sys
import tempfile
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.compile.adapters import NotesMDAdapter
from src.ingestion.adapters import ObsidianAdapter
from src.publication.blob_store import BlobStore


def test_cli_tools():
    """Test that CLI tools are installed and working."""
    print("=" * 60)
    print("Testing CLI Tools Installation")
    print("=" * 60)

    # Test obsidian-headless
    try:
        result = subprocess.run(["ob", "--version"], capture_output=True, text=True, check=True)
        print(f"✓ obsidian-headless installed: {result.stdout.strip()}")
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        print(f"✗ obsidian-headless not working: {e}")
        return False

    # Test notesmd-cli
    try:
        result = subprocess.run(["notesmd-cli", "--version"], capture_output=True, text=True, check=True)
        print(f"✓ notesmd-cli installed: {result.stdout.strip()}")
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        print(f"✗ notesmd-cli not working: {e}")
        return False

    print()
    return True


def test_obsidian_adapter():
    """Test ObsidianAdapter basic functionality."""
    print("=" * 60)
    print("Testing ObsidianAdapter")
    print("=" * 60)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmppath = Path(tmpdir)
        vault_path = tmppath / "vault"
        repo_root = tmppath / "repo"

        # Create test file
        test_file = tmppath / "test_note.md"
        test_content = "# Test Note\n\nThis is a test note for import.\n"
        test_file.write_text(test_content)

        # Initialize adapter
        blob_store = BlobStore(repo_root)
        adapter = ObsidianAdapter(vault_path, blob_store)

        print(f"✓ ObsidianAdapter initialized")
        print(f"  Vault: {vault_path}")
        print(f"  Repo: {repo_root}")

        # Test import (using local file path with skip_validation for testing)
        try:
            result = adapter.import_note(
                source_uri=str(test_file),
                target_path="notes/test_note.md",
                skip_validation=True  # Skip URL validation for local file testing
            )
            print(f"✓ Note imported successfully")
            print(f"  Blob hash: {result.blob_record.hash}")
            print(f"  Source hash: {result.source_hash}")
            print(f"  Fetched at: {result.fetched_at}")
        except Exception as e:
            print(f"✗ Import failed: {e}")
            return False

    print()
    return True


def test_notesmd_adapter():
    """Test NotesMDAdapter basic functionality."""
    print("=" * 60)
    print("Testing NotesMDAdapter")
    print("=" * 60)

    with tempfile.TemporaryDirectory() as tmpdir:
        vault_path = Path(tmpdir) / "vault"
        vault_path.mkdir()

        # Create test notes with wikilinks
        note1 = vault_path / "note1.md"
        note1.write_text("# Note 1\n\nThis links to [[note2]] and [[note3]].\n")

        note2 = vault_path / "note2.md"
        note2.write_text("# Note 2\n\nThis links back to [[note1]].\n")

        # Initialize adapter
        adapter = NotesMDAdapter(vault_path)
        print(f"✓ NotesMDAdapter initialized")
        print(f"  Vault: {vault_path}")

        # Test compile_note
        try:
            result = adapter.compile_note(
                note_id="note1",
                model_id="test-model",
                prompt_version="v1.0",
                generator=None  # No actual generation
            )
            print(f"✓ Note compiled successfully")
            print(f"  Model: {result.model_id}")
            print(f"  Environment digest: {result.reproducibility_envelope['environment_digest']}")
        except Exception as e:
            print(f"✗ Compile failed: {e}")
            return False

    print()
    return True


def main():
    """Run all tests."""
    print("\n" + "=" * 60)
    print("Alpha Milestone - CLI Tools and Adapters Test Suite")
    print("=" * 60 + "\n")

    results = []

    # Test CLI tools
    results.append(("CLI Tools", test_cli_tools()))

    # Test adapters
    results.append(("ObsidianAdapter", test_obsidian_adapter()))
    results.append(("NotesMDAdapter", test_notesmd_adapter()))

    # Summary
    print("=" * 60)
    print("Test Summary")
    print("=" * 60)

    all_passed = True
    for name, passed in results:
        status = "✓ PASS" if passed else "✗ FAIL"
        print(f"{status}: {name}")
        if not passed:
            all_passed = False

    print()

    if all_passed:
        print("All tests passed! ✓")
        return 0
    else:
        print("Some tests failed. ✗")
        return 1


if __name__ == "__main__":
    sys.exit(main())
