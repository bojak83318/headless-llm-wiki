from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class CanonicalizationError(ValueError):
    pass


def _canonical_number(value: int | float) -> str:
    if isinstance(value, bool):
        raise CanonicalizationError("Booleans are not numbers in JCS")
    if isinstance(value, int):
        return str(value)
    if not math.isfinite(value):
        raise CanonicalizationError("Non-finite numbers are not allowed in JCS")
    return format(value, ".15g")


def _canonicalize(obj: Any) -> str:
    if obj is None:
        return "null"
    if obj is True:
        return "true"
    if obj is False:
        return "false"
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        return _canonical_number(obj)
    if isinstance(obj, str):
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if isinstance(obj, list):
        return "[" + ",".join(_canonicalize(item) for item in obj) + "]"
    if isinstance(obj, dict):
        keys = sorted(obj.keys())
        chunks = []
        for key in keys:
            if not isinstance(key, str):
                raise CanonicalizationError("JSON object keys must be strings")
            chunks.append(json.dumps(key, ensure_ascii=False, separators=(",", ":")) + ":" + _canonicalize(obj[key]))
        return "{" + ",".join(chunks) + "}"
    raise CanonicalizationError(f"Unsupported JSON type for JCS: {type(obj)!r}")


def canonicalize_json(value: Any) -> bytes:
    """Serialize JSON as canonical UTF-8 bytes using RFC 8785-compatible ordering/encoding."""
    return _canonicalize(value).encode("utf-8")


@dataclass(frozen=True)
class ManifestArtifact:
    manifest: dict[str, Any]
    canonical_bytes: bytes
    manifest_hash: str
    manifest_path: Path


class ManifestWriter:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.manifests_dir = self.root / "manifests"
        self.manifests_dir.mkdir(parents=True, exist_ok=True)

    def build_manifest(
        self,
        *,
        created_by: str,
        sequence: int,
        blobs: list[dict[str, Any]],
        provenance: dict[str, Any],
        parent_manifest_hash: str | None,
        manifest_id: str | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        if sequence < 0:
            raise ValueError("sequence must be >= 0")

        manifest_obj: dict[str, Any] = {
            "schema_version": "1.0.0",
            "manifest": {
                "created_at": created_at or dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                "created_by": created_by,
                "sequence": sequence,
                "parent_manifest": (
                    None
                    if parent_manifest_hash is None
                    else {"algo": "sha256", "hash": parent_manifest_hash}
                ),
                "blobs": self._normalize_blobs(blobs),
                "provenance": self._normalize_provenance(provenance),
            },
        }
        if manifest_id:
            manifest_obj["manifest"]["id"] = manifest_id
        return manifest_obj

    def write_manifest(self, manifest_obj: dict[str, Any]) -> ManifestArtifact:
        canonical = canonicalize_json(manifest_obj)
        manifest_hash = hashlib.sha256(canonical).hexdigest()

        target_dir = self.manifests_dir / manifest_hash
        target_dir.mkdir(parents=True, exist_ok=True)

        final_path = target_dir / "manifest.json"
        tmp_path = target_dir / "manifest.json.tmp"

        with tmp_path.open("wb") as f:
            f.write(canonical)
            f.flush()
            os_fsync(f)

        os_replace(tmp_path, final_path)
        fsync_dir(target_dir)
        fsync_dir(self.manifests_dir)

        return ManifestArtifact(
            manifest=manifest_obj,
            canonical_bytes=canonical,
            manifest_hash=manifest_hash,
            manifest_path=final_path,
        )

    @staticmethod
    def _normalize_blobs(blobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        paths: set[str] = set()
        normalized: list[dict[str, Any]] = []
        for blob in blobs:
            path = blob["path"]
            if path in paths:
                raise ValueError(f"Duplicate blob path in snapshot: {path}")
            paths.add(path)

            entry = {
                "path": path,
                "algo": blob.get("algo", "sha256"),
                "hash": blob["hash"],
                "size": int(blob["size"]),
            }
            if "media_type" in blob and blob["media_type"] is not None:
                entry["media_type"] = blob["media_type"]
            entry["encoding"] = blob.get("encoding", "identity")
            normalized.append(entry)

        normalized.sort(key=lambda x: x["path"])
        return normalized

    @staticmethod
    def _normalize_provenance(provenance: dict[str, Any]) -> dict[str, Any]:
        required = ["source_system", "source_repo", "source_commit", "build_id", "generator_version"]
        missing = [field for field in required if field not in provenance or provenance[field] in (None, "")]
        if missing:
            raise ValueError(f"Missing required provenance fields: {', '.join(missing)}")
        return dict(provenance)


def os_fsync(handle: Any) -> None:
    import os

    os.fsync(handle.fileno())


def os_replace(src: Path, dst: Path) -> None:
    import os

    os.replace(src, dst)


def fsync_dir(path: Path) -> None:
    import os

    flags = getattr(os, "O_RDONLY", 0)
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
