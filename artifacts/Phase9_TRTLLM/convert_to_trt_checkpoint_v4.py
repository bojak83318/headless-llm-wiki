#!/usr/bin/env python3
"""
Convert RedHatAI Gemma-4-26B-A4B-it-NVFP4 HF shards into a TensorRT-LLM
native-style Qwen3 MoE proxy checkpoint.

Implementation plan:
1. Scan all input safetensors shards and parse their headers. This builds a
   key -> tensor metadata index without loading tensor payloads.
2. Write a TRT-LLM config.json whose pretrained_config uses
   Qwen3MoeForCausalLM, while preserving the Gemma dimensions requested by the
   conversion task.
3. Build an output tensor plan. Direct tensors are copied as byte ranges;
   Q/K/V and up/gate tensors are represented as streamed concatenations along
   dimension 0; compressed-tensors global scales are converted to reciprocal
   ModelOpt/TRT scale tensors with torch.
4. Write rank0.safetensors directly. The safetensors header is emitted first,
   then each planned payload is streamed from the source shard or computed one
   small scale tensor at a time. No full-model tensor dictionary is built.
5. Save a small conversion_summary.json that lists emitted, missing, and
   skipped tensors for build-time debugging.

Example:
    python3 convert_to_trt_checkpoint.py \
      --model-dir /path/to/RedHatAI/gemma-4-26B-A4B-it-NVFP4 \
      --output-dir /models/gemma4-qwen3moe-trt-native \
      --overwrite

Then build:
    trtllm-build \
      --checkpoint_dir /models/gemma4-qwen3moe-trt-native \
      --output_dir /models/gemma4-qwen3moe-engine
"""

from __future__ import annotations

import argparse
import json
import shutil
import struct
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Literal


DEFAULT_MODEL_DIR = Path(
    "/root/.cache/huggingface/hub/"
    "models--RedHatAI--gemma-4-26B-A4B-it-NVFP4/"
    "snapshots/95d1e597215eb4f043390af07193c54b0ec7df17"
)
DEFAULT_OUTPUT_DIR = Path("/models/gemma4-26b-a4b-qwen3moe-trt-native")
SAFETENSORS_INDEX_NAME = "model.safetensors.index.json"
OUTPUT_SAFETENSORS_NAME = "rank0.safetensors"
COPY_CHUNK_BYTES = 8 * 1024 * 1024

LANGUAGE_MODEL_PREFIXES = (
    "model.language_model.",
    "language_model.",
)

NON_TEXT_PREFIXES = (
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

@dataclass(frozen=True)
class SourceTensor:
    name: str
    normalized_name: str
    path: Path
    dtype: str
    shape: tuple[int, ...]
    data_offsets: tuple[int, int]
    data_start: int

    @property
    def nbytes(self) -> int:
        return self.data_offsets[1] - self.data_offsets[0]

    @property
    def absolute_start(self) -> int:
        return self.data_start + self.data_offsets[0]


@dataclass(frozen=True)
class OutputPiece:
    source: SourceTensor
    transform: Literal["copy", "reciprocal"] = "copy"


@dataclass(frozen=True)
class OutputTensorPlan:
    name: str
    dtype: str
    shape: tuple[int, ...]
    pieces: tuple[OutputPiece, ...]
    description: str

    @property
    def nbytes(self) -> int:
        scalar_policy_reduce = (
            len(self.pieces) > 1
            and is_scalar_shape(self.shape)
            and all(is_scalar_shape(piece.source.shape) for piece in self.pieces)
        )
        if (
            self.pieces
            and all(piece.transform == "copy" for piece in self.pieces)
            and not scalar_policy_reduce
        ):
            return sum(piece.source.nbytes for piece in self.pieces)
        return safe_dtype_nbytes(self.dtype) * numel(self.shape)


@dataclass
class ConvertSummary:
    source_dir: str
    output_dir: str
    safetensors_files: int
    source_tensors: int
    output_tensors: int
    output_bytes: int
    mlp_only_layers: list[int]
    moe_layers: list[int]
    missing_groups: list[str]
    skipped_tensors: list[str]
    warnings: list[str]


@dataclass
class OutputPlanResult:
    plan: dict[str, OutputTensorPlan]
    missing_groups: list[str]
    skipped_tensors: list[str]
    warnings: list[str]
    mlp_only_layers: list[int]
    moe_layers: list[int]

    def __iter__(self) -> Iterable[Any]:
        yield self.plan
        yield self.missing_groups
        yield self.skipped_tensors
        yield self.warnings


def die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Convert Gemma-4-26B-A4B-it-NVFP4 compressed-tensors HF shards "
            "to a TRT-LLM native-style Qwen3 MoE proxy checkpoint."
        )
    )
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--num-hidden-layers", type=int, default=30)
    parser.add_argument("--num-experts", type=int, default=128)
    parser.add_argument("--top-k", type=int, default=2)
    parser.add_argument("--hidden-size", type=int, default=4096)
    parser.add_argument("--intermediate-size", type=int, default=14336)
    parser.add_argument("--vocab-size", type=int, default=262144)
    parser.add_argument("--num-attention-heads", type=int, default=32)
    parser.add_argument("--num-key-value-heads", type=int, default=8)
    parser.add_argument("--dtype", default="bfloat16")
    parser.add_argument("--norm-epsilon", type=float, default=1e-6)
    parser.add_argument("--quant-group-size", type=int, default=1)
    parser.add_argument("--max-input-len", type=int, default=16384)
    parser.add_argument("--max-seq-len", type=int, default=24576)
    parser.add_argument("--max-batch-size", type=int, default=8)
    parser.add_argument(
        "--gate-up-order",
        choices=("up_gate", "gate_up"),
        default="up_gate",
        help=(
            "Order used when fusing gate_proj and up_proj into fc tensors. "
            "TRT-LLM's Qwen implementation expects up_gate; gate_up is kept "
            "only for compatibility with older converted checkpoints."
        ),
    )
    parser.add_argument(
        "--global-scale-policy",
        choices=("first", "max", "min"),
        default="first",
        help=(
            "How to collapse multiple scalar global scales into one fused scale. "
            "Non-scalar scales are concatenated along dimension 0."
        ),
    )
    parser.add_argument(
        "--no-invert-global-scales",
        action="store_true",
        help=(
            "Copy input_global_scale/weight_global_scale directly instead of "
            "writing reciprocal input_scale/weight_scale_2 tensors."
        ),
    )
    parser.add_argument(
        "--allow-missing",
        action="store_true",
        help=(
            "Write a partial checkpoint instead of failing when expected tensor "
            "groups are absent. The summary will list missing groups."
        ),
    )
    return parser.parse_args()


