"""Adversarial ingestion tests — Beta Milestone.

All tests verify fail-closed behavior: every attack attempt MUST raise
PolicyViolation or SandboxPolicyError.
"""

import json
import os
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from src.ingestion import security
from src.ingestion.sandbox import ALLOWED_SYSCALLS, SandboxPolicyError, run_sandboxed_parser
from src.ingestion.security import MAX_INBOUND_BYTES, PolicyViolation, QuarantineBuffer

# ---------------------------------------------------------------------------
# Syscalls that MUST NOT appear in the 18-entry allowlist
# ---------------------------------------------------------------------------
DANGEROUS_SYSCALLS = {
    "clone", "fork", "vfork", "execve", "execveat",
    "socket", "connect", "bind", "listen", "accept", "accept4",
    "sendto", "recvfrom", "sendmsg", "recvmsg",
    "setsockopt", "getsockopt",
    "open", "creat", "mkdir", "mkdirat", "rmdir", "unlink", "unlinkat",
    "rename", "renameat", "symlink", "symlinkat",
    "link", "linkat", "truncate", "ftruncate",
    "setuid", "setgid", "setresuid", "setresgid", "capset",
    "ptrace", "process_vm_writev", "process_vm_readv",
    "mount", "umount", "umount2", "pivot_root", "chroot", "unshare", "clone3",
    "bpf", "perf_event_open", "kcmp",
    "init_module", "finit_module", "delete_module",
    "add_key", "request_key", "keyctl",
}


# ===================================================================
# SSRF attempts — validate_source
# ===================================================================
class AdversarialSourceValidationTests(unittest.TestCase):
    """SSRF and domain bypass attempts."""

    def test_loopback_ipv4_rejected(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("https://127.0.0.1/admin")

    def test_loopback_ipv6_rejected(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("https://[::1]/admin")

    def test_private_10_rejected(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("https://10.0.0.1/internal")

    def test_private_192_168_rejected(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("https://192.168.1.1/config")

    def test_private_172_rejected(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("https://172.16.0.1/internal")

    def test_link_local_metadata_rejected(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("https://169.254.169.254/latest/meta-data")

    def test_unlisted_domain_rejected(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("https://evil.example.net/payload")

    def test_unlisted_tld_variant_rejected(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("https://en.wikipedia.com/Main_Page")

    def test_http_scheme_allowed(self) -> None:
        host = security.validate_source("http://en.wikipedia.org/wiki/Main_Page")
        self.assertEqual(host, "en.wikipedia.org")

    def test_ftp_scheme_rejected(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("ftp://en.wikipedia.org/file")

    def test_schemeless_url_rejected(self) -> None:
        with self.assertRaises(PolicyViolation):
            security.validate_source("en.wikipedia.org/file")


# ===================================================================
# MIME confusion / content smuggling — validate_artifact
# ===================================================================
class AdversarialMimeConfusionTests(unittest.TestCase):
    """MIME magic-byte mismatch and smuggling attempts."""

    def test_png_bytes_with_text_header(self) -> None:
        data = b"\x89PNG\r\n\x1a\n" + b"x" * 64
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "text/plain")

    def test_pdf_bytes_with_png_header(self) -> None:
        data = b"%PDF-1.7\n%%EOF"
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "image/png")

    def test_html_bytes_with_json_header(self) -> None:
        data = b"<html><body>xss</body></html>"
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "application/json")

    def test_jpeg_bytes_with_html_header(self) -> None:
        data = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01" + b"\x00" * 64
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "text/html")

    def test_gif_bytes_with_pdf_header(self) -> None:
        data = b"GIF89a" + b"\x00" * 64
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "application/pdf")

    def test_json_bytes_with_gif_header(self) -> None:
        data = b'{"key": "value"}'
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "image/gif")

    def test_utf8_text_with_png_header(self) -> None:
        data = b"hello world, just some text"
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "image/png")

    def test_non_utf8_binary_with_text_header(self) -> None:
        data = bytes(range(256))
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "text/plain")

    def test_missing_mime_header_rejected(self) -> None:
        data = b"hello"
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, None)  # type: ignore[arg-type]

    def test_non_allowlisted_header_mime(self) -> None:
        data = b"%PDF-1.7\n%%EOF"
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "application/zip")


