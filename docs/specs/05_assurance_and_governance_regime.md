# Assurance and Governance Regime Specification
**Status:** Final / Stable  
**Version:** 1.0.0  
**Audience:** Storage, indexing, deployment, verification, compliance, and audit implementers  
**Normative Language:** The key words MUST, MUST NOT, SHOULD, MAY are to be interpreted as in RFC 2119.

---

## 1. Evidence Attestation Schema

All normative controls declared with `MUST` in Specifications 01-04 MUST be evidenced through signed machine-readable artifacts.

### 1.1 Evidence Artifact Requirements

1. Each control evidence artifact MUST be emitted as JSON using the schema in Section 1.2.
2. Each artifact MUST contain exactly one `control_id` that points to one normative requirement.
3. Each artifact MUST be signed by the control-plane identity using a detached or envelope signature with Ed25519.
4. The control-plane identity key material MUST be managed under the same hard trust model used by production verification policy.
5. Evidence artifacts and signatures MUST be retained for 7 years minimum from `evidence_timestamp`.
6. Evidence retention storage MUST be immutable, append-only, and independently replicated across at least two failure domains.
7. Any unsigned, unverifiable, expired, or missing evidence artifact MUST be treated as non-conformant.

### 1.2 Evidence JSON Schema (Normative)

```json
{
  "schema_version": "1.0.0",
  "evidence_id": "evid-2026-05-13-000001",
  "control_id": "SPEC01-4.1-REQ-001",
  "source_spec": "01_immutability.md",
  "source_section": "4.1",
  "normative_keyword": "MUST",
  "requirement_text_hash": {
    "algo": "sha256",
    "hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  },
  "test_case_id": "TC-SPEC01-4.1-001",
  "verification_result": "PASS",
  "verification_timestamp": "2026-05-13T12:00:00Z",
  "evidence_timestamp": "2026-05-13T12:00:00Z",
  "build_identity": {
    "builder_id": "control-plane-prod",
    "workflow_ref": "ci/prod/verifier.yml@refs/heads/main",
    "run_id": "run-123456",
    "source_repo": "https://example.org/repo.git",
    "source_commit": "1111111111111111111111111111111111111111"
  },
  "artifact_bindings": [
    {
      "artifact_type": "manifest",
      "algo": "sha256",
      "hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    }
  ],
  "attestation": {
    "signature_algorithm": "Ed25519",
    "key_id": "control-plane-key-01",
    "signature": "base64-signature-over-canonical-evidence-json"
  },
  "retention": {
    "retain_until": "2033-05-13T12:00:00Z",
    "policy_id": "RET-7Y-IMMUTABLE-01"
  }
}
```

### 1.3 Evidence Verification Logic

Verifiers MUST, for each evidence artifact:

1. Canonicalize JSON using RFC 8785.
2. Verify `attestation.signature` against trusted control-plane public key for `key_id`.
3. Verify `requirement_text_hash` equals hash of the exact normative statement under `control_id`.
4. Verify `test_case_id` exists in approved machine-verification catalog.
5. Verify `verification_result == PASS`.
6. Verify each `artifact_bindings[*].hash` exists and matches admitted artifacts.
7. Verify `retain_until >= evidence_timestamp + 7 years`.

---

## 2. Control Traceability Matrix

This section defines the mandatory closed-loop mapping from requirement -> evidence -> machine test for Specifications 01-04.

### 2.1 Matrix Requirements

1. The regime MUST maintain `control_traceability_matrix.json` as the authoritative mapping inventory.
2. The matrix MUST include every `MUST` statement from:
- `01_immutability.md`
- `02_security_boundaries.md`
- `03_ownership_policy.md`
- `04_verifier_conformance.md`
3. Each matrix row MUST include: `control_id`, `spec_file`, `section`, `requirement_text_hash`, `evidence_id`, `test_case_id`, and `status`.
4. Each matrix row MUST reference exactly one evidence artifact and exactly one machine-verification test case.
5. A matrix with any missing mapping, duplicate `control_id`, missing `evidence_id`, missing `test_case_id`, or non-`PASS` status MUST fail compliance.

### 2.2 Matrix JSON Format (Normative)

