#!/usr/bin/env python3
"""
Build a TensorRT-LLM TensorRT engine for:
  RedHatAI/gemma-4-26B-A4B-it-NVFP4

The defaults target an RTX 5090 / SM120 build host and save the engine under:
  /models/gemma4-nvfp4-trtllm

Launch this script with:
  export LD_LIBRARY_PATH=/usr/lib/x86_64-linux-gnu:$LD_LIBRARY_PATH
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import os
import shutil
import sys
from dataclasses import fields as dataclass_fields, is_dataclass
from pathlib import Path
from typing import Any

os.environ.setdefault("TLLM_USE_TRT_ENGINE", "1")
os.environ.setdefault("VLLM_USE_V1", "0")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("TORCH_CUDA_ARCH_LIST", "12.0")
os.environ.setdefault("CUDAARCHS", "120")

from prepare_model import prepare_model, validate_prepared_config


DEFAULT_MODEL_DIR = Path(
    "/root/.cache/huggingface/hub/"
    "models--RedHatAI--gemma-4-26B-A4B-it-NVFP4/"
    "snapshots/95d1e597215eb4f043390af07193c54b0ec7df17"
)
DEFAULT_PREPARED_MODEL_DIR = Path("/models/gemma4-nvfp4-trtllm-proxy")
DEFAULT_OUTPUT_DIR = Path("/models/gemma4-nvfp4-trtllm")
DEFAULT_MAX_INPUT_LEN = 262_144
DEFAULT_MAX_OUTPUT_LEN = 8_192
BUILD_CONFIG_ALLOWLIST = {
    "max_input_len",
    "max_seq_len",
    "max_batch_size",
    "max_beam_width",
    "max_num_tokens",
    "opt_num_tokens",
    "kv_cache_type",
    "profiling_verbosity",
    "output_timing_cache",
}
LLM_ALLOWLIST = {
    "model",
    "tokenizer",
    "skip_tokenizer_init",
    "trust_remote_code",
    "tensor_parallel_size",
    "pipeline_parallel_size",
    "dtype",
    "build_config",
    "max_batch_size",
    "max_input_len",
    "max_seq_len",
    "max_beam_width",
    "max_num_tokens",
    "enable_chunked_prefill",
    "enable_tqdm",
    "workspace",
    "quant_config",
    "batching_type",
}
QUANT_CONFIG_ALLOWLIST = {
    "quant_algo",
}
ENGINE_FILE_PATTERNS = ("*.engine", "*.plan", "rank*.engine")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a TensorRT-LLM engine for Gemma-4-26B-A4B-it-NVFP4."
    )
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--max-input-len", type=int, default=DEFAULT_MAX_INPUT_LEN)
    parser.add_argument("--max-output-len", type=int, default=DEFAULT_MAX_OUTPUT_LEN)
    parser.add_argument(
        "--max-batch-size",
        type=int,
        default=8,
        help="Maximum requests the engine can schedule. Keep modest for 256K contexts.",
    )
    parser.add_argument(
        "--max-num-tokens",
        type=int,
        default=DEFAULT_MAX_INPUT_LEN,
        help=(
            "Maximum packed input tokens per engine iteration after input padding "
            "removal. Defaults to 256K so one full-length prefill can fit."
        ),
    )
    parser.add_argument(
        "--opt-num-tokens",
        type=int,
        default=None,
        help="Optional TensorRT optimization point for packed token count.",
    )
    parser.add_argument("--tensor-parallel-size", type=int, default=1)
    parser.add_argument("--pipeline-parallel-size", type=int, default=1)
    parser.add_argument("--dtype", default="auto")
    parser.add_argument("--tokens-per-block", type=int, default=32)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--timing-cache", type=Path, default=None)
    parser.add_argument(
        "--prepared-model-dir",
        type=Path,
        default=DEFAULT_PREPARED_MODEL_DIR,
        help=(
            "Directory for the flattened text-only checkpoint. Defaults to "
            f"{DEFAULT_PREPARED_MODEL_DIR}."
        ),
    )
    parser.add_argument(
        "--prepared-link-mode",
        choices=("symlink", "hardlink", "copy"),
        default="symlink",
        help="How prepare_model.py should materialize unchanged files.",
    )
    parser.add_argument(
        "--prepared-overwrite",
        action="store_true",
        help="Replace an existing --prepared-model-dir before preparing it.",
    )
    parser.add_argument(
        "--prepared-force-rewrite",
        action="store_true",
        help="Rewrite all safetensors shards in the prepared checkpoint.",
    )
    parser.add_argument(
        "--skip-transformers-validation",
        action="store_true",
        help="Skip AutoConfig validation of the prepared Gemma3 proxy config.",
    )
    parser.add_argument(
        "--no-prepare-model",
        action="store_true",
        help=(
            "Debug escape hatch: use --model-dir directly instead of preparing "
            "the sanitized proxy checkpoint."
        ),
    )
    parser.add_argument("--profiling-verbosity", default="layer_names_only")
    parser.add_argument("--trust-remote-code", action="store_true")
    parser.add_argument("--skip-tokenizer-init", action="store_true")
    parser.add_argument("--disable-chunked-prefill", action="store_true")
    parser.add_argument("--skip-sm120-check", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument(
        "--print-config-only",
        action="store_true",
        help="Create and print the TensorRT-LLM config, but do not build.",
    )
    return parser.parse_args()


def die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def import_symbol(candidates: list[tuple[str, str]]) -> tuple[Any, str]:
    errors: list[str] = []
    for module_name, attr_name in candidates:
        try:
            module = importlib.import_module(module_name)
            return getattr(module, attr_name), module_name
        except (ImportError, AttributeError) as exc:
            errors.append(f"{module_name}.{attr_name}: {exc}")
    raise ImportError("\n".join(errors))


def get_class_field_names(cls: type[Any]) -> set[str] | None:
    fields = getattr(cls, "model_fields", None) or getattr(cls, "__fields__", None)
    if fields:
        return set(fields)

    if is_dataclass(cls):
        return {field.name for field in dataclass_fields(cls)}

    return None


def get_init_signature_info(cls: type[Any]) -> tuple[set[str] | None, bool]:
    try:
        signature = inspect.signature(cls.__init__)
    except (TypeError, ValueError):
        return None, False

    params: set[str] = set()
    has_kwargs = False
    for name, param in signature.parameters.items():
        if name == "self":
            continue
        if param.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY):
            params.add(name)
        elif param.kind == inspect.Parameter.VAR_KEYWORD:
            has_kwargs = True
    return params, has_kwargs


def get_constructor_info(cls: type[Any]) -> tuple[set[str] | None, bool]:
    field_names = get_class_field_names(cls)
    init_names, has_kwargs = get_init_signature_info(cls)

    names: set[str] = set()
    if field_names:
        names.update(field_names)
    if init_names:
        names.update(init_names)

    if not names:
        return None, has_kwargs
    return names, has_kwargs


def get_companion_llm_args_names(cls: type[Any]) -> set[str] | None:
    if cls.__module__ != "tensorrt_llm._tensorrt_engine" or cls.__name__ != "LLM":
        return None

    try:
        module = importlib.import_module(cls.__module__)
    except ImportError:
        return None

    companion = getattr(module, "TrtLlmArgs", None)
    if companion is None:
        return None

    names, _ = get_constructor_info(companion)
    return names


def fallback_allowlist_for_class(cls: type[Any]) -> set[str]:
    name = cls.__name__
    if name == "BuildConfig":
        return set(BUILD_CONFIG_ALLOWLIST)
    if name in {"LLM", "TrtLlmArgs"}:
        return set(LLM_ALLOWLIST)
    if name == "QuantConfig":
        return set(QUANT_CONFIG_ALLOWLIST)
    return set()


def filter_kwargs_for_class(cls: type[Any], kwargs: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    allowed: set[str] = set()
    fields, has_kwargs = get_constructor_info(cls)
    if has_kwargs:
        return dict(kwargs), []

    if fields:
        allowed.update(fields)

    if cls.__name__ == "LLM":
        companion_names = get_companion_llm_args_names(cls)
        if companion_names:
            allowed.update(companion_names)

    fallback = fallback_allowlist_for_class(cls)
    if fallback:
        allowed.update(fallback)

    filtered = {key: value for key, value in kwargs.items() if key in allowed}
    dropped = sorted(key for key in kwargs if key not in filtered)
    return filtered, dropped


def instantiate_filtered(cls: type[Any], kwargs: dict[str, Any]) -> Any:
    filtered, _ = filter_kwargs_for_class(cls, kwargs)
    return cls(**filtered)


def enum_member(enum_cls: Any, names: list[str], values: list[str]) -> Any | None:
    for name in names:
        if hasattr(enum_cls, name):
            return getattr(enum_cls, name)

    for value in values:
        try:
            return enum_cls(value)
        except Exception:
            pass

    return None


def resolve_paged_kv_cache_type() -> Any:
    try:
        enum_cls, _ = import_symbol(
            [
                ("tensorrt_llm.llmapi", "KVCacheType"),
                ("tensorrt_llm.llmapi.kv_cache_type", "KVCacheType"),
                ("tensorrt_llm.llmapi.llm_args", "KVCacheType"),
                ("tensorrt_llm.bindings", "KVCacheType"),
                ("tensorrt_llm.bindings.executor", "KVCacheType"),
            ]
        )
        kv_cache_type = enum_member(enum_cls, ["PAGED", "paged"], ["paged", "PAGED"])
        if kv_cache_type is None:
            return "paged"
        return kv_cache_type
    except ImportError:
        return "paged"


def resolve_inflight_batching_type() -> Any | None:
    try:
        enum_cls, _ = import_symbol(
            [
                ("tensorrt_llm.llmapi", "BatchingType"),
                ("tensorrt_llm.llmapi.llm_args", "BatchingType"),
                ("tensorrt_llm.bindings.executor", "BatchingType"),
            ]
        )
        batching_type = enum_member(enum_cls, ["INFLIGHT", "inflight"], ["INFLIGHT", "inflight"])
        if batching_type is None:
            print(
                "WARNING: Could not resolve TensorRT-LLM inflight batching enum; "
                "omitting batching_type from LLM kwargs.",
                file=sys.stderr,
            )
            return None
        return batching_type
    except ImportError:
        return None


def make_nvfp4_quant_config() -> tuple[Any | None, list[str]]:
    try:
        QuantConfig, _ = import_symbol(
            [
                ("tensorrt_llm.llmapi", "QuantConfig"),
                ("tensorrt_llm.models.modeling_utils", "QuantConfig"),
            ]
        )
        QuantAlgo, _ = import_symbol(
            [
                ("tensorrt_llm.llmapi", "QuantAlgo"),
                ("tensorrt_llm.quantization.mode", "QuantAlgo"),
                ("tensorrt_llm.models.modeling_utils", "QuantAlgo"),
            ]
        )
        nvfp4 = enum_member(QuantAlgo, ["NVFP4", "FP4"], ["NVFP4", "fp4", "FP4"])
        if nvfp4 is None:
            print(
                "WARNING: Could not resolve TensorRT-LLM QuantAlgo NVFP4/FP4; "
                "continuing because the local checkpoint is expected to carry "
                "pre-quantized NVFP4 metadata.",
                file=sys.stderr,
            )
            return None, []
        filtered, dropped = filter_kwargs_for_class(QuantConfig, {"quant_algo": nvfp4})
        if dropped:
            print(
                f"WARNING: Dropped unsupported QuantConfig kwargs: {dropped}",
                file=sys.stderr,
            )
        return QuantConfig(**filtered), dropped
    except ImportError as exc:
        print(
            "WARNING: Could not import TensorRT-LLM QuantConfig/QuantAlgo. "
            "Continuing because the local checkpoint is expected to carry its "
            f"pre-quantized NVFP4 metadata. Import error:\n{exc}",
            file=sys.stderr,
        )
        return None, []


def load_llm_class() -> tuple[type[Any], str]:
    module_name = "tensorrt_llm._tensorrt_engine"
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        die(
            "TensorRT backend LLM was required but could not be imported from "
            f"{module_name}: {exc}"
        )

    try:
        LLM = getattr(module, "LLM")
    except AttributeError as exc:
        die(
            "TensorRT backend LLM was required but the module does not expose "
            f"LLM: {exc}"
        )

    return LLM, module_name


def set_plugin_option(plugin_config: Any, name: str, value: Any) -> bool:
    if not hasattr(plugin_config, name):
        return False
    try:
        setattr(plugin_config, name, value)
        return True
    except Exception as exc:
        print(
            f"WARNING: TensorRT-LLM rejected plugin_config.{name}={value!r}: {exc}",
            file=sys.stderr,
        )
        return False


def configure_plugin_options(build_config: Any, tokens_per_block: int) -> dict[str, Any]:
    plugin_config = getattr(build_config, "plugin_config", None)
    if plugin_config is None:
        return {}

    requested = {
        "gpt_attention_plugin": "auto",
        "gemm_plugin": "nvfp4",
        "moe_plugin": "auto",
        "context_fmha": True,
        "remove_input_padding": True,
        "paged_kv_cache": True,
        "use_paged_context_fmha": True,
        "tokens_per_block": tokens_per_block,
        "fuse_fp4_quant": True,
        "multiple_profiles": True,
        "use_fused_mlp": True,
    }

    applied: dict[str, Any] = {}
    for name, value in requested.items():
        if set_plugin_option(plugin_config, name, value):
            applied[name] = value
    return applied


def validate_model_dir(model_dir: Path) -> None:
    try:
        exists = model_dir.exists()
    except PermissionError as exc:
        die(f"Cannot access model directory {model_dir}: {exc}")

    if not exists:
        die(f"Model directory does not exist: {model_dir}")

    config_path = model_dir / "config.json"
    if not config_path.exists():
        print(
            f"WARNING: {config_path} was not found. TensorRT-LLM may still load "
            "custom checkpoints, but Hugging Face-format model loading usually "
            "requires config.json.",
            file=sys.stderr,
        )


def validate_sm120(skip: bool) -> None:
    if skip:
        return

    try:
        import torch
    except ImportError:
        die("torch is required for the SM120 check. Install torch or pass --skip-sm120-check.")

    if not torch.cuda.is_available():
        die("CUDA is not available. Build on the RTX 5090 host or pass --skip-sm120-check.")

    major, minor = torch.cuda.get_device_capability()
    if (major, minor) != (12, 0):
        name = torch.cuda.get_device_name()
        die(
            f"Expected SM120 / compute capability 12.0 for RTX 5090, got "
            f"{major}.{minor} ({name})."
        )


def prepare_output_dir(output_dir: Path, overwrite: bool) -> None:
    if output_dir.exists() and any(output_dir.iterdir()):
        if not overwrite:
            die(f"Output directory is not empty: {output_dir}. Pass --overwrite to replace it.")
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)


def write_summary(output_dir: Path, summary: dict[str, Any]) -> None:
    summary_path = output_dir / "build_engine_summary.json"
    with summary_path.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True, default=str)
        handle.write("\n")


def verify_engine_output(output_path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "path": str(output_path),
        "exists": output_path.exists(),
        "kind": None,
        "ok": False,
        "matches": [],
        "reason": None,
    }
    if not result["exists"]:
        result["reason"] = "Output path does not exist."
        return result

    if output_path.is_file():
        result["kind"] = "file"
        size = output_path.stat().st_size
        result["size"] = size
        if size > 0:
            result["ok"] = True
            result["matches"] = [output_path.name]
            return result
        result["reason"] = "Output file is empty."
        return result

    if output_path.is_dir():
        result["kind"] = "directory"
        matches: list[str] = []
        for pattern in ENGINE_FILE_PATTERNS:
            for candidate in output_path.rglob(pattern):
                if candidate.is_file() and candidate.stat().st_size > 0:
                    matches.append(str(candidate.relative_to(output_path)))
        result["matches"] = sorted(set(matches))
        if result["matches"]:
            result["ok"] = True
            return result
        result["reason"] = (
            "No non-empty engine artifacts were found. Expected files matching "
            f"{', '.join(ENGINE_FILE_PATTERNS)}."
        )
        return result

    result["kind"] = "other"
    result["reason"] = "Output path is neither a file nor a directory."
    return result


def main() -> None:
    args = parse_args()
    max_seq_len = args.max_input_len + args.max_output_len

    os.environ.setdefault("TLLM_USE_TRT_ENGINE", "1")
    os.environ.setdefault("VLLM_USE_V1", "0")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    os.environ.setdefault("TORCH_CUDA_ARCH_LIST", "12.0")
    os.environ.setdefault("CUDAARCHS", "120")

    validate_model_dir(args.model_dir)
    validate_sm120(args.skip_sm120_check)

    build_model_dir = args.model_dir
    prepared_model_summary: dict[str, Any] | None = None
    if not args.no_prepare_model:
        prepared_model = prepare_model(
            model_dir=args.model_dir,
            output_dir=args.prepared_model_dir,
            link_mode=args.prepared_link_mode,
            overwrite=args.prepared_overwrite,
            force_rewrite=args.prepared_force_rewrite,
            validate_transformers=not args.skip_transformers_validation,
        )
        build_model_dir = prepared_model.output_dir
        prepared_model_summary = prepared_model.to_dict()
        validate_prepared_config(
            prepared_model.config_path,
            architecture=prepared_model.architecture,
            model_type=prepared_model.model_type,
        )
        validate_model_dir(build_model_dir)

    BuildConfig, _ = import_symbol(
        [
            ("tensorrt_llm.llmapi", "BuildConfig"),
            ("tensorrt_llm", "BuildConfig"),
            ("tensorrt_llm.builder", "BuildConfig"),
        ]
    )

    build_kwargs: dict[str, Any] = {
        "max_input_len": args.max_input_len,
        "max_seq_len": max_seq_len,
        "max_batch_size": args.max_batch_size,
        "max_beam_width": 1,
        "max_num_tokens": args.max_num_tokens,
        "opt_num_tokens": args.opt_num_tokens,
        "kv_cache_type": resolve_paged_kv_cache_type(),
        "profiling_verbosity": args.profiling_verbosity,
        "output_timing_cache": str(args.timing_cache)
        if args.timing_cache
        else str(args.output_dir / "model.cache"),
    }
    filtered_build_kwargs, dropped_build_kwargs = filter_kwargs_for_class(BuildConfig, build_kwargs)
    build_config = BuildConfig(**filtered_build_kwargs)
    plugin_options = configure_plugin_options(build_config, args.tokens_per_block)

    quant_config, dropped_quant_kwargs = make_nvfp4_quant_config()
    batching_type = resolve_inflight_batching_type()
    LLM, llm_backend_module = load_llm_class()

    summary = {
        "model_dir": str(build_model_dir),
        "source_model_dir": str(args.model_dir),
        "prepared_model": prepared_model_summary,
        "output_dir": str(args.output_dir),
        "llm_backend_module": llm_backend_module,
        "target_sm": "sm120",
        "max_input_len": args.max_input_len,
        "max_output_len": args.max_output_len,
        "max_seq_len": max_seq_len,
        "max_batch_size": args.max_batch_size,
        "max_beam_width": 1,
        "max_num_tokens": args.max_num_tokens,
        "opt_num_tokens": args.opt_num_tokens,
        "tensor_parallel_size": args.tensor_parallel_size,
        "pipeline_parallel_size": args.pipeline_parallel_size,
        "dtype": args.dtype,
        "kv_cache_type": str(build_kwargs["kv_cache_type"]),
        "continuous_batching": "INFLIGHT" if batching_type is not None else "requested",
        "env": {
            "TLLM_USE_TRT_ENGINE": os.environ.get("TLLM_USE_TRT_ENGINE"),
            "VLLM_USE_V1": os.environ.get("VLLM_USE_V1"),
            "TORCH_CUDA_ARCH_LIST": os.environ.get("TORCH_CUDA_ARCH_LIST"),
            "CUDAARCHS": os.environ.get("CUDAARCHS"),
            "LD_LIBRARY_PATH": os.environ.get("LD_LIBRARY_PATH"),
        },
        "launch_note": "export LD_LIBRARY_PATH=/usr/lib/x86_64-linux-gnu:$LD_LIBRARY_PATH",
        "plugin_options": plugin_options,
        "quant_config": "NVFP4" if quant_config is not None else "checkpoint_metadata",
        "enable_chunked_prefill": not args.disable_chunked_prefill,
        "dropped_constructor_kwargs": {
            "BuildConfig": dropped_build_kwargs,
            "QuantConfig": dropped_quant_kwargs,
            "LLM": [],
        },
    }

    print(json.dumps(summary, indent=2, sort_keys=True, default=str))
    if args.print_config_only:
        return

    prepare_output_dir(args.output_dir, args.overwrite)

    llm_kwargs: dict[str, Any] = {
        "model": str(build_model_dir),
        "tokenizer": str(build_model_dir),
        "skip_tokenizer_init": args.skip_tokenizer_init,
        "trust_remote_code": args.trust_remote_code,
        "tensor_parallel_size": args.tensor_parallel_size,
        "pipeline_parallel_size": args.pipeline_parallel_size,
        "dtype": args.dtype,
        "build_config": build_config,
        "max_batch_size": args.max_batch_size,
        "max_input_len": args.max_input_len,
        "max_seq_len": max_seq_len,
        "max_beam_width": 1,
        "max_num_tokens": args.max_num_tokens,
        "enable_chunked_prefill": not args.disable_chunked_prefill,
        "enable_tqdm": True,
    }
    if args.workspace is not None:
        llm_kwargs["workspace"] = str(args.workspace)
    if quant_config is not None:
        llm_kwargs["quant_config"] = quant_config
    if batching_type is not None:
        llm_kwargs["batching_type"] = batching_type
    llm = None
    try:
        filtered_llm_kwargs, dropped_llm_kwargs = filter_kwargs_for_class(LLM, llm_kwargs)
        summary["dropped_constructor_kwargs"]["LLM"] = dropped_llm_kwargs
        llm = LLM(**filtered_llm_kwargs)
        if not hasattr(llm, "save"):
            die("Imported LLM backend does not expose save(); TensorRT engine was not built.")
        llm.save(str(args.output_dir))
        verification = verify_engine_output(args.output_dir)
        summary["engine_verification"] = verification
        write_summary(args.output_dir, summary)
        if not verification["ok"]:
            die(f"TensorRT engine verification failed: {verification['reason']}")
    finally:
        if llm is not None and hasattr(llm, "shutdown"):
            llm.shutdown()

    print(f"Engine written to {args.output_dir}")


if __name__ == "__main__":
    main()
