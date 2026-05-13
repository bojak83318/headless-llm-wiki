import json
import os
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from src.ingestion.sandbox import ALLOWED_SYSCALLS, run_sandboxed_parser


class SandboxTests(unittest.TestCase):
    def _write_parser(self, root: Path) -> Path:
        parser_path = root / "parser_probe.py"
        parser_path.write_text(
            textwrap.dedent(
                """
                import json
                import socket
                import sys
                from pathlib import Path

                input_path = Path(sys.argv[1])
                output_path = Path(sys.argv[2])

                network_policy = None
                try:
                    network_policy = __import__("os").environ.get("PARSER_SANDBOX_NET")
                except Exception:
                    network_policy = None

                network_connect_ok = True
                try:
                    sock = socket.create_connection(("127.0.0.1", 9), timeout=0.1)
                    sock.close()
                except Exception:
                    network_connect_ok = False

                input_write_denied = False
                try:
                    input_path.write_text("tamper")
                except Exception:
                    input_write_denied = True

                output_path.write_text(
                    json.dumps(
                        {
                            "network_policy": network_policy,
                            "network_connect_ok": network_connect_ok,
                            "input_write_denied": input_write_denied,
                        },
                        sort_keys=True,
                    )
                )
                """
            ).strip()
            + "\n",
            encoding="utf-8",
        )
        return parser_path

    def test_sandbox_sets_network_denial_policy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            parser_path = self._write_parser(root)
            input_path = root / "in.txt"
            output_path = root / "out.json"
            input_path.write_text("payload", encoding="utf-8")
            os.chmod(input_path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)

            result = run_sandboxed_parser([sys.executable, str(parser_path)], input_path, output_path)

            self.assertEqual(len(ALLOWED_SYSCALLS), 18)
            self.assertEqual(result.policy["network"], "none")
            self.assertIn("syscall_allowlist", result.policy)
            self.assertTrue(output_path.exists())

            probe = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(probe["network_policy"], "deny")

    def test_sandbox_preserves_input_and_scopes_output(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            parser_path = self._write_parser(root)
            input_path = root / "in.txt"
            output_path = root / "nested" / "out.json"
            input_path.write_text("payload", encoding="utf-8")
            os.chmod(input_path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)

            result = run_sandboxed_parser([sys.executable, str(parser_path)], input_path, output_path)

            self.assertEqual(result.returncode, 0)
            self.assertEqual(input_path.read_text(encoding="utf-8"), "payload")

            probe = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertTrue(probe["input_write_denied"])


if __name__ == "__main__":
    unittest.main()
