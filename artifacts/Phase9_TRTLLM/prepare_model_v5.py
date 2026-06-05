#!/usr/bin/env python3
"""
Prepare RedHatAI/gemma-4-26B-A4B-it-NVFP4 for a text-only TRT-LLM build.

The source checkpoint is a multimodal wrapper whose language-model config and
weights live under nested names. This script creates a Hugging Face-like
Gemma-3 text-only proxy that TRT-LLM's Gemma loader can inspect:

* config.json is built from the source text_config and flattened to top level.
* architectures is forced to Gemma3ForCausalLM by default.
* model_type is forced to gemma3_text by default because TRT-LLM's Gemma
  config loader recognizes that HF model_type for the text-only proxy.
* safetensors keys under model.language_model.* are rewritten to model.*.
* non-text tensors, such as vision/projector tensors, are omitted.

Unchanged safetensors shards are linked or copied. Shards that contain nested
language-model keys or multimodal tensors are rewritten with safetensors.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


DEFAULT_MODEL_DIR = Path(
    "/root/.cache/huggingface/hub/"
    "models--RedHatAI--gemma-4-26B-A4B-it-NVFP4/"
    "snapshots/95d1e597215eb4f043390af07193c54b0ec7df17"
)
DEFAULT_ARCHITECTURE = "Gemma3ForCausalLM"
DEFAULT_MODEL_TYPE = "gemma3_text"
SAFETENSORS_INDEX_NAME = "model.safetensors.index.json"

LANGUAGE_MODEL_PREFIXES = (
    "model.language_model.",
    "language_model.",
)
TEXT_KEY_PREFIXES = (
    "model.embed_tokens.",
    "model.layers.",
    "model.norm.",
    "model.rotary_emb.",
    "lm_head.",
)
NON_TEXT_KEY_PREFIXES = (
    "model.vision_tower.",
    "vision_tower.",
    "model.vision_model.",
    "vision_model.",
    "model.multi_modal_projector.",
    "multi_modal_projector.",
    "model.mm_projector.",
    "mm_projector.",
    "visual.",
)
TOP_LEVEL_FALLBACK_KEYS = (
    "bos_token_id",
    "eos_token_id",
    "pad_token_id",
    "torch_dtype",
    "quantization_config",
    "tie_word_embeddings",
    "add_bos_token",
    "add_eos_token",
    "clean_up_tokenization_spaces",
    "padding_side",
    "tokenizer_config",
    "tokenizer_class",
    "tokenizer_model_max_length",
    "use_cache",
    "transformers_version",
)
MULTIMODAL_CONFIG_KEYS = (
    "audio_config",
    "image_processor",
    "image_token_id",
    "image_token_index",
    "mm_config",
    "multi_modal_projector",
    "processor_config",
    "projector_config",
    "video_config",
    "text_config",
    "vision_model",
    "vision_tower",
    "vision_config",
    "vision_feature_layer",
    "vision_feature_select_strategy",
)
WEIGHT_FILE_SUFFIXES = (
    ".bin",
    ".ckpt",
    ".gguf",
    ".onnx",
    ".pt",
    ".pth",
)
GEMMA_CONFIG_REMOVE_KEYS = (
    "rope_parameters",
    "layer_types",
    "enable_moe_block",
    "hidden_size_per_layer_input",
    "vocab_size_per_layer_input",
    "use_bidirectional_attention",
)


@dataclass(frozen=True)
class PrepareModelResult:
    source_dir: Path
    output_dir: Path
    config_path: Path
    architecture: str
    model_type: str
    safetensors_files: int
    rewritten_safetensors_files: int
    linked_or_copied_safetensors_files: int
    remapped_tensors: int
    kept_tensors: int
    dropped_tensors: int
    non_weight_files_linked_or_copied: int
    index_written: bool
    transformers_config_validated: bool

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("source_dir", "output_dir", "config_path"):
            data[key] = str(data[key])
        return data


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create a Gemma-3 text-only proxy checkpoint for Gemma-4 TRT-LLM "
            "builds."
        )
    )
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Prepared checkpoint directory. Defaults to a new temporary directory.",
    )
    parser.add_argument(
        "--architecture",
        default=DEFAULT_ARCHITECTURE,
        help="Architecture proxy to write into the flattened config.",
    )
    parser.add_argument(
        "--model-type",
        default=DEFAULT_MODEL_TYPE,
        help="HF model_type proxy to write into the flattened config.",
    )
    parser.add_argument(
        "--link-mode",
        choices=("symlink", "hardlink", "copy"),
        default="symlink",
        help="How to materialize files that do not need tensor-key rewriting.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Remove an existing prepared output directory before writing it.",
    )
    parser.add_argument(
        "--force-rewrite",
        action="store_true",
        help="Rewrite safetensors even if no language-model prefix is detected.",
    )
    parser.add_argument(
        "--keep-auto-map",
        action="store_true",
        help="Keep auto_map from text_config if present. By default it is removed.",
    )
    parser.add_argument(
        "--skip-transformers-validation",
        action="store_true",
        help=(
            "Do not try AutoConfig.from_pretrained() on the prepared config. "
            "By default this runs when transformers is installed."
        ),
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Print only the prepared directory path.",
    )
    return parser.parse_args()


def die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        die(f"Missing required JSON file: {path}")
    except PermissionError as exc:
        die(f"Cannot read {path}: {exc}")
    except json.JSONDecodeError as exc:
        die(f"Invalid JSON in {path}: {exc}")
    if not isinstance(data, dict):
        die(f"Expected {path} to contain a JSON object.")
    return data


def write_json(path: Path, data: dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write("\n")


def validate_prepared_config(
    config_path: Path,
    *,
    architecture: str = DEFAULT_ARCHITECTURE,
    model_type: str = DEFAULT_MODEL_TYPE,
) -> dict[str, Any]:
    config = load_json(config_path)
    if config.get("architectures") != [architecture]:
        die(
            f"Prepared config {config_path} has unexpected architectures: "
            f"{config.get('architectures')!r}"
        )
    if config.get("model_type") != model_type:
        die(
            f"Prepared config {config_path} has unexpected model_type: "
            f"{config.get('model_type')!r}"
        )

    forbidden_keys = set(GEMMA_CONFIG_REMOVE_KEYS)
    assert_no_forbidden_gemma_keys(config, forbidden_keys)
    for key in MULTIMODAL_CONFIG_KEYS:
        if key in config:
            die(f"Prepared config {config_path} still contains multimodal key: {key}")
    return config


def make_output_dir(output_dir: Path | None, overwrite: bool) -> Path:
    if output_dir is None:
        return Path(tempfile.mkdtemp(prefix="gemma4-text-trtllm-"))

    output_dir = output_dir.expanduser()
    if output_dir.exists():
        if not output_dir.is_dir():
            die(f"Prepared output path exists and is not a directory: {output_dir}")
        if any(output_dir.iterdir()):
            if not overwrite:
                die(
                    f"Prepared output directory is not empty: {output_dir}. "
                    "Pass --overwrite to replace it."
                )
            shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def flatten_text_config(
    source_config: dict[str, Any],
    *,
    architecture: str,
    model_type: str,
    keep_auto_map: bool,
) -> dict[str, Any]:
    text_config = source_config.get("text_config")
    if not isinstance(text_config, dict):
        die("Source config.json does not contain a text_config object.")

    flattened = dict(text_config)
    for key in TOP_LEVEL_FALLBACK_KEYS:
        if key not in flattened and key in source_config:
            flattened[key] = source_config[key]

    flattened["architectures"] = [architecture]
    flattened["model_type"] = model_type

    if not keep_auto_map:
        flattened.pop("auto_map", None)
    for key in MULTIMODAL_CONFIG_KEYS:
        flattened.pop(key, None)

    sanitize_gemma_config(flattened)

    return flattened


def remove_keys_recursively(value: Any, forbidden_keys: set[str]) -> Any:
    if isinstance(value, dict):
        for key in list(value.keys()):
            if key in forbidden_keys:
                del value[key]
                continue
            value[key] = remove_keys_recursively(value[key], forbidden_keys)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            value[index] = remove_keys_recursively(item, forbidden_keys)
    return value


def assert_no_forbidden_gemma_keys(value: Any, forbidden_keys: set[str], path: str = "config") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in forbidden_keys:
                die(f"Forbidden Gemma config key remains after sanitization: {path}.{key}")
            assert_no_forbidden_gemma_keys(item, forbidden_keys, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            assert_no_forbidden_gemma_keys(item, forbidden_keys, f"{path}[{index}]")


def sanitize_gemma_config(flattened: dict[str, Any]) -> None:
    forbidden_keys = set(GEMMA_CONFIG_REMOVE_KEYS)
    remove_keys_recursively(flattened, forbidden_keys)
    assert_no_forbidden_gemma_keys(flattened, forbidden_keys)


def remap_tensor_key(name: str) -> tuple[str | None, bool]:
    """Return (target_name, was_remapped). None means omit the tensor."""
    if name.startswith(NON_TEXT_KEY_PREFIXES):
        return None, False

    stripped_language_prefix = False
    for prefix in LANGUAGE_MODEL_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix) :]
            stripped_language_prefix = True
            break

    if name.startswith("model.lm_head."):
        return name[len("model.") :], True

    if name.startswith("lm_head."):
        return name, stripped_language_prefix

    if name.startswith(TEXT_KEY_PREFIXES):
        return name, stripped_language_prefix

    if stripped_language_prefix:
        for prefix in ("embed_tokens.", "layers.", "norm.", "rotary_emb."):
            if name.startswith(prefix):
                return f"model.{name}", True

    return None, False


def link_or_copy(src: Path, dst: Path, mode: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        dst.unlink()

    if mode == "copy":
        shutil.copy2(src, dst)
        return

    if mode == "hardlink":
        try:
            os.link(src, dst)
            return
        except OSError:
            shutil.copy2(src, dst)
            return

    try:
        dst.symlink_to(src.resolve())
    except OSError:
        shutil.copy2(src, dst)


def read_index_weight_map(model_dir: Path) -> dict[str, str]:
    index_path = model_dir / SAFETENSORS_INDEX_NAME
    if not index_path.exists():
        return {}
    index = load_json(index_path)
    weight_map = index.get("weight_map", {})
    if not isinstance(weight_map, dict):
        die(f"{index_path} does not contain a valid weight_map object.")
    return {str(key): str(value) for key, value in weight_map.items()}


def import_safetensors_for_rewrite():
    try:
        from safetensors import safe_open
        from safetensors.torch import save_file
    except ImportError as exc:
        die(
            "safetensors and torch are required to inspect and rewrite tensor keys. "
            "Install them in the TRT-LLM build environment or use a checkpoint "
            f"that does not require prefix remapping. Import error: {exc}"
        )
    return safe_open, save_file


def safetensors_keys(path: Path) -> list[str]:
    safe_open, _ = import_safetensors_for_rewrite()
    with safe_open(str(path), framework="pt", device="cpu") as handle:
        return list(handle.keys())


def key_requires_rewrite(name: str) -> bool:
    target_name, was_remapped = remap_tensor_key(name)
    return was_remapped or target_name is None


def rewrite_safetensors_file(src: Path, dst: Path) -> tuple[dict[str, str], int, int, int]:
    safe_open, save_file = import_safetensors_for_rewrite()
    tensors: dict[str, Any] = {}
    weight_map: dict[str, str] = {}
    remapped = 0
    kept = 0
    dropped = 0

    with safe_open(str(src), framework="pt", device="cpu") as handle:
        metadata = handle.metadata() or {"format": "pt"}
        for name in handle.keys():
            target_name, was_remapped = remap_tensor_key(name)
            if target_name is None:
                dropped += 1
                continue
            if target_name in tensors:
                die(f"Tensor key remapping collision in {src}: {name} -> {target_name}")
            tensors[target_name] = handle.get_tensor(name)
            weight_map[target_name] = dst.name
            if was_remapped:
                remapped += 1
            else:
                kept += 1

    if tensors:
        save_file(tensors, str(dst), metadata=metadata)
    return weight_map, remapped, kept, dropped


def write_safetensors_index(
    source_dir: Path,
    output_dir: Path,
    generated_weight_map: dict[str, str],
    *,
    remove_total_size: bool,
) -> bool:
    if not generated_weight_map:
        return False

    source_index_path = source_dir / SAFETENSORS_INDEX_NAME
    index: dict[str, Any]
    if source_index_path.exists():
        index = load_json(source_index_path)
        index["weight_map"] = generated_weight_map
    else:
        index = {"metadata": {}, "weight_map": generated_weight_map}
    if remove_total_size:
        metadata = index.get("metadata")
        if isinstance(metadata, dict):
            metadata.pop("total_size", None)
    write_json(output_dir / SAFETENSORS_INDEX_NAME, index)
    return True


def materialize_safetensors(
    safetensors_files: list[Path],
    source_dir: Path,
    output_dir: Path,
    index_weight_map: dict[str, str],
    link_mode: str,
    force_rewrite: bool,
) -> tuple[bool, int, int, int, int, int]:
    source_index_path = source_dir / SAFETENSORS_INDEX_NAME

    generated_weight_map: dict[str, str] = {}
    remapped_tensors = 0
    kept_tensors = 0
    dropped_tensors = 0
    rewritten_files = 0
    linked_files = 0
    changed_any_file = False

    for src in safetensors_files:
        keys = safetensors_keys(src)

        should_rewrite = force_rewrite or any(key_requires_rewrite(key) for key in keys)
        if should_rewrite:
            dst = output_dir / src.name
            file_weight_map, remapped, kept, dropped = rewrite_safetensors_file(src, dst)
            duplicate_keys = set(generated_weight_map).intersection(file_weight_map)
            if duplicate_keys:
                sample = sorted(duplicate_keys)[0]
                die(f"Duplicate remapped tensor key across shards: {sample}")
            generated_weight_map.update(file_weight_map)
            remapped_tensors += remapped
            kept_tensors += kept
            dropped_tensors += dropped
            changed_any_file = True
            if file_weight_map:
                rewritten_files += 1
            continue

        link_or_copy(src, output_dir / src.name, link_mode)
        linked_files += 1
        kept_tensors += len(keys)
        for key in keys:
            generated_weight_map[key] = src.name

    if changed_any_file:
        index_written = write_safetensors_index(
            source_dir,
            output_dir,
            generated_weight_map,
            remove_total_size=dropped_tensors > 0,
        )
    else:
        index_path = source_dir / SAFETENSORS_INDEX_NAME
        index_written = False
        if index_path.exists():
            link_or_copy(index_path, output_dir / index_path.name, link_mode)
            index_written = True

    return (
        index_written,
        rewritten_files,
        linked_files,
        remapped_tensors,
        kept_tensors,
        dropped_tensors,
    )


def materialize_non_weight_files(source_dir: Path, output_dir: Path, link_mode: str) -> int:
    count = 0
    for src in sorted(source_dir.iterdir()):
        if src.name == "config.json":
            continue
        if src.name == SAFETENSORS_INDEX_NAME:
            continue
        if src.suffix == ".safetensors":
            continue
        if src.suffix in WEIGHT_FILE_SUFFIXES:
            continue
        if not src.is_file() and not src.is_symlink():
            continue
        link_or_copy(src, output_dir / src.name, link_mode)
        count += 1
    return count


def validate_transformers_config(output_dir: Path) -> bool:
    try:
        from transformers import AutoConfig
    except ImportError:
        return False

    try:
        AutoConfig.from_pretrained(str(output_dir), trust_remote_code=False)
    except Exception as exc:
        die(
            "Prepared config failed Transformers AutoConfig validation. "
            "This usually means the TensorRT-LLM build environment has an "
            f"incompatible transformers version or an unsupported config field: {exc}"
        )
    return True


def prepare_model(
    model_dir: Path = DEFAULT_MODEL_DIR,
    output_dir: Path | None = None,
    *,
    architecture: str = DEFAULT_ARCHITECTURE,
    model_type: str = DEFAULT_MODEL_TYPE,
    link_mode: str = "symlink",
    overwrite: bool = False,
    force_rewrite: bool = False,
    keep_auto_map: bool = False,
    validate_transformers: bool = True,
) -> PrepareModelResult:
    source_dir = model_dir.expanduser()
    if not source_dir.exists():
        die(f"Model directory does not exist: {source_dir}")
    if not source_dir.is_dir():
        die(f"Model path is not a directory: {source_dir}")

    prepared_dir = make_output_dir(output_dir, overwrite)
    if source_dir.resolve() == prepared_dir.resolve():
        die("Prepared output directory must be different from the source model directory.")

    source_config = load_json(source_dir / "config.json")
    prepared_config = flatten_text_config(
        source_config,
        architecture=architecture,
        model_type=model_type,
        keep_auto_map=keep_auto_map,
    )
    config_path = prepared_dir / "config.json"
    write_json(config_path, prepared_config)
    validate_prepared_config(config_path, architecture=architecture, model_type=model_type)

    transformers_config_validated = False
    if validate_transformers:
        transformers_config_validated = validate_transformers_config(prepared_dir)

    non_weight_count = materialize_non_weight_files(source_dir, prepared_dir, link_mode)

    safetensors_files = sorted(source_dir.glob("*.safetensors"))
    if not safetensors_files:
        die(f"No safetensors files found in {source_dir}")

    index_weight_map = read_index_weight_map(source_dir)
    (
        index_written,
        rewritten_files,
        linked_files,
        remapped_tensors,
        kept_tensors,
        dropped_tensors,
    ) = materialize_safetensors(
        safetensors_files,
        source_dir,
        prepared_dir,
        index_weight_map,
        link_mode,
        force_rewrite,
    )

    return PrepareModelResult(
        source_dir=source_dir,
        output_dir=prepared_dir,
        config_path=prepared_dir / "config.json",
        architecture=architecture,
        model_type=model_type,
        safetensors_files=len(safetensors_files),
        rewritten_safetensors_files=rewritten_files,
        linked_or_copied_safetensors_files=linked_files,
        remapped_tensors=remapped_tensors,
        kept_tensors=kept_tensors,
        dropped_tensors=dropped_tensors,
        non_weight_files_linked_or_copied=non_weight_count,
        index_written=index_written,
        transformers_config_validated=transformers_config_validated,
    )


def main() -> None:
    args = parse_args()
    result = prepare_model(
        model_dir=args.model_dir,
        output_dir=args.output_dir,
        architecture=args.architecture,
        model_type=args.model_type,
        link_mode=args.link_mode,
        overwrite=args.overwrite,
        force_rewrite=args.force_rewrite,
        keep_auto_map=args.keep_auto_map,
        validate_transformers=not args.skip_transformers_validation,
    )
    if args.quiet:
        print(result.output_dir)
    else:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
