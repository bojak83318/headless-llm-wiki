from __future__ import annotations

import re
from dataclasses import dataclass


class OwnershipValidationError(ValueError):
    pass


_MARKER_LINE_RE = re.compile(
    rb'^[ \t]*<!-- OWNERSHIP:(HUMAN|AGENT):(START|END) id="([^"\r\n]+)" -->[ \t]*(?:\r?\n)?$'
)


@dataclass(frozen=True)
class OwnershipBlock:
    owner: str
    block_id: str
    start: int
    end: int


def _parse_ownership_blocks(document: bytes) -> list[OwnershipBlock]:
    lines = document.splitlines(keepends=True)
    offset = 0
    blocks: list[OwnershipBlock] = []

    open_owner: str | None = None
    open_id: str | None = None
    open_start: int | None = None
    seen_ids: set[str] = set()

    for line in lines:
        marker_match = _MARKER_LINE_RE.match(line)

        if b"OWNERSHIP:" in line and marker_match is None:
            raise OwnershipValidationError("Malformed ownership marker line detected")

        if marker_match is not None:
            owner = marker_match.group(1).decode("ascii")
            side = marker_match.group(2).decode("ascii")
            block_id = marker_match.group(3).decode("utf-8")

            if side == "START":
                if block_id in seen_ids:
                    raise OwnershipValidationError(f"Duplicate ownership id: {block_id}")
                if open_owner is not None:
                    raise OwnershipValidationError("Nested/overlapping ownership blocks are not allowed")

                seen_ids.add(block_id)
                open_owner = owner
                open_id = block_id
                open_start = offset
            else:
                if open_owner is None or open_id is None or open_start is None:
                    raise OwnershipValidationError("Ownership END marker without matching START")
                if owner != open_owner or block_id != open_id:
                    raise OwnershipValidationError(
                        f"Ownership END marker mismatch: expected {open_owner}:{open_id}, got {owner}:{block_id}"
                    )

                blocks.append(
                    OwnershipBlock(
                        owner=owner,
                        block_id=block_id,
                        start=open_start,
                        end=offset + len(line),
                    )
                )
                open_owner = None
                open_id = None
                open_start = None

        offset += len(line)

    if open_owner is not None:
        raise OwnershipValidationError("Unclosed ownership START marker")

    return blocks


def extract_human_blocks(document: bytes) -> dict[str, bytes]:
    """Extract HUMAN ownership blocks as exact byte slices (inclusive markers)."""

    blocks = _parse_ownership_blocks(document)
    human_blocks: dict[str, bytes] = {}

    for block in blocks:
        if block.owner == "HUMAN":
            human_blocks[block.block_id] = document[block.start : block.end]

    return human_blocks


def reinsert_human_blocks(compiled_document: bytes, human_blocks: dict[str, bytes]) -> bytes:
    """Reinsert HUMAN raw slices by id into compiled document marker ranges."""

    blocks = _parse_ownership_blocks(compiled_document)
    compiled_human_ranges = {
        block.block_id: (block.start, block.end)
        for block in blocks
        if block.owner == "HUMAN"
    }

    missing_ids = [block_id for block_id in human_blocks if block_id not in compiled_human_ranges]
    if missing_ids:
        raise OwnershipValidationError(f"Missing HUMAN block markers in compiled document: {missing_ids}")

    ordered = sorted(
        ((block_id, compiled_human_ranges[block_id]) for block_id in human_blocks),
        key=lambda item: item[1][0],
    )

    out = bytearray()
    cursor = 0

    for block_id, (start, end) in ordered:
        out.extend(compiled_document[cursor:start])
        out.extend(human_blocks[block_id])
        cursor = end

    out.extend(compiled_document[cursor:])
    return bytes(out)


def merge_preserving_human_blocks(original_document: bytes, recompiled_document: bytes) -> bytes:
    """Extract HUMAN blocks from original, then reinsert by id into recompiled output."""

    human_blocks = extract_human_blocks(original_document)
    return reinsert_human_blocks(recompiled_document, human_blocks)