```json
{
  "schema_version": "1.0.0",
  "generated_at": "2026-05-13T12:10:00Z",
  "source_specs": [
    "01_immutability.md",
    "02_security_boundaries.md",
    "03_ownership_policy.md",
    "04_verifier_conformance.md"
  ],
  "must_statement_count_discovered": 0,
  "must_statement_count_mapped": 0,
  "rows": [
    {
      "control_id": "SPEC01-4.1-REQ-001",
      "spec_file": "01_immutability.md",
      "section": "4.1",
      "requirement_text_hash": {
        "algo": "sha256",
        "hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      },
      "evidence_id": "evid-2026-05-13-000001",
      "test_case_id": "TC-SPEC01-4.1-001",
      "status": "PASS"
    }
  ]
}
```

### 2.3 Matrix Closure Verification

A conformance verifier MUST execute the following logic:

1. Parse all four source specs and extract every normative `MUST` statement with deterministic section anchoring.
2. Assign deterministic `control_id` values using `SPEC<nn>-<section>-REQ-<index>`.
3. Assert `must_statement_count_discovered == must_statement_count_mapped`.
4. Assert every discovered `control_id` appears exactly once in `rows`.
5. Assert every row points to an evidence artifact with valid signature and `PASS` result.
6. Assert every row points to an executable machine test case that passed in the bound build.
7. Fail closed if any assertion fails.

---

## 3. Assessor Independence & Remediation

### 3.1 Independence Criteria (Annual)

1. An independent annual assessor MUST be used for governance, security, and conformance review.
2. The assessor competence and impartiality controls MUST be equivalent to ISO/IEC 17021 and ISO/IEC 17025 independence expectations.
3. Assessors MUST have no operational responsibility for the system under assessment.
4. Assessors MUST have no financial, managerial, or reporting-line dependency that could impair impartiality.
5. Assessors MUST disclose all conflicts of interest before engagement and at report issuance.
6. Any identified conflict that compromises independence MUST disqualify the assessor.

### 3.2 Remediation SLA and Enforcement

1. Any finding classified as `High` MUST be remediated within 24 hours of report issuance timestamp.
2. Remediation closure MUST include signed evidence artifact(s) proving corrective controls are active.
3. The control-plane MUST block artifact admission or publication while unresolved `High` findings exceed the 24-hour window.
4. The regime MUST preserve full remediation timeline evidence (detection, triage, fix, validation, closure).
5. Failure to meet the 24-hour `High` remediation SLA MUST be treated as a critical compliance breach.

---

## 4. Automated SLSA L4 Enforcement

### 4.1 Admission Gate Requirements

1. Every admitted artifact MUST have verifiable SLSA Level 4 provenance.
2. Provenance MUST be cryptographically signed by an approved provenance signer identity.
3. Verifiers MUST validate provenance signature before evaluating artifact eligibility.
4. Verifiers MUST validate build identity binding between provenance, source, and produced artifact digest.
5. Verifiers MUST validate non-falsifiability guarantees, including tamper-evident, immutable provenance linkage and builder isolation assurances consistent with SLSA L4.
6. Any missing or unverifiable SLSA L4 property MUST cause immediate admission rejection.

### 4.2 Machine Verification Logic (Normative)

```text
function admit_artifact(artifact, provenance, trusted_signers, policy):
    assert artifact.digest != null
    assert provenance.level == "SLSA_4"

    # 1) Signature verification
    assert verify_signature(provenance.envelope, trusted_signers) == true

    # 2) Build-identity verification
    assert provenance.subject.digest == artifact.digest
    assert provenance.builder.id in policy.allowed_builders
    assert provenance.buildType in policy.allowed_build_types
    assert provenance.invocation.source.repo == artifact.source_repo
    assert provenance.invocation.source.commit == artifact.source_commit

    # 3) Non-falsifiability verification
    assert provenance.is_tamper_evident == true
    assert provenance.is_immutable_reference == true
    assert provenance.is_hermetic_or_policy_equivalent == true
    assert provenance.has_complete_dependency_materials == true
    assert provenance.reproducibility_claim_verified == true

    return ADMIT
```

If any assertion fails, verifiers MUST return `REJECT` and MUST NOT admit, publish, or execute the artifact.

---

## 5. Regime Closure Verification

The assurance and governance regime is conformant only when all of the following are true:

1. Every `MUST` in Specs 01-04 is mapped in the traceability matrix.
2. Every mapped control has a valid signed evidence artifact.
3. Every mapped control is backed by a passing machine-verification test case.
4. Independent annual assessment is current and meets Section 3 criteria.
5. No unresolved `High` finding exceeds 24 hours.
6. All admitted artifacts pass automated SLSA L4 enforcement in Section 4.

If any condition fails, the regime MUST be declared open/non-conformant and the system MUST fail closed for production admission.
