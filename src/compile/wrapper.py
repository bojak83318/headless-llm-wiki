from __future__ import annotations

import hashlib
import platform
from dataclasses import dataclass
from importlib import metadata
from typing import Callable


@dataclass(frozen=True)
class CompileResult:
    content: str
    model_id: str
    prompt_version: str
    generation_params: dict[str, object]
    reproducibility_envelope: dict[str, str]
    run_log: dict[str, object]


def _safe_dist_version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return "unavailable"


def _build_reproducibility_envelope() -> dict[str, str]:
    py_version = platform.python_version()
    os_name = platform.system()
    os_release = platform.release()
    machine = platform.machine()

    envelope = {
        "python": py_version,
        "platform": f"{os_name} {os_release} ({machine})",
        "driver_version": "unknown",
        "cuda_version": "unknown",
        "toolchain_version": f"cpython {py_version}",
        "tokenizer_version": _safe_dist_version("tiktoken"),
        "inference_runtime": _safe_dist_version("transformers"),
    }

    digest_source = "|".join(f"{k}={envelope[k]}" for k in sorted(envelope))
    envelope["environment_digest"] = hashlib.sha256(digest_source.encode("utf-8")).hexdigest()
    return envelope


def compile_page(
    content: str,
    model_id: str,
    prompt_version: str,
    generator: Callable[..., str] | None = None,
) -> CompileResult:
    """Compile page content with deterministic inference controls pinned."""

    generation_params: dict[str, object] = {
        "temperature": 0.0,
        "top_p": 1.0,
        "top_k": 1,
        "presence_penalty": 0.0,
        "frequency_penalty": 0.0,
        "seed": 0,
        "deterministic_kernels": True,
    }

    if generator is None:
        compiled_content = content
    else:
        compiled_content = generator(
            content=content,
            model_id=model_id,
            prompt_version=prompt_version,
            **generation_params,
        )

    envelope = _build_reproducibility_envelope()
    run_log: dict[str, object] = {
        "model_id": model_id,
        "prompt_version": prompt_version,
        "generation_params": dict(sorted(generation_params.items())),
        "reproducibility_envelope": dict(sorted(envelope.items())),
    }

    return CompileResult(
        content=compiled_content,
        model_id=model_id,
        prompt_version=prompt_version,
        generation_params=generation_params,
        reproducibility_envelope=envelope,
        run_log=run_log,
    )