def load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        die(f"Missing JSON file: {path}")
    except json.JSONDecodeError as exc:
        die(f"Invalid JSON in {path}: {exc}")
    if not isinstance(data, dict):
        die(f"Expected {path} to contain a JSON object.")
    return data


def write_json(path: Path, data: dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write("\n")


def normalize_source_key(name: str) -> str | None:
    if name.startswith(NON_TEXT_PREFIXES):
        return None
    for prefix in LANGUAGE_MODEL_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix) :]
            break
    if name.startswith("model.lm_head."):
        name = name[len("model.") :]
    if name.startswith(("embed_tokens.", "layers.", "norm.", "rotary_emb.")):
        name = f"model.{name}"
    return name


def read_safetensors_header(path: Path) -> tuple[dict[str, Any], int]:
    with path.open("rb") as handle:
        raw_len = handle.read(8)
        if len(raw_len) != 8:
            die(f"{path} is too small to be a safetensors file.")
        (header_len,) = struct.unpack("<Q", raw_len)
        header_bytes = handle.read(header_len)
        if len(header_bytes) != header_len:
            die(f"{path} has a truncated safetensors header.")
    try:
        header = json.loads(header_bytes)
    except json.JSONDecodeError as exc:
        die(f"{path} has an invalid safetensors header: {exc}")
    if not isinstance(header, dict):
        die(f"{path} safetensors header is not a JSON object.")
    return header, 8 + header_len


def discover_safetensors_files(model_dir: Path) -> list[Path]:
    index_path = model_dir / SAFETENSORS_INDEX_NAME
    if index_path.exists():
        index = load_json(index_path)
        weight_map = index.get("weight_map")
        if not isinstance(weight_map, dict):
            die(f"{index_path} does not contain a valid weight_map object.")
        names = sorted({str(filename) for filename in weight_map.values()})
        files = [model_dir / name for name in names]
    else:
        files = sorted(model_dir.glob("*.safetensors"))
    missing = [str(path) for path in files if not path.exists()]
    if missing:
        die("Missing safetensors shards listed by index:\n" + "\n".join(missing))
    if not files:
        die(f"No safetensors shards found in {model_dir}")
    return files


def scan_source_tensors(model_dir: Path) -> tuple[dict[str, SourceTensor], list[Path]]:
    files = discover_safetensors_files(model_dir)
    tensors: dict[str, SourceTensor] = {}
    for path in files:
        header, data_start = read_safetensors_header(path)
        for name, entry in header.items():
            if name == "__metadata__":
                continue
            if not isinstance(entry, dict):
                die(f"Invalid tensor header for {name} in {path}")
            dtype = entry.get("dtype")
            shape = entry.get("shape")
            offsets = entry.get("data_offsets")
            if not isinstance(dtype, str) or not isinstance(shape, list):
                die(f"Invalid dtype/shape for {name} in {path}")
            if (
                not isinstance(offsets, list)
                or len(offsets) != 2
                or not all(isinstance(item, int) for item in offsets)
            ):
                die(f"Invalid data_offsets for {name} in {path}")
            normalized_name = normalize_source_key(name)
            if normalized_name is None:
                continue
            if normalized_name in tensors:
                previous = tensors[normalized_name]
                die(
                    "Duplicate normalized tensor key:\n"
                    f"  {previous.path}:{previous.name}\n"
                    f"  {path}:{name}\n"
                    f"  normalized={normalized_name}"
                )
            tensors[normalized_name] = SourceTensor(
                name=name,
                normalized_name=normalized_name,
                path=path,
                dtype=dtype,
                shape=tuple(int(dim) for dim in shape),
                data_offsets=(int(offsets[0]), int(offsets[1])),
                data_start=data_start,
            )
    return tensors, files


