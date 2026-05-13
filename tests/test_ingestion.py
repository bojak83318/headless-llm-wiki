import tempfile
import unittest

from src.ingestion import security
from src.ingestion.security import PolicyViolation, QuarantineBuffer


class IngestionSourceValidationTests(unittest.TestCase):
    def test_validate_source_allows_exact_domain(self) -> None:
        host = security.validate_source("https://en.wikipedia.org/wiki/Main_Page")
        self.assertEqual(host, "en.wikipedia.org")

    def test_validate_source_rejects_subdomain_wildcard_assumption(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("https://sub.en.wikipedia.org/wiki/Security")

    def test_validate_source_rejects_unlisted_domain(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("https://evil.example.net/payload")


class IngestionArtifactValidationTests(unittest.TestCase):
    def test_validate_artifact_accepts_matching_allowlisted_mime(self) -> None:
        html = b"<!doctype html><html><body>ok</body></html>"
        mime = security.validate_artifact(html, "text/html")
        self.assertEqual(mime, "text/html")

    def test_validate_artifact_rejects_mime_confusion(self) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"x" * 64
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(png, "text/plain")

    def test_validate_artifact_rejects_non_allowlisted_header_mime(self) -> None:
        pdf = b"%PDF-1.7\n%stub"
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(pdf, "application/zip")

    def test_validate_artifact_rejects_inbound_size_over_limit(self) -> None:
        data = b"a" * (security.MAX_INBOUND_BYTES + 1)
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "text/plain")


class QuarantineBufferTests(unittest.TestCase):
    def test_quarantine_buffer_stages_and_validates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            qb = QuarantineBuffer(td)
            staged = qb.stage(b"{\"ok\": true}")
            sniffed = qb.validate(staged.artifact_id, "application/json", normalized_size=100)
            self.assertEqual(sniffed, "application/json")

    def test_quarantine_buffer_fails_closed_on_normalized_size_violation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            qb = QuarantineBuffer(td)
            staged = qb.stage(b"{\"ok\": true}")
            with self.assertRaises(PolicyViolation):
                qb.validate(
                    staged.artifact_id,
                    "application/json",
                    normalized_size=security.MAX_NORMALIZED_BYTES + 1,
                )


if __name__ == "__main__":
    unittest.main()