# ===================================================================
# Size-limit breaches — validate_artifact & QuarantineBuffer
# ===================================================================
class AdversarialSizeLimitTests(unittest.TestCase):
    """Size limit breach attempts."""

    def test_inbound_exceeds_max(self) -> None:
        data = b"x" * (MAX_INBOUND_BYTES + 1)
        with self.assertRaises(PolicyViolation):
            security.validate_artifact(data, "text/plain")

    def test_inbound_at_max_succeeds(self) -> None:
        data = b"x" * MAX_INBOUND_BYTES
        mime = security.validate_artifact(data, "text/plain")
        self.assertEqual(mime, "text/plain")

    def test_quarantine_stage_exceeds_max(self) -> None:
        data = b"x" * (MAX_INBOUND_BYTES + 1)
        qb = QuarantineBuffer()
        with self.assertRaises(PolicyViolation):
            qb.stage(data)

    def test_quarantine_validate_exceeds_normalized(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            qb = QuarantineBuffer(td)
            staged = qb.stage(b'{"small": "ok"}')
            with self.assertRaises(PolicyViolation):
                qb.validate(
                    staged.artifact_id,
                    "application/json",
                    normalized_size=security.MAX_NORMALIZED_BYTES + 1,
                )


# ===================================================================
# Sandbox escape policy — run_sandboxed_parser
# ===================================================================
class AdversarialSandboxEscapeTests(unittest.TestCase):
    """Sandbox escape and policy violation attempts."""

    # -- static policy checks ----------------------------------------

    def test_allowlist_has_exactly_18_entries(self) -> None:
        self.assertEqual(len(ALLOWED_SYSCALLS), 18)

    def test_allowlist_has_no_duplicates(self) -> None:
        self.assertEqual(len(set(ALLOWED_SYSCALLS)), len(ALLOWED_SYSCALLS))

    def test_allowlist_excludes_dangerous_syscalls(self) -> None:
        for dangerous in sorted(DANGEROUS_SYSCALLS):
            self.assertNotIn(
                dangerous,
                ALLOWED_SYSCALLS,
                f"Dangerous syscall '{dangerous}' MUST be excluded from allowlist",
            )

    # -- input / command validation ----------------------------------

    def test_empty_cmd_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp = root / "in.txt"
            out = root / "out.json"
            inp.write_text("payload")
            with self.assertRaises(SandboxPolicyError):
                run_sandboxed_parser([], inp, out)

    def test_nonexistent_input_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp = root / "missing.txt"
            out = root / "out.json"
            with self.assertRaises(SandboxPolicyError):
                run_sandboxed_parser([sys.executable, "-c", "pass"], inp, out)

    # -- runtime policy enforcement ----------------------------------

    def test_network_policy_env_is_set(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            parser = root / "net_probe.py"
            parser.write_text(
                textwrap.dedent("""
                import json, os, sys
                from pathlib import Path
                out = Path(sys.argv[2])
                out.write_text(json.dumps({"net": os.environ.get("PARSER_SANDBOX_NET")}))
                """).strip() + "\n"
            )
            inp = root / "in.txt"
            out = root / "out.json"
            inp.write_text("payload")
            run_sandboxed_parser([sys.executable, str(parser)], inp, out)
            probe = json.loads(out.read_text())
            self.assertEqual(probe["net"], "deny")

    def test_input_write_denied(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            parser = root / "write_probe.py"
            parser.write_text(
                textwrap.dedent("""
                import json, sys
                from pathlib import Path
                inp = Path(sys.argv[1])
                out = Path(sys.argv[2])
                denied = False
                try:
                    inp.write_text("tamper")
                except Exception:
                    denied = True
                out.write_text(json.dumps({"write_denied": denied}))
                """).strip() + "\n"
            )
            inp = root / "in.txt"
            out = root / "out.json"
            inp.write_text("payload")
            os.chmod(inp, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
            run_sandboxed_parser([sys.executable, str(parser)], inp, out)
            probe = json.loads(out.read_text())
            self.assertTrue(probe["write_denied"])

    def test_rootfs_policy_env_is_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            parser = root / "fs_policy_probe.py"
            parser.write_text(
                textwrap.dedent("""
                import json, os, sys
                from pathlib import Path
                out = Path(sys.argv[2])
                out.write_text(json.dumps({"rootfs": os.environ.get("PARSER_SANDBOX_ROOTFS")}))
                """).strip() + "\n"
            )
            inp = root / "in.txt"
            out = root / "out.json"
            inp.write_text("payload")
            run_sandboxed_parser([sys.executable, str(parser)], inp, out)
            probe = json.loads(out.read_text())
            self.assertEqual(probe["rootfs"], "read-only")

    def test_sandbox_policy_contains_expected_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp = root / "in.txt"
            out = root / "out.json"
            inp.write_text("payload")
            result = run_sandboxed_parser([sys.executable, "-c", "pass"], inp, out)
            self.assertIn("syscall_allowlist", result.policy)
            self.assertEqual(result.policy["network"], "none")
            self.assertEqual(result.policy["capabilities"], "drop_all")


if __name__ == "__main__":
    unittest.main()
