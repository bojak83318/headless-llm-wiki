from __future__ import annotations

import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


ALLOWED_DOMAINS = frozenset(
    {
        "docs.python.org",
        "en.wikipedia.org",
        "example.org",
    }
)

ALLOWED_MIME_TYPES = frozenset(
    {
        "application/json",
        "application/pdf",
        "image/gif",
        "image/jpeg",
        "image/png",
        "text/html",
        "text/plain",
    }
)

MAX_INBOUND_BYTES = 8 * 1024 * 1024
MAX_NORMALIZED_BYTES = 16 * 1024 * 1024


class PolicyViolation(ValueError):
    """Raised when ingestion policy checks fail."""


@dataclass(frozen=True)
class StagedArtifact:
    artifact_id: str
    path: Path
    size: int


for _domain in ALLOWED_DOMAINS:
    if "*" in _domain:
        raise RuntimeError("Domain allowlist must not contain wildcards")

for _mime in ALLOWED_MIME_TYPES:
    if "*" in _mime:
        raise RuntimeError("MIME allowlist must not contain wildcards")


def _normalize_mime(value: str | None) -> str:
    if value is None:
        raise PolicyViolation("Missing MIME header")
    base = value.split(";", 1)[0].strip().lower()
    if not base:
        raise PolicyViolation("Empty MIME header")
    return base


def sniff_mime(data: bytes) -> str:
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"

    prefix = data.lstrip()[:128].lower()
    if prefix.startswith(b"<!doctype html") or prefix.startswith(b"<html"):
        return "text/html"

    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PolicyViolation("Unable to infer MIME type from magic bytes") from exc

    stripped = data.lstrip()
    if stripped.startswith(b"{") or stripped.startswith(b"["):
        return "application/json"
    return "text/plain"


def validate_source(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise PolicyViolation("Source URL must use http or https")
    if not parsed.netloc:
        raise PolicyViolation("Source URL must be fully qualified")

    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        raise PolicyViolation("Source URL must include a hostname")
    if host not in ALLOWED_DOMAINS:
        raise PolicyViolation("Source domain is not allowlisted")
    return host


def validate_normalized_size(size_bytes: int) -> None:
    if size_bytes < 0:
        raise PolicyViolation("Normalized size cannot be negative")
    if size_bytes > MAX_NORMALIZED_BYTES:
        raise PolicyViolation("Normalized artifact size exceeds policy")


def validate_artifact(data: bytes, header_mime: str) -> str:
    if len(data) > MAX_INBOUND_BYTES:
        raise PolicyViolation("Inbound artifact size exceeds policy")

    header = _normalize_mime(header_mime)
    sniffed = sniff_mime(data)

    if header not in ALLOWED_MIME_TYPES:
        raise PolicyViolation("Header MIME type is not allowlisted")
    if sniffed not in ALLOWED_MIME_TYPES:
        raise PolicyViolation("Sniffed MIME type is not allowlisted")
    if sniffed != header:
        raise PolicyViolation("MIME mismatch between header and magic-byte sniffing")

    return sniffed


class QuarantineBuffer:
    """Locally stages untrusted artifacts until explicit policy validation passes."""

    def __init__(self, root: Path | str | None = None) -> None:
        if root is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="ingestion-quarantine-")
            self.root = Path(self._tmp.name)
        else:
            self._tmp = None
            self.root = Path(root)
            self.root.mkdir(parents=True, exist_ok=True)

    def stage(self, data: bytes) -> StagedArtifact:
        if len(data) > MAX_INBOUND_BYTES:
            raise PolicyViolation("Inbound artifact size exceeds policy")

        artifact_id = uuid.uuid4().hex
        path = self.root / f"{artifact_id}.bin"
        path.write_bytes(data)
        return StagedArtifact(artifact_id=artifact_id, path=path, size=len(data))

    def read(self, artifact_id: str) -> bytes:
        path = self.root / f"{artifact_id}.bin"
        if not path.exists():
            raise PolicyViolation("Staged artifact not found")
        return path.read_bytes()

    def validate(self, artifact_id: str, header_mime: str, normalized_size: int) -> str:
        data = self.read(artifact_id)
        sniffed = validate_artifact(data, header_mime)
        validate_normalized_size(normalized_size)
        return sniffed

    def discard(self, artifact_id: str) -> None:
        path = self.root / f"{artifact_id}.bin"
        path.unlink(missing_ok=True)