def safe_dtype_nbytes(dtype: str) -> int:
    sizes = {
        "BOOL": 1,
        "U8": 1,
        "I8": 1,
        "F8_E4M3": 1,
        "F8_E5M2": 1,
        "I16": 2,
        "U16": 2,
        "F16": 2,
        "BF16": 2,
        "I32": 4,
        "U32": 4,
        "F32": 4,
        "I64": 8,
        "U64": 8,
        "F64": 8,
    }
    try:
        return sizes[dtype]
    except KeyError:
        die(f"Unsupported safetensors dtype: {dtype}")


def numel(shape: Iterable[int]) -> int:
    result = 1
    for dim in shape:
        result *= int(dim)
    return result


def is_scalar_shape(shape: tuple[int, ...]) -> bool:
    return shape == () or shape == (1,)


def validate_source_size(source: SourceTensor) -> None:
    expected = safe_dtype_nbytes(source.dtype) * numel(source.shape)
    if expected != source.nbytes:
        die(
            f"Tensor byte size mismatch for {source.normalized_name}: "
            f"shape={source.shape} dtype={source.dtype} expects {expected}, "
            f"header has {source.nbytes}"
        )


def get_existing(
    tensors: dict[str, SourceTensor],
    candidates: Iterable[str],
) -> SourceTensor | None:
    for key in candidates:
        tensor = tensors.get(key)
        if tensor is not None:
            validate_source_size(tensor)
            return tensor
    return None


def require_group(
    missing_groups: list[str],
    label: str,
    values: list[SourceTensor | None],
) -> bool:
    if all(value is not None for value in values):
        return True
    missing_groups.append(label)
    return False


def add_direct(
    plan: dict[str, OutputTensorPlan],
    target: str,
    source: SourceTensor | None,
    *,
    description: str,
) -> bool:
    if source is None:
        return False
    if target in plan:
        die(f"Output tensor collision: {target}")
    plan[target] = OutputTensorPlan(
        name=target,
        dtype=source.dtype,
        shape=source.shape,
        pieces=(OutputPiece(source),),
        description=description,
    )
    return True


def concat_shape(sources: list[SourceTensor]) -> tuple[str, tuple[int, ...]]:
    if not sources:
        die("Cannot concatenate an empty tensor list.")
    dtype = sources[0].dtype
    rank = len(sources[0].shape)
    if rank == 0:
        die(f"Cannot concatenate scalar tensor: {sources[0].normalized_name}")
    tail = sources[0].shape[1:]
    first_dim = 0
    for source in sources:
        if source.dtype != dtype:
            die(
                "Cannot concatenate tensors with different dtypes: "
                f"{sources[0].normalized_name}={dtype}, "
                f"{source.normalized_name}={source.dtype}"
            )
        if len(source.shape) != rank or source.shape[1:] != tail:
            die(
                "Cannot concatenate tensors with incompatible shapes: "
                + ", ".join(f"{item.normalized_name}:{item.shape}" for item in sources)
            )
        first_dim += source.shape[0]
    return dtype, (first_dim, *tail)


def add_concat(
    plan: dict[str, OutputTensorPlan],
    target: str,
    sources: list[SourceTensor | None],
    *,
    label: str,
    description: str,
    missing_groups: list[str],
) -> bool:
    if not require_group(missing_groups, label, sources):
        return False
    present = [source for source in sources if source is not None]
    dtype, shape = concat_shape(present)
    if target in plan:
        die(f"Output tensor collision: {target}")
    plan[target] = OutputTensorPlan(
        name=target,
        dtype=dtype,
        shape=shape,
        pieces=tuple(OutputPiece(source) for source in present),
        description=description,
    )
    return True


def choose_scalar_scale_sources(
    sources: list[SourceTensor],
    policy: str,
) -> list[SourceTensor]:
    if len(sources) == 1:
        return sources
    if policy == "first":
        return [sources[0]]
    return sources


def add_scale(
    plan: dict[str, OutputTensorPlan],
    target: str,
    sources: list[SourceTensor | None],
    *,
    label: str,
    description: str,
    missing_groups: list[str],
    invert: bool,
    scalar_policy: str,
    warnings: list[str],
) -> bool:
    if not require_group(missing_groups, label, sources):
        return False
    present = [source for source in sources if source is not None]
    if all(is_scalar_shape(source.shape) for source in present):
        selected = choose_scalar_scale_sources(present, scalar_policy)
        if len(present) > 1 and len(selected) == 1:
            warnings.append(
                f"{target}: used {selected[0].normalized_name} for fused scalar "
                f"scale and ignored {len(present) - 1} sibling scale tensor(s)."
            )
        pieces = tuple(
            OutputPiece(source, "reciprocal" if invert else "copy")
            for source in selected
        )
        shape = selected[0].shape
        dtype = "F32" if invert or len(selected) > 1 else selected[0].dtype
        if target in plan:
            die(f"Output tensor collision: {target}")
        plan[target] = OutputTensorPlan(
            name=target,
            dtype=dtype,
            shape=shape,
            pieces=pieces,
            description=description,
        )
        return True

    dtype, shape = concat_shape(present)
    if invert:
        dtype = "F32"
    if target in plan:
        die(f"Output tensor collision: {target}")
    plan[target] = OutputTensorPlan(
        name=target,
        dtype=dtype,
        shape=shape,
        pieces=tuple(
            OutputPiece(source, "reciprocal" if invert else "copy")
            for source in present
        ),
        description=description,
    )
    return True


