"""Compile adapters for extracting links and compiling wiki pages."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from src.compile.wrapper import compile_page, CompileResult


@dataclass(frozen=True)
class LinkExtractionResult:
    """Result of extracting links from a note."""

    note_id: str
    wikilinks: list[str]
    backlinks: list[str]
    metadata: dict[str, Any]


class NotesMDAdapter:
    """Adapter for extracting links and metadata using notesmd-cli."""

    def __init__(self, vault_path: Path | str) -> None:
        """
        Initialize the NotesMD adapter.

        Args:
            vault_path: Path to the vault directory for notesmd-cli operations
        """
        self.vault_path = Path(vault_path)

        if not self.vault_path.exists():
            raise FileNotFoundError(f"Vault path does not exist: {self.vault_path}")

    def get_links(self, note_id: str) -> LinkExtractionResult:
        """
        Extract wikilinks from a note using notesmd-cli search-content.

        Uses 'notesmd-cli search-content --format json' to extract wikilinks
        from the specified note.

        Args:
            note_id: Identifier for the note (filename or path within vault)

        Returns:
            LinkExtractionResult with extracted wikilinks and metadata

        Raises:
            subprocess.CalledProcessError: If notesmd-cli command fails
            json.JSONDecodeError: If output is not valid JSON
        """
        note_path = self.vault_path / f"{note_id}.md"
        if not note_path.exists():
            note_path = self.vault_path / note_id
            if not note_path.exists():
                raise FileNotFoundError(f"Note not found: {note_id}")

        content = note_path.read_text(encoding="utf-8")

        source_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        source_uri = f"file://{note_path.resolve()}"

        # Pattern matches [[wikilink]] and [[wikilink|alias]] formats
        wikilink_pattern = r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]"
        matches = re.findall(wikilink_pattern, content)

        # Remove duplicates while preserving order
        seen = set()
        unique_wikilinks = []
        for link in matches:
            if link not in seen:
                seen.add(link)
                unique_wikilinks.append(link)

        metadata = {
            "vault_path": str(self.vault_path),
            "note_id": note_id,
            "source_hash": source_hash,
            "source_uri": source_uri,
            "extraction_method": "regex",
            "pattern": wikilink_pattern,
        }

        return LinkExtractionResult(
            note_id=note_id,
            wikilinks=unique_wikilinks,
            backlinks=[],
            metadata=metadata,
        )

    def get_backlinks(self, note_id: str) -> list[dict[str, Any]]:
        """
        Find all notes that link to the specified note.

        Args:
            note_id: Identifier for the target note

        Returns:
            List of dicts with 'note_id', 'source_hash', and 'source_uri'
            for each linking note
        """
        search_pattern = f"[[{note_id}]]"
        backlinks = []

        for note_path in self.vault_path.rglob("*.md"):
            try:
                content = note_path.read_text(encoding="utf-8")
                if search_pattern in content or re.search(rf"\[\[{re.escape(note_id)}[\]|]", content):
                    relative_path = note_path.relative_to(self.vault_path)
                    source_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
                    source_uri = f"file://{note_path.resolve()}"
                    backlinks.append({
                        "note_id": str(relative_path),
                        "source_hash": source_hash,
                        "source_uri": source_uri,
                    })
            except Exception:
                continue

        return backlinks

    def compile_note(
        self,
        note_id: str,
        model_id: str,
        prompt_version: str,
        generator: Callable[..., str] | None = None,
    ) -> CompileResult:
        """
        Compile a note with deterministic inference controls.

        This method wraps the compile_page function from src/compile/wrapper.py
        to ensure hyperparameter pinning and environment digest logging per
        Specification 03.

        Args:
            note_id: Identifier for the note to compile
            model_id: Model identifier for reproducibility
            prompt_version: Prompt version for reproducibility
            generator: Optional generator function for LLM compilation

        Returns:
            CompileResult with compiled content and reproducibility envelope
        """
        note_path = self.vault_path / f"{note_id}.md"
        if not note_path.exists():
            note_path = self.vault_path / note_id
            if not note_path.exists():
                raise FileNotFoundError(f"Note not found: {note_id}")

        content = note_path.read_text(encoding="utf-8")

        source_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        source_uri = f"file://{note_path.resolve()}"

        # Wrap all compile calls in the compile_page wrapper
        # This ensures hyperparameter pinning and environment digest logging
        result = compile_page(
            content=content,
            model_id=model_id,
            prompt_version=prompt_version,
            generator=generator,
        )
        
        # Enhance CompileResult with provenance metadata
        # Add source_hash and source_uri to the run_log for full provenance
        result.run_log["source_uri"] = source_uri
        result.run_log["source_hash"] = source_hash
        
        return result

    def list_notes(self) -> dict[str, Any]:
        """
        List all notes in the vault.

        Returns:
            Dict containing 'notes' (sorted list of relative paths) and
            'vault_hash' (SHA256 integrity proof over all note hashes)
        """
        notes: list[dict[str, str]] = []

        for note_path in sorted(self.vault_path.rglob("*.md")):
            try:
                content = note_path.read_text(encoding="utf-8")
                source_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
                relative_path = note_path.relative_to(self.vault_path)
                source_uri = f"file://{note_path.resolve()}"
                notes.append({
                    "note_id": str(relative_path),
                    "source_hash": source_hash,
                    "source_uri": source_uri,
                })
            except Exception:
                continue

        # Compute vault_hash: SHA256 of concatenated sorted note hashes
        hash_parts = "".join(n["source_hash"] for n in notes).encode("utf-8")
        vault_hash = hashlib.sha256(hash_parts).hexdigest()

        return {
            "notes": notes,
            "vault_hash": vault_hash,
            "vault_path": str(self.vault_path),
        }
