from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Optional


class CompileCache:
    """Simple file-backed cache for compile outputs."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def make_key(
        input_hash: str,
        model_id: str,
        prompt_version: str,
        compiler_version: str,
    ) -> str:
        """Build deterministic cache key from the required tuple."""

        payload = {
            "compiler_version": compiler_version,
            "input_hash": input_hash,
            "model_id": model_id,
            "prompt_version": prompt_version,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    @staticmethod
    def hash_input(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

    def _path_for_key(self, key: str) -> Path:
        return self.root / f"{key}.bin"

    def get(self, key: str) -> Optional[bytes]:
        path = self._path_for_key(key)
        if not path.exists():
            return None
        return path.read_bytes()

    def set(self, key: str, value: bytes) -> None:
        path = self._path_for_key(key)
        path.write_bytes(value)