def projection_source(
    tensors: dict[str, SourceTensor],
    base: str,
    suffix: str,
) -> SourceTensor | None:
    return get_existing(tensors, (f"{base}.{suffix}",))


def projection_weight(
    tensors: dict[str, SourceTensor],
    base: str,
) -> SourceTensor | None:
    return get_existing(tensors, (f"{base}.weight_packed", f"{base}.weight"))


def record_missing_scale_family(
    missing_groups: list[str],
    label: str,
    source_bases: list[str],
    attempted_sources: list[tuple[str, list[SourceTensor | None]]],
) -> None:
    details: list[str] = []
    for suffix, sources in attempted_sources:
        missing = [
            f"{base}.{suffix}"
            for base, source in zip(source_bases, sources)
            if source is None
        ]
        if missing:
            details.append(f"{suffix}: {', '.join(missing)}")
    if details:
        missing_groups.append(f"{label} ({'; '.join(details)})")
    else:
        missing_groups.append(label)


def add_required_scale_family(
    plan: dict[str, OutputTensorPlan],
    tensors: dict[str, SourceTensor],
    *,
    target: str,
    source_bases: list[str],
    label: str,
    missing_label: str,
    candidates: Iterable[tuple[str, str, bool]],
    missing_groups: list[str],
    scalar_policy: str,
    warnings: list[str],
) -> None:
    attempted_sources: list[tuple[str, list[SourceTensor | None]]] = []
    for suffix, description, invert in candidates:
        sources = [projection_source(tensors, base, suffix) for base in source_bases]
        attempted_sources.append((suffix, sources))
        if all(source is not None for source in sources):
            add_scale(
                plan,
                target,
                sources,
                label=f"{label}.{suffix}",
                description=description,
                missing_groups=missing_groups,
                invert=invert,
                scalar_policy=scalar_policy,
                warnings=warnings,
            )
            return
    record_missing_scale_family(
        missing_groups,
        missing_label,
        source_bases,
        attempted_sources,
    )


def add_projection_family(
    plan: dict[str, OutputTensorPlan],
    tensors: dict[str, SourceTensor],
    *,
    target_base: str,
    source_bases: list[str],
    label: str,
    missing_groups: list[str],
    invert_global_scales: bool,
    global_scale_policy: str,
    warnings: list[str],
) -> None:
    weights = [projection_weight(tensors, base) for base in source_bases]
    if not add_concat(
        plan,
        f"{target_base}.weight",
        weights,
        label=f"{label}.weight",
        description=label,
        missing_groups=missing_groups,
    ):
        return
    add_required_scale_family(
        plan,
        tensors,
        target=f"{target_base}.weight_scale",
        source_bases=source_bases,
        label=label,
        missing_label=f"{label}.weight_scale",
        candidates=(("weight_scale", f"{label} block scale", False),),
        missing_groups=missing_groups,
        scalar_policy=global_scale_policy,
        warnings=warnings,
    )
    add_required_scale_family(
        plan,
        tensors,
        target=f"{target_base}.input_scale",
        source_bases=source_bases,
        label=label,
        missing_label=f"{label}.input_scale",
        candidates=(
            (
                "input_global_scale",
                f"{label} activation global scale",
                invert_global_scales,
            ),
            ("input_scale", f"{label} activation scale", False),
        ),
        missing_groups=missing_groups,
        scalar_policy=global_scale_policy,
        warnings=warnings,
    )
    add_required_scale_family(
        plan,
        tensors,
        target=f"{target_base}.weight_scale_2",
        source_bases=source_bases,
        label=label,
        missing_label=f"{label}.weight_scale_2",
        candidates=(
            (
                "weight_global_scale",
                f"{label} weight global scale",
                invert_global_scales,
            ),
            ("weight_scale_2", f"{label} weight scale 2", False),
        ),
        missing_groups=missing_groups,
        scalar_policy=global_scale_policy,
        warnings=warnings,
    )


