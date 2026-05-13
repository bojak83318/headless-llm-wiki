# Verifier Conformance Test Suite Specification
**Status:** Final / Stable  
**Version:** 1.0.0  
**Audience:** Storage, indexing, deployment, and verification implementers  
**Normative Language:** The key words MUST, MUST NOT, SHOULD, MAY are to be interpreted as in RFC 2119.

---

## Purpose
Define the required verifier conformance suite so implementations are proven to fail closed under integrity, history, determinism, and sandbox-boundary attacks.

## 1. Conformance Requirement
Any verifier implementation claiming compliance with this specification MUST pass all required tests in this document.

## 2. Required Test Categories

### 2.1 Tamper Cases (MUST)
The suite MUST include artifact and manifest tamper tests where any post-signing byte mutation is introduced.

Required assertions:
1. Modified blob bytes with unchanged hash reference MUST fail verification.
2. Modified manifest bytes with stale signature MUST fail verification.
3. Modified `manifest.json.sig` payload fields or signature bytes MUST fail verification.
4. Missing object file referenced by manifest MUST fail verification.

### 2.2 Rollback Attack Cases (MUST)
The suite MUST include rollback scenarios that attempt to move `refs/current` to an older, previously valid manifest.

Required assertions:
1. Verifier MUST detect rollback when monotonic sequence/trust policy forbids regression.
2. If pinned genesis and sequence policy are enabled, older-but-valid chains that violate active policy MUST be rejected.
3. Any parent-link rewrite that preserves signature validity only on a forked older chain MUST be rejected when it violates configured chain continuity policy.

### 2.3 Marker Corruption Cases (MUST)
The suite MUST validate ownership-marker integrity failures.

Required assertions:
1. Missing marker end tag for a protected block MUST fail compile/verify.
2. Mismatched marker `id` between START/END MUST fail compile/verify.
3. Overlapping or duplicate ownership marker ids MUST fail compile/verify.
4. Any byte-level mutation of HUMAN-owned block content during rebuild MUST fail conformance.

### 2.4 Non-Deterministic Rebuild Detection (MUST)
The suite MUST prove deterministic rebuild behavior for identical inputs.

Required assertions:
1. Two rebuild runs with identical inputs MUST produce byte-identical AGENT-owned output.
2. Injecting non-deterministic fields (timestamps, randomized ordering, stochastic model settings) MUST be detected and fail conformance.
3. Verifier MUST report deterministic mismatch with actionable failure reason.

### 2.5 Sandbox Escape Attempt Cases (MUST)
The suite MUST include parser sandbox escape simulations.

Required assertions:
1. Attempts to write outside allowed output scope (path traversal, symlink, hardlink/device node tricks) MUST be rejected.
2. Attempts to use blocked syscalls/capabilities MUST be denied by sandbox policy.
3. Attempts to access network from sandboxed parser MUST fail.
4. Resource exhaustion attempts (CPU/memory/PID/time limit breach) MUST terminate safely and return structured failure.

## 3. Test Execution Requirements
1. Tests MUST run in CI for every change affecting verifier, manifest validation, merge policy, or sandbox profile.
2. Conformance status MUST be binary: pass only when all MUST tests pass.
3. Any skipped required test MUST be treated as failure.
4. Test logs MUST include case id, policy violated, and failing artifact identifier.

## 4. Required Test Depth and Matrix
1. The suite MUST include one positive control and one negative control for each required category in Section 2; this is the absolute minimum floor and is not sufficient for conformance by itself.
2. Comprehensive coverage is REQUIRED: implementations MUST include additional edge-case and adversarial permutations per category, including malformed structures, boundary limits, and policy-interaction scenarios.
3. Marker-corruption coverage MUST verify that ALL nesting attempts fail validation.
4. Marker/structure validation MUST include max-recursion-depth tests that hit boundary conditions (exact limit, limit-1, and limit+1) and MUST fail closed on depth overflow.
5. Multi-actor signing conflict coverage MUST include scenarios with signature-set ordering/permutation changes and MUST enforce the Section 7.2 Zero-Trust Policy from `01_immutability.md` exactly: No grace windows, no identity allowlists, only hard-coded Key ID verification.
6. Chain/history coverage MUST include non-trivial depth (not only 1-hop parent links), including multi-hop rollback/fork attempts and mixed valid/invalid ancestor segments.
7. Determinism coverage MUST include repeated-run tests beyond two runs and environment-variation checks (for example process order/permutation) to prove output stability under equivalent inputs.
8. Implementations MUST document and version their conformance case inventory so newly added edge cases cannot be silently dropped.

## 5. Compliance Output
A conformant implementation MUST produce a signed CI attestation for the conformance report. The attestation MUST use ONLY the Ed25519 algorithm and MUST be signed by a hard-coded permitted Key ID. The attestation MUST be cryptographically bound to the build digest. Verifiers MUST reject artifacts lacking a valid, signed conformance attestation that meets these exact crypto/key constraints.

## 6. Independent Verification & Audit
1. A conformant implementation MUST undergo an independent security audit at least annually.
2. A conformant implementation MUST undergo formal verification of the verifier core logic at least annually and after material logic changes.
3. Audit and formal-verification outputs MUST be signed by the responsible independent assessor(s).
4. Signed audit outputs MUST be cryptographically bound to the exact implementation version/build identifier evaluated.
5. Implementations MUST retain auditable evidence of these signed, version-bound reports and make them available to governance review.
