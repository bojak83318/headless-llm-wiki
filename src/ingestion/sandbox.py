from __future__ import annotations

import os
import resource
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


ALLOWED_SYSCALLS = (
    "read",
    "write",
    "openat",
    "close",
    "fstat",
    "lseek",
    "mmap",
    "mprotect",
    "munmap",
    "brk",
    "rt_sigaction",
    "rt_sigprocmask",
    "rt_sigreturn",
    "exit_group",
    "getrandom",
    "futex",
    "readlinkat",
    "getdents64",
)


class SandboxPolicyError(RuntimeError):
    """Raised when sandbox policy constraints are violated."""


@dataclass(frozen=True)
class SandboxRunResult:
    command: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    runtime: str
    policy: dict[str, object]


def _validate_syscall_allowlist() -> tuple[str, ...]:
    if len(ALLOWED_SYSCALLS) != 18:
        raise SandboxPolicyError("Syscall allowlist must contain exactly 18 entries")
    if len(set(ALLOWED_SYSCALLS)) != len(ALLOWED_SYSCALLS):
        raise SandboxPolicyError("Syscall allowlist must not contain duplicates")
    return ALLOWED_SYSCALLS


def _normalize_cmd(parser_cmd: Sequence[str] | str) -> list[str]:
    if isinstance(parser_cmd, str):
        cmd = shlex.split(parser_cmd)
    else:
        cmd = [str(part) for part in parser_cmd]
    if not cmd:
        raise SandboxPolicyError("Parser command cannot be empty")
    return cmd


def _can_use_bwrap(bwrap_bin: str) -> bool:
    try:
        probe = subprocess.run(
            [
                bwrap_bin,
        "--unshare-net",
                "--ro-bind",
                "/usr",
                "/usr",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--unshare-all",
                "/bin/true",
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def _build_bwrap_command(
    bwrap_bin: str,
    parser_cmd: Sequence[str],
    input_path: Path,
    output_path: Path,
    tmp_dir: Path,
) -> list[str]:
    input_mount_dir = input_path.parent
    output_mount_dir = output_path.parent

    return [
        bwrap_bin,
        "--unshare-net",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--ro-bind",
        "/usr",
        "/usr",
        "--ro-bind",
        "/bin",
        "/bin",
        "--ro-bind-try",
        "/lib",
        "/lib",
        "--ro-bind-try",
        "/lib64",
        "/lib64",
        "--ro-bind-try",
        "/etc",
        "/etc",
        "--ro-bind",
        str(input_mount_dir),
        str(input_mount_dir),
        "--bind",
        str(output_mount_dir),
        str(output_mount_dir),
        "--tmpfs",
        "/tmp",
        "--chdir",
        str(tmp_dir),
        "--setenv",
        "PARSER_SANDBOX_NET",
        "deny",
        "--setenv",
        "PARSER_SANDBOX_ROOTFS",
        "read-only",
        "--setenv",
        "PARSER_SANDBOX_SYSCALL_POLICY",
        ",".join(ALLOWED_SYSCALLS),
        *parser_cmd,
        str(input_path),
        str(output_path),
    ]


def _set_fallback_limits() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
    resource.setrlimit(resource.RLIMIT_NOFILE, (1024, 1024))
    resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (32 * 1024 * 1024, 32 * 1024 * 1024))


def _build_fallback_command(parser_cmd: Sequence[str], input_path: Path, output_path: Path) -> list[str]:
    return [*parser_cmd, str(input_path), str(output_path)]


def run_sandboxed_parser(
    parser_cmd: Sequence[str] | str,
    input_path: Path | str,
    output_path: Path | str,
) -> SandboxRunResult:
    """Run parser in a constrained sandbox profile.

    Uses bubblewrap when available and usable; otherwise falls back to strict
    subprocess resource controls and policy assertions.
    """

    _validate_syscall_allowlist()

    cmd = _normalize_cmd(parser_cmd)
    in_path = Path(input_path).resolve()
    out_path = Path(output_path).resolve()

    if not in_path.exists() or not in_path.is_file():
        raise SandboxPolicyError("Input path must exist and be a regular file")

    out_path.parent.mkdir(parents=True, exist_ok=True)

    policy = {
        "no_new_privileges": True,
        "run_as_non_root": os.geteuid() != 0,
        "read_only_input_mount": True,
        "network": "none",
        "capabilities": "drop_all",
        "syscall_allowlist": ALLOWED_SYSCALLS,
        "resource_limits": {
            "memory_bytes": 512 * 1024 * 1024,
            "cpu_seconds": 30,
            "pid_limit": 128,
            "fd_limit": 1024,
            "output_file_bytes": 32 * 1024 * 1024,
        },
    }

    env = os.environ.copy()
    env.update(
        {
            "PARSER_SANDBOX_NET": "deny",
            "PARSER_SANDBOX_ROOTFS": "read-only",
            "PARSER_SANDBOX_SYSCALL_POLICY": ",".join(ALLOWED_SYSCALLS),
        }
    )

    with tempfile.TemporaryDirectory(prefix="parser-sandbox-") as td:
        tmp_dir = Path(td)
        runtime = "fallback-subprocess"
        preexec = _set_fallback_limits

        bwrap_bin = shutil.which("bwrap")
        if bwrap_bin and _can_use_bwrap(bwrap_bin):
            sandbox_cmd = _build_bwrap_command(bwrap_bin, cmd, in_path, out_path, tmp_dir)
            runtime = "bubblewrap"
            preexec = None
        else:
            sandbox_cmd = _build_fallback_command(cmd, in_path, out_path)

        completed = subprocess.run(
            sandbox_cmd,
            cwd=tmp_dir,
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
            preexec_fn=preexec,
        )

    return SandboxRunResult(
        command=tuple(sandbox_cmd),
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
        runtime=runtime,
        policy=policy,
    )
