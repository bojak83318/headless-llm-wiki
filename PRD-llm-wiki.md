# PRD: Headless LLM-Wiki (Spec-Aligned)

## 1. Document Control
- Status: Final draft aligned to Specifications 01-05.
- Effective date: 2026-05-13.
- Scope: Headless, CLI-first LLM-Wiki pipeline with immutable artifacts, fail-closed verification, and production governance evidence.

## 2. Product Goal
Build a deterministic, tamper-evident, and governable LLM-Wiki system that ingests approved external content, compiles pages with strict ownership preservation, and publishes only artifacts that pass cryptographic, conformance, and SLSA Level 4 admission controls.

## 3. Architecture: 3-Plane Model

### 3.1 Data Plane
- Responsibilities:
  - Fetch and parse untrusted sources under sandbox policy.
  - Persist immutable blobs at `objects/sha256/<64-lowercase-hex>`.
  - Build and store manifest snapshots and chain links.
  - Compile AGENT-owned content deterministically and preserve HUMAN blocks byte-for-byte.
  - Stage and atomically publish by pointer swap (`refs/current`, optional `refs/previous`).
- Hard constraints:
  - Append-only object semantics.
  - No in-place mutation of objects/manifests.
  - Validation-gate-only writes to trusted raw/published layers.

### 3.2 Control Plane
- Responsibilities:
  - Define and enforce policy: allowlists, schema, key policy, admission gates.
  - Produce signed evidence artifacts for every normative MUST from Specs 01-04.
  - Maintain control traceability matrix and remediation state.
  - Enforce release gating and fail-closed behavior.
- Hard constraints:
  - Evidence/control attestations use Ed25519.
  - No policy mode that degrades to warning-only for production admission.

### 3.3 Verification Plane
- Responsibilities:
  - Verify manifests, signatures, chain continuity, and rollback/fork resistance.
  - Verify ownership-marker integrity and deterministic rebuild equivalence.
  - Verify closed-loop evidence (requirement -> test -> evidence).
  - Enforce SLSA Level 4 provenance admission requirements.
- Hard constraints:
  - Any missing, unverifiable, malformed, or out-of-policy signal is immediate reject.
  - Admission result is binary: `ADMIT` or `REJECT` (no soft pass).

## 4. Normative Product Requirements

### 4.1 Immutability, CAS, and Manifest Chain (Spec 01)
- Objects MUST be stored content-addressed under SHA-256 using immutable write-once semantics.
- Manifests MUST represent complete publication snapshots with parent hash chaining.
- Manifest hash MUST be `sha256(canonical_manifest_bytes)`.
- Deployment MUST be atomic and recoverable (current/previous pointer model).

### 4.2 Canonicalization (RFC 8785)
- JSON canonicalization for all signed/hashed JSON artifacts MUST be RFC 8785 (JCS) exactly.
- Alternate, custom, or “equivalent profile” canonicalizers are forbidden.
- Canonicalization conformance against published RFC 8785/JCS test vectors is mandatory.
- Any canonicalization mismatch MUST fail signing/verification.

### 4.3 Signature and Trust Policy (Ed25519)
- Production `v1` signature algorithm is Ed25519 only.
- Verifiers MUST reject all non-Ed25519 algorithms with zero exceptions.
- Root of trust is fixed to:
  - pinned genesis hash, and
  - hard-coded permitted Ed25519 key IDs.
- Algorithm agility for production verification is explicitly disallowed in `v1`.

### 4.4 Ingestion Security Boundaries (Spec 02)
- Untrusted ingestion MUST traverse explicit boundaries: source -> fetcher -> quarantine -> parser sandbox -> validation gate -> raw.
- Domain allowlist MUST be explicit (no wildcards), with redirect re-validation.
- MIME allowlist enforcement MUST use both declared and sniffed types; mismatch rejects.
- Parsers MUST run containerized and isolated:
  - non-root, read-only rootfs, no network,
  - dropped capabilities,
  - strict seccomp allowlist,
  - CPU/memory/PID/time limits,
  - signed and digest-pinned parser images.

### 4.5 Ownership and Deterministic Recompile (Spec 03)
- Marker syntax MUST follow spec-defined tokens and flat structure (no nesting).
- HUMAN blocks MUST be preserved byte-for-byte, including whitespace and line endings.
- AGENT blocks MUST be reproducible for identical inputs with pinned model/runtime/toolchain envelope and deterministic generation controls.
- `human_override: true` protects full page body from agent rewrite.

### 4.6 Verifier Conformance (Spec 04)
- Required conformance categories:
  - tamper detection,
  - rollback/fork resistance,
  - marker corruption detection,
  - non-deterministic rebuild detection,
  - sandbox escape/resource-abuse rejection.
- CI conformance attestation MUST be signed with Ed25519 by permitted key ID and bound to build digest.

### 4.7 Assurance and Governance (Spec 05)
- Every normative MUST from Specs 01-04 MUST map to:
  - deterministic `control_id`,
  - machine test case,
  - signed evidence artifact,
  - PASS status in control traceability matrix.
- Evidence artifacts and signatures MUST be retained for a minimum of 7 years from `evidence_timestamp`.
- Retention storage MUST be immutable, append-only, and independently replicated across at least two failure domains.
- Any missing/invalid/unverifiable/non-PASS evidence is non-conformant.

### 4.8 SLSA Level 4 Admission
- All admitted artifacts MUST present verifiable SLSA Level 4 provenance.
- Provenance signature, subject digest binding, builder identity, and non-falsifiability properties MUST verify before admission.
- Any missing or unverifiable SLSA L4 property causes immediate rejection.

## 5. Contradiction Resolutions (Now Enforced)
- Resolved: “3-tier pipeline” ambiguity -> system model is formally 3-plane (Data/Control/Verification), with ingestion/compile/sync treated as Data Plane workflow steps.
- Resolved: “canonical JSON profile” ambiguity -> RFC 8785 only.
- Resolved: “crypto agility allowed in production” ambiguity -> Ed25519-only for `v1`; non-Ed25519 rejected.
- Resolved: “best-effort provenance” ambiguity -> SLSA L4 is mandatory admission gate.
- Resolved: “short-term log retention” ambiguity -> evidence retention fixed to 7 years minimum with immutable replicated storage.
- Resolved: “partial governance acceptable” ambiguity -> closed-loop requirement-test-evidence mapping is mandatory and fail-closed.

## 6. Release Gate (Production)
A release is production-eligible only if all conditions are true:
- CAS/manifests/signatures/chain verification pass.
- Ingestion boundary controls pass with no policy exceptions.
- Ownership and deterministic rebuild checks pass.
- Verifier conformance suite fully passes and signed attestation is valid.
- Control traceability matrix is complete and all rows are PASS with valid signed evidence.
- SLSA Level 4 admission checks pass for all artifacts.

Failure of any single gate blocks release.

## 7. Out of Scope (v1)
- Multi-algorithm verification in production.
- Non-deterministic generation modes for AGENT-owned content.
- Runtime policy bypasses, temporary waivers, or grace windows for failed mandatory controls.

## 8. Success Criteria
- Zero successful tamper/rollback admissions under conformance test suite.
- Deterministic rebuild reproducibility for AGENT-owned outputs under identical inputs.
- 100% MUST-control closure in traceability matrix.
- 100% production admissions include valid SLSA Level 4 provenance and required Ed25519 attestations.
- 100% evidence artifacts meet 7-year retention policy requirements.