def add_single_projection(
    plan: dict[str, OutputTensorPlan],
    tensors: dict[str, SourceTensor],
    *,
    target_base: str,
    source_base: str,
    label: str,
    missing_groups: list[str],
    invert_global_scales: bool,
    warnings: list[str],
) -> None:
    weight = projection_weight(tensors, source_base)
    if weight is None:
        missing_groups.append(f"{label}.weight")
        return
    add_direct(plan, f"{target_base}.weight", weight, description=label)
    add_required_scale_family(
        plan,
        tensors,
        target=f"{target_base}.weight_scale",
        source_bases=[source_base],
        label=label,
        missing_label=f"{label}.weight_scale",
        candidates=(("weight_scale", f"{label} block scale", False),),
        missing_groups=missing_groups,
        scalar_policy="first",
        warnings=warnings,
    )
    add_required_scale_family(
        plan,
        tensors,
        target=f"{target_base}.input_scale",
        source_bases=[source_base],
        label=label,
        missing_label=f"{label}.input_scale",
        candidates=(
            (
                "input_global_scale",
                f"{label} activation global scale",
                invert_global_scales,
            ),
            ("input_scale", f"{label} activation scale", False),
        ),
        missing_groups=missing_groups,
        scalar_policy="first",
        warnings=warnings,
    )
    add_required_scale_family(
        plan,
        tensors,
        target=f"{target_base}.weight_scale_2",
        source_bases=[source_base],
        label=label,
        missing_label=f"{label}.weight_scale_2",
        candidates=(
            (
                "weight_global_scale",
                f"{label} weight global scale",
                invert_global_scales,
            ),
            ("weight_scale_2", f"{label} weight scale 2", False),
        ),
        missing_groups=missing_groups,
        scalar_policy="first",
        warnings=warnings,
    )


def layer_key(layer: int, suffix: str) -> str:
    return f"model.layers.{layer}.{suffix}"


def projection_base_has_weight(
    tensors: dict[str, SourceTensor],
    base: str,
) -> bool:
    return projection_weight(tensors, base) is not None


def classify_layer_mlp(
    tensors: dict[str, SourceTensor],
    layer: int,
) -> Literal["dense", "moe", "shared_moe", "missing"]:
    dense = projection_base_has_weight(tensors, layer_key(layer, "mlp.gate_proj"))
    moe = projection_base_has_weight(tensors, layer_key(layer, "experts.0.gate_proj"))
    if dense and moe:
        return "shared_moe"
    if dense:
        return "dense"
    if moe:
        return "moe"
    return "missing"


def attention_qkv_source_bases(
    tensors: dict[str, SourceTensor],
    layer: int,
    warnings: list[str],
) -> list[str]:
    q_base = layer_key(layer, "self_attn.q_proj")
    k_base = layer_key(layer, "self_attn.k_proj")
    v_base = layer_key(layer, "self_attn.v_proj")
    if projection_base_has_weight(tensors, v_base):
        return [q_base, k_base, v_base]
    if projection_base_has_weight(tensors, k_base):
        warnings.append(
            f"layer {layer} attention v_proj missing; using k_proj as K=V surrogate."
        )
        return [q_base, k_base, k_base]
    return [q_base, k_base, v_base]


