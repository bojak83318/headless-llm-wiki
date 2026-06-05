# Phase 9: TRT-LLM Migration Autopsy

**Status:** Closed (Supported-Model Gap)
**Target:** Gemma-4-26B-A4B-it-NVFP4 via TensorRT-LLM 1.3 on RTX 5090 (SM120)

## The Four-Layer Deadlock
Despite successfully mapping the structural differences of Gemma-4's hybrid MoE layers to a `Qwen3MoeForCausalLM` TRT-LLM proxy, engine compilation is blocked by a rigid toolchain gap in the NVFP4 pipeline:

1. **No MoE in GemmaForCausalLM:** TRT-LLM 1.3's native Gemma implementation lacks expert support.
2. **HfWeightMapper NVFP4 Blindness:** The `_torch` backend PyTorch converter cannot ingest HF-formatted NVFP4 weights (`weight_packed`, `input_global_scale`). It strictly requires standard FP16/BF16 dense weights.
3. **Interleaved NVFP4 Block Layout:** To bypass the PyTorch backend, a Native TRT-LLM Checkpoint must be built. However, TRT-LLM 1.3 explicitly expects NVFP4 weights to be pre-packed into a proprietary `weights_block_scaling_factor_interleaved` format. This packing can only be performed by `nvidia-modelopt`.
4. **ModelOpt 3D Expert Skip:** `nvidia-modelopt` currently lacks support for Gemma-4 MoE and silently drops the fused expert tensors, making it impossible to produce the interleaved format required by TRT-LLM.

**Conclusion:** The deadlock resides below the Python orchestration layer. TRT-LLM 1.3 does not natively support Gemma-4 MoE NVFP4 compilation.

## Preserved Assets
The structural mapping scripts (Gemma-4 HF to Qwen3 TRT-LLM Native proxy) have been archived in `Phase9_TRTLLM_Artifacts/`. They contain exact logic for handling Gemma-4's Shared Experts, dense/MoE layer ambiguity, and K=V attention pooling. This logic is highly reusable for future engine integrations or when TRT-LLM adds upstream support.