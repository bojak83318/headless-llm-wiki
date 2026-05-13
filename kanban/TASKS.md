# LLM-Wiki Implementation Kanban (Spec 01-05 Aligned)

## Gate Rule (Mandatory)
No implementation task may move to `IN PROGRESS` unless all prerequisite controls for its Epic are mapped in the control traceability matrix with deterministic `control_id` assignments, executable test case IDs, and signed evidence plan entries. No task may move to `DONE` unless required tests pass and signed evidence is attached and verifiable.

## EPIC-CAS-MANIFEST
- Status: TODO
- Objective: Implement immutable CAS storage and append-only manifest chain.
- Tasks:
  - [ ] Implement `objects/sha256/<hash>` write-once storage with immutable permissions.
  - [ ] Implement manifest snapshot schema and parent hash chaining.
  - [ ] Implement atomic publish pointers (`refs/current`, `refs/previous`).
  - [ ] Add verifier checks for missing objects, hash mismatch, and chain break.

## EPIC-INGESTION-BOUNDARIES
- Status: TODO
- Objective: Enforce Spec 02 trust boundaries and parser sandbox controls.
- Tasks:
  - [ ] Implement domain allowlist (no wildcards) with redirect re-validation.
  - [ ] Implement MIME dual-validation (header + sniffed) with mismatch reject.
  - [ ] Enforce file-size and expansion-ratio limits during ingest and parse.
  - [ ] Run parsers in non-root, no-network, read-only-rootfs sandbox with seccomp allowlist.
  - [ ] Enforce signed and digest-pinned parser image policy.

## EPIC-OWNERSHIP-DETERMINISM
- Status: TODO
- Objective: Enforce ownership markers and deterministic AGENT output generation.
- Tasks:
  - [ ] Implement strict ownership marker parser (flat-only, no nesting).
  - [ ] Preserve HUMAN blocks byte-for-byte in merge output.
  - [ ] Enforce `human_override: true` full-page protection behavior.
  - [ ] Pin model/runtime/toolchain envelope and deterministic inference settings.
  - [ ] Add deterministic rebuild equivalence tests for AGENT blocks.

## EPIC-RFC8785-ED25519-TRUST
- Status: TODO
- Objective: Enforce canonicalization and signature trust policy.
- Tasks:
  - [ ] Implement RFC 8785 canonicalization path for all signed/hashed JSON.
  - [ ] Pass RFC 8785/JCS conformance vectors in CI.
  - [ ] Enforce Ed25519-only verification in production `v1`.
  - [ ] Enforce hard-coded permitted key IDs and pinned genesis trust model.
  - [ ] Reject all non-Ed25519 or unknown-key signatures.

## EPIC-VERIFIER-CONFORMANCE
- Status: TODO
- Objective: Deliver complete Spec 04 verifier conformance suite.
- Tasks:
  - [ ] Implement tamper-case tests for blobs/manifests/signatures.
  - [ ] Implement rollback/fork attack tests and rejection logic.
  - [ ] Implement marker corruption and structure-failure tests.
  - [ ] Implement sandbox escape and resource-exhaustion tests.
  - [ ] Emit signed CI conformance attestation bound to build digest.

## EPIC-GOVERNANCE-EVIDENCE-7Y
- Status: TODO
- Objective: Implement Spec 05 closed-loop governance and retention.
- Tasks:
  - [ ] Generate control traceability matrix covering every MUST in Specs 01-04.
  - [ ] Emit one signed evidence artifact per control_id with PASS/FAIL status.
  - [ ] Verify requirement text hashes and test case mappings.
  - [ ] Enforce 7-year minimum evidence retention (`retain_until`).
  - [ ] Enforce immutable, append-only, dual-failure-domain evidence storage.
  - [ ] Enforce 24-hour SLA handling for High findings with signed remediation evidence.

## EPIC-SLSA-L4-ADMISSION
- Status: TODO
- Objective: Block admission unless SLSA Level 4 provenance is verifiably complete.
- Tasks:
  - [ ] Verify provenance signature using approved signers.
  - [ ] Verify artifact digest binding to provenance subject.
  - [ ] Verify builder identity, build type, source repo/commit binding.
  - [ ] Verify non-falsifiability properties required by policy.
  - [ ] Enforce fail-closed reject path on any missing/unverifiable SLSA L4 property.

## Implementation Sequence
1. EPIC-CAS-MANIFEST
2. EPIC-INGESTION-BOUNDARIES
3. EPIC-OWNERSHIP-DETERMINISM
4. EPIC-RFC8785-ED25519-TRUST
5. EPIC-VERIFIER-CONFORMANCE
6. EPIC-GOVERNANCE-EVIDENCE-7Y
7. EPIC-SLSA-L4-ADMISSION