def build_output_plan(
    tensors: dict[str, SourceTensor],
    *,
    num_layers: int,
    num_experts: int,
    gate_up_order: str,
    invert_global_scales: bool,
    global_scale_policy: str,
) -> OutputPlanResult:
    plan: dict[str, OutputTensorPlan] = {}
    missing_groups: list[str] = []
    warnings: list[str] = []
    mlp_only_layers: list[int] = []
    moe_layers: list[int] = []

    add_direct(
        plan,
        "transformer.vocab_embedding.weight",
        get_existing(tensors, ("model.embed_tokens.weight",)),
        description="token embedding",
    ) or missing_groups.append("model.embed_tokens.weight")

    final_norm = get_existing(tensors, ("model.norm.weight",))
    add_direct(
        plan,
        "transformer.ln_f.weight",
        final_norm,
        description="final RMSNorm",
    ) or missing_groups.append("model.norm.weight")

    lm_head = get_existing(tensors, ("lm_head.weight", "model.lm_head.weight"))
    if lm_head is not None:
        add_direct(plan, "lm_head.weight", lm_head, description="lm head")

    for layer in range(num_layers):
        source_input_ln = get_existing(
            tensors,
            (layer_key(layer, "input_layernorm.weight"),),
        )
        add_direct(
            plan,
            f"transformer.layers.{layer}.input_layernorm.weight",
            source_input_ln,
            description=f"layer {layer} input norm",
        ) or missing_groups.append(f"layer {layer} input_layernorm")

        post_ln = get_existing(
            tensors,
            (
                layer_key(layer, "post_attention_layernorm.weight"),
                layer_key(layer, "post_layernorm.weight"),
                layer_key(layer, "pre_feedforward_layernorm.weight"),
            ),
        )
        add_direct(
            plan,
            f"transformer.layers.{layer}.post_layernorm.weight",
            post_ln,
            description=f"layer {layer} post attention norm",
        ) or missing_groups.append(f"layer {layer} post_layernorm")

        q_norm = get_existing(tensors, (layer_key(layer, "self_attn.q_norm.weight"),))
        k_norm = get_existing(tensors, (layer_key(layer, "self_attn.k_norm.weight"),))
        add_direct(
            plan,
            f"transformer.layers.{layer}.attention.q_layernorm.weight",
            q_norm,
            description=f"layer {layer} q norm",
        )
        add_direct(
            plan,
            f"transformer.layers.{layer}.attention.k_layernorm.weight",
            k_norm,
            description=f"layer {layer} k norm",
        )

        attn_bases = attention_qkv_source_bases(tensors, layer, warnings)
        add_projection_family(
            plan,
            tensors,
            target_base=f"transformer.layers.{layer}.attention.qkv",
            source_bases=attn_bases,
            label=f"layer {layer} attention qkv",
            missing_groups=missing_groups,
            invert_global_scales=invert_global_scales,
            global_scale_policy=global_scale_policy,
            warnings=warnings,
        )
        add_single_projection(
            plan,
            tensors,
            target_base=f"transformer.layers.{layer}.attention.dense",
            source_base=layer_key(layer, "self_attn.o_proj"),
            label=f"layer {layer} attention dense",
            missing_groups=missing_groups,
            invert_global_scales=invert_global_scales,
            warnings=warnings,
        )

        mlp_kind = classify_layer_mlp(tensors, layer)
        if mlp_kind == "dense":
            mlp_only_layers.append(layer)
            gate_base = layer_key(layer, "mlp.gate_proj")
            up_base = layer_key(layer, "mlp.up_proj")
            down_base = layer_key(layer, "mlp.down_proj")
            if gate_up_order == "up_gate":
                fc_source_bases = [up_base, gate_base]
            else:
                fc_source_bases = [gate_base, up_base]
            add_projection_family(
                plan,
                tensors,
                target_base=f"transformer.layers.{layer}.mlp.fc",
                source_bases=fc_source_bases,
                label=f"layer {layer} dense mlp fc",
                missing_groups=missing_groups,
                invert_global_scales=invert_global_scales,
                global_scale_policy=global_scale_policy,
                warnings=warnings,
            )
            add_single_projection(
                plan,
                tensors,
                target_base=f"transformer.layers.{layer}.mlp.proj",
                source_base=down_base,
                label=f"layer {layer} dense mlp proj",
                missing_groups=missing_groups,
                invert_global_scales=invert_global_scales,
                warnings=warnings,
            )
        elif mlp_kind in {"moe", "shared_moe"}:
            moe_layers.append(layer)
            router = get_existing(
                tensors,
                (
                    layer_key(layer, "router.weight"),
                    layer_key(layer, "router.proj.weight"),
                    layer_key(layer, "gate.weight"),
                    layer_key(layer, "mlp.gate.weight"),
                    layer_key(layer, "block_sparse_moe.gate.weight"),
                ),
            )
            add_direct(
                plan,
                f"transformer.layers.{layer}.mlp.router.weight",
                router,
                description=f"layer {layer} router",
            ) or missing_groups.append(f"layer {layer} router")

            for expert in range(num_experts):
                gate_base = layer_key(layer, f"experts.{expert}.gate_proj")
                up_base = layer_key(layer, f"experts.{expert}.up_proj")
                down_base = layer_key(layer, f"experts.{expert}.down_proj")
                if gate_up_order == "up_gate":
                    fc_source_bases = [up_base, gate_base]
                else:
                    fc_source_bases = [gate_base, up_base]
                add_projection_family(
                    plan,
                    tensors,
                    target_base=f"transformer.layers.{layer}.mlp.experts.{expert}.fc",
                    source_bases=fc_source_bases,
                    label=f"layer {layer} expert {expert} fc",
                    missing_groups=missing_groups,
                    invert_global_scales=invert_global_scales,
                    global_scale_policy=global_scale_policy,
                    warnings=warnings,
                )
                add_single_projection(
                    plan,
                    tensors,
                    target_base=f"transformer.layers.{layer}.mlp.experts.{expert}.proj",
                    source_base=down_base,
                    label=f"layer {layer} expert {expert} proj",
                    missing_groups=missing_groups,
                    invert_global_scales=invert_global_scales,
                    warnings=warnings,
                )
            if mlp_kind == "shared_moe":
                gate_base = layer_key(layer, "mlp.gate_proj")
                up_base = layer_key(layer, "mlp.up_proj")
                down_base = layer_key(layer, "mlp.down_proj")
                if gate_up_order == "up_gate":
                    fc_source_bases = [up_base, gate_base]
                else:
                    fc_source_bases = [gate_base, up_base]
                add_projection_family(
                    plan,
                    tensors,
                    target_base=f"transformer.layers.{layer}.mlp.shared_expert.fc",
                    source_bases=fc_source_bases,
                    label=f"layer {layer} shared expert fc",
                    missing_groups=missing_groups,
                    invert_global_scales=invert_global_scales,
                    global_scale_policy=global_scale_policy,
                    warnings=warnings,
                )
                add_single_projection(
                    plan,
                    tensors,
                    target_base=f"transformer.layers.{layer}.mlp.shared_expert.proj",
                    source_base=down_base,
                    label=f"layer {layer} shared expert proj",
                    missing_groups=missing_groups,
                    invert_global_scales=invert_global_scales,
                    warnings=warnings,
                )
        else:
            missing_groups.append(
                f"layer {layer} mlp layout; expected mlp.gate_proj or "
                "experts.0.gate_proj"
            )

    planned_sources = {
        piece.source.normalized_name
        for output in plan.values()
        for piece in output.pieces
    }
    skipped = sorted(set(tensors) - planned_sources)
    return OutputPlanResult(
        plan=plan,
        missing_groups=missing_groups,
        skipped_tensors=skipped,
        warnings=warnings,
        mlp_only_layers=mlp_only_layers,
        moe_layers=moe_layers,
    )


