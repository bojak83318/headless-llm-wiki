import unittest

from src.compile.ownership import (
    OwnershipValidationError,
    extract_human_blocks,
    merge_preserving_human_blocks,
)


class OwnershipMergeTests(unittest.TestCase):
    def test_extract_and_merge_preserve_human_block_bytes_exactly(self) -> None:
        original = (
            b"# Title\r\n"
            b"\r\n"
            b"<!-- OWNERSHIP:HUMAN:START id=\"intro\" -->\r\n"
            b"Human line A   \r\n"
            b"\tHuman line B\r\n"
            b"<!-- OWNERSHIP:HUMAN:END id=\"intro\" -->\r\n"
            b"\r\n"
            b"<!-- OWNERSHIP:AGENT:START id=\"summary\" -->\r\n"
            b"Old summary\r\n"
            b"<!-- OWNERSHIP:AGENT:END id=\"summary\" -->\r\n"
        )

        recompiled = (
            b"# Title\n"
            b"\n"
            b"<!-- OWNERSHIP:HUMAN:START id=\"intro\" -->\n"
            b"THIS SHOULD BE REPLACED\n"
            b"<!-- OWNERSHIP:HUMAN:END id=\"intro\" -->\n"
            b"\n"
            b"<!-- OWNERSHIP:AGENT:START id=\"summary\" -->\n"
            b"New summary\n"
            b"<!-- OWNERSHIP:AGENT:END id=\"summary\" -->\n"
        )

        extracted = extract_human_blocks(original)
        merged = merge_preserving_human_blocks(original, recompiled)

        self.assertIn("intro", extracted)
        self.assertIn(extracted["intro"], merged)
        self.assertIn(b"New summary\n", merged)

    def test_validation_fails_closed_on_duplicate_id(self) -> None:
        malformed = (
            b"<!-- OWNERSHIP:HUMAN:START id=\"dup\" -->\n"
            b"a\n"
            b"<!-- OWNERSHIP:HUMAN:END id=\"dup\" -->\n"
            b"<!-- OWNERSHIP:AGENT:START id=\"dup\" -->\n"
            b"b\n"
            b"<!-- OWNERSHIP:AGENT:END id=\"dup\" -->\n"
        )

        with self.assertRaises(OwnershipValidationError):
            extract_human_blocks(malformed)

    def test_validation_fails_closed_on_overlapping_blocks(self) -> None:
        malformed = (
            b"<!-- OWNERSHIP:HUMAN:START id=\"a\" -->\n"
            b"<!-- OWNERSHIP:AGENT:START id=\"b\" -->\n"
            b"x\n"
            b"<!-- OWNERSHIP:AGENT:END id=\"b\" -->\n"
            b"<!-- OWNERSHIP:HUMAN:END id=\"a\" -->\n"
        )

        with self.assertRaises(OwnershipValidationError):
            extract_human_blocks(malformed)

    def test_validation_fails_closed_on_malformed_marker(self) -> None:
        malformed = b"<!-- OWNERSHIP:HUMAN:START intro -->\n"

        with self.assertRaises(OwnershipValidationError):
            extract_human_blocks(malformed)


if __name__ == "__main__":
    unittest.main()
