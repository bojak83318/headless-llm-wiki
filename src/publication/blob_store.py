from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class BlobRecord:
    algo: str
    hash: str
    size: int
    object_path: Path


class BlobStore:
    """Append-only content-addressed blob store with durable atomic writes."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.objects_dir = self.root / "objects" / "sha256"
        self.objects_dir.mkdir(parents=True, exist_ok=True)

    def put_bytes(self, data: bytes) -> BlobRecord:
        digest = hashlib.sha256(data).hexdigest()
        final_path = self.objects_dir / digest
        if final_path.exists():
            return BlobRecord(algo="sha256", hash=digest, size=final_path.stat().st_size, object_path=final_path)

        fd, tmp_name = tempfile.mkstemp(prefix=f"{digest}.", suffix=".tmp", dir=self.objects_dir)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())

            try:
                os.replace(tmp_path, final_path)
            except FileExistsError:
                tmp_path.unlink(missing_ok=True)

            self._fsync_dir(self.objects_dir)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        return BlobRecord(algo="sha256", hash=digest, size=len(data), object_path=final_path)

    def put_file(self, source: Path | str) -> BlobRecord:
        source_path = Path(source)
        h = hashlib.sha256()
        size = 0
        with source_path.open("rb") as handle:
            while True:
                chunk = handle.read(CHUNK_SIZE)
                if not chunk:
                    break
                h.update(chunk)
                size += len(chunk)
        digest = h.hexdigest()
        final_path = self.objects_dir / digest
        if final_path.exists():
            return BlobRecord(algo="sha256", hash=digest, size=final_path.stat().st_size, object_path=final_path)

        fd, tmp_name = tempfile.mkstemp(prefix=f"{digest}.", suffix=".tmp", dir=self.objects_dir)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out_handle, source_path.open("rb") as in_handle:
                while True:
                    chunk = in_handle.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    out_handle.write(chunk)
                out_handle.flush()
                os.fsync(out_handle.fileno())

            try:
                os.replace(tmp_path, final_path)
            except FileExistsError:
                tmp_path.unlink(missing_ok=True)

            self._fsync_dir(self.objects_dir)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        return BlobRecord(algo="sha256", hash=digest, size=size, object_path=final_path)

    @staticmethod
    def verify_bytes(data: bytes, expected_hash: str) -> bool:
        return hashlib.sha256(data).hexdigest() == expected_hash

    @staticmethod
    def _fsync_dir(path: Path) -> None:
        flags = getattr(os, "O_RDONLY", 0)
        if hasattr(os, "O_DIRECTORY"):
            flags |= os.O_DIRECTORY
        fd = os.open(path, flags)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