def make_trt_config(
    args: argparse.Namespace,
    *,
    mlp_only_layers: list[int],
) -> dict[str, Any]:
    head_size = args.hidden_size // args.num_attention_heads
    return {
        "pretrained_config": {
            "architecture": "Qwen3MoeForCausalLM",
            "model_type": "qwen",
            "qwen_type": "qwen3_moe",
            "dtype": args.dtype,
            "logits_dtype": "float32",
            "num_hidden_layers": args.num_hidden_layers,
            "num_attention_heads": args.num_attention_heads,
            "num_key_value_heads": args.num_key_value_heads,
            "head_size": head_size,
            "hidden_size": args.hidden_size,
            "intermediate_size": args.intermediate_size,
            "moe_intermediate_size": args.intermediate_size,
            "moe_shared_expert_intermediate_size": args.intermediate_size,
            "mlp_only_layers": sorted(mlp_only_layers),
            "vocab_size": args.vocab_size,
            "norm_epsilon": args.norm_epsilon,
            "hidden_act": "swiglu",
            "position_embedding_type": "rope_gpt_neox",
            "max_position_embeddings": args.max_seq_len,
            "rotary_base": 1000000.0,
            "rotary_scaling": None,
            "attn_bias": False,
            "mlp_bias": False,
            "tie_word_embeddings": False,
            "mapping": {
                "world_size": 1,
                "tp_size": 1,
                "pp_size": 1,
            },
            "quantization": {
                "quant_algo": "NVFP4",
                "group_size": args.quant_group_size,
            },
            "moe": {
                "num_experts": args.num_experts,
                "top_k": args.top_k,
            },
        },
        "build_config": {
            "max_input_len": args.max_input_len,
            "max_seq_len": args.max_seq_len,
            "max_batch_size": args.max_batch_size,
        },
    }


def prepare_output_dir(output_dir: Path, overwrite: bool) -> None:
    if output_dir.exists():
        if not output_dir.is_dir():
            die(f"Output path exists and is not a directory: {output_dir}")
        if any(output_dir.iterdir()):
            if not overwrite:
                die(f"Output directory is not empty: {output_dir}. Pass --overwrite.")
            shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)


def safetensors_header_for_plan(plan: dict[str, OutputTensorPlan]) -> bytes:
    offset = 0
    header: dict[str, Any] = {"__metadata__": {"format": "pt"}}
    for name in sorted(plan):
        output = plan[name]
        end = offset + output.nbytes
        header[name] = {
            "dtype": output.dtype,
            "shape": list(output.shape),
            "data_offsets": [offset, end],
        }
        offset = end
    return json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")


def copy_bytes(source: SourceTensor, out_handle: Any) -> None:
    remaining = source.nbytes
    with source.path.open("rb") as in_handle:
        in_handle.seek(source.absolute_start)
        while remaining:
            chunk = in_handle.read(min(COPY_CHUNK_BYTES, remaining))
            if not chunk:
                die(f"Unexpected EOF while reading {source.path}:{source.name}")
            out_handle.write(chunk)
            remaining -= len(chunk)


def load_tensor_with_torch(source: SourceTensor) -> Any:
    try:
        from safetensors import safe_open
        import torch
    except ImportError as exc:
        die(
            "safetensors and torch are required for scale tensor transforms. "
            f"Install them or pass --no-invert-global-scales. Import error: {exc}"
        )
    with safe_open(str(source.path), framework="pt", device="cpu") as handle:
        tensor = handle.get_tensor(source.name)
    if tensor.shape == ():
        tensor = tensor.reshape(())
    return tensor, torch


def write_tensor_bytes_from_torch(tensor: Any, out_handle: Any) -> None:
    tensor = tensor.detach().cpu().contiguous()
    try:
        raw = tensor.numpy().tobytes(order="C")
    except TypeError:
        raw = tensor.to(dtype=tensor.float().dtype).numpy().tobytes(order="C")
    out_handle.write(raw)


def write_reciprocal_piece(piece: OutputPiece, out_handle: Any) -> None:
    tensor, torch = load_tensor_with_torch(piece.source)
    reciprocal = torch.reciprocal(tensor.to(torch.float32))
    write_tensor_bytes_from_torch(reciprocal, out_handle)


def write_policy_scale(plan: OutputTensorPlan, out_handle: Any, policy: str) -> None:
    if len(plan.pieces) == 1 or policy == "first":
        write_piece(plan.pieces[0], out_handle)
        return
    tensor, torch = load_tensor_with_torch(plan.pieces[0].source)
    result = tensor.to(torch.float32)
    if plan.pieces[0].transform == "reciprocal":
        result = torch.reciprocal(result)
    for piece in plan.pieces[1:]:
        tensor, _ = load_tensor_with_torch(piece.source)
        tensor = tensor.to(torch.float32)
        if piece.transform == "reciprocal":
            tensor = torch.reciprocal(tensor)
        if policy == "max":
            result = torch.maximum(result, tensor)
        elif policy == "min":
            result = torch.minimum(result, tensor)
        else:
            die(f"Unsupported global scale policy: {policy}")
    write_tensor_bytes_from_torch(result, out_handle)


def write_piece(piece: OutputPiece, out_handle: Any) -> None:
    if piece.transform == "copy":
        copy_bytes(piece.source, out_handle)
    elif piece.transform == "reciprocal":
        write_reciprocal_piece(piece, out_handle)
    else:
        die(f"Unsupported output transform: {piece.transform}")


def write_safetensors(
    path: Path,
    plan: dict[str, OutputTensorPlan],
    *,
    global_scale_policy: str,
) -> int:
    header = safetensors_header_for_plan(plan)
    expected_bytes = sum(output.nbytes for output in plan.values())
    with path.open("wb") as handle:
        handle.write(struct.pack("<Q", len(header)))
        handle.write(header)
        for name in sorted(plan):
            output = plan[name]
            if (
                global_scale_policy in {"max", "min"}
                and len(output.pieces) > 1
                and all(is_scalar_shape(piece.source.shape) for piece in output.pieces)
            ):
                write_policy_scale(output, handle, global_scale_policy)
                continue
            for piece in output.pieces:
                write_piece(piece, handle)
    actual_payload_bytes = path.stat().st_size - 8 - len(header)
    if actual_payload_bytes != expected_bytes:
        die(
            f"Wrote {actual_payload_bytes} tensor bytes to {path}, "
            f"expected {expected_bytes}"
        )
    return expected_bytes


def copy_tokenizer_sidecars(source_dir: Path, output_dir: Path) -> int:
    copied = 0
    for name in (
        "tokenizer.json",
        "tokenizer.model",
        "tokenizer_config.json",
        "special_tokens_map.json",
        "chat_template.jinja",
        "generation_config.json",
    ):
        src = source_dir / name
        if not src.exists() or not src.is_file():
            continue
        shutil.copy2(src, output_dir / name)
        copied += 1
    return copied


def convert(args: argparse.Namespace) -> ConvertSummary:
    source_dir = args.model_dir.expanduser().resolve()
    output_dir = args.output_dir.expanduser().resolve()
    if not source_dir.exists() or not source_dir.is_dir():
        die(f"Model directory does not exist or is not a directory: {source_dir}")
    if source_dir == output_dir:
        die("Output directory must be different from source model directory.")

    prepare_output_dir(output_dir, args.overwrite)
    tensors, shard_files = scan_source_tensors(source_dir)
    plan_result = build_output_plan(
        tensors,
        num_layers=args.num_hidden_layers,
        num_experts=args.num_experts,
        gate_up_order=args.gate_up_order,
        invert_global_scales=not args.no_invert_global_scales,
        global_scale_policy=args.global_scale_policy,
    )
    if plan_result.missing_groups and not args.allow_missing:
        rendered = "\n".join(f"- {item}" for item in plan_result.missing_groups[:200])
        if len(plan_result.missing_groups) > 200:
            rendered += f"\n- ... {len(plan_result.missing_groups) - 200} more"
        die(
            "Required tensor groups are missing. Pass --allow-missing only if "
            "you intentionally want a partial checkpoint.\n"
            f"{rendered}"
        )

    write_json(
        output_dir / "config.json",
        make_trt_config(args, mlp_only_layers=plan_result.mlp_only_layers),
    )
    output_bytes = write_safetensors(
        output_dir / OUTPUT_SAFETENSORS_NAME,
        plan_result.plan,
        global_scale_policy=args.global_scale_policy,
    )
    sidecars = copy_tokenizer_sidecars(source_dir, output_dir)
    if sidecars:
        plan_result.warnings.append(
            f"Copied {sidecars} tokenizer/generation sidecar file(s)."
        )

    summary = ConvertSummary(
        source_dir=str(source_dir),
        output_dir=str(output_dir),
        safetensors_files=len(shard_files),
        source_tensors=len(tensors),
        output_tensors=len(plan_result.plan),
        output_bytes=output_bytes,
        mlp_only_layers=plan_result.mlp_only_layers,
        moe_layers=plan_result.moe_layers,
        missing_groups=plan_result.missing_groups,
        skipped_tensors=plan_result.skipped_tensors,
        warnings=plan_result.warnings,
    )
    write_json(output_dir / "conversion_summary.json", asdict(summary))
    return summary


def main() -> None:
    args = parse_args()
    summary = convert(args)
    print(json.dumps(asdict(summary), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
