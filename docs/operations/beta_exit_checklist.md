# Beta Exit Checklist

**System:** Headless LLM-Wiki  
**Milestone:** Beta → Production  
**Sign-off Authority:** Control Plane + Verification Plane

---

## Instructions

Each item must be verified and signed off by an authorized operator. All items must show `PASS` before Beta exit is granted. Any `FAIL` must be documented with evidence artifact links and remediation timeline.

---

## 1. Immutability (Spec 01)

| # | Criterion | Verification Method | Status | Sign-Off | Evidence |
|---|-----------|-------------------|--------|----------|----------|
| 1.1 | All blobs stored content-addressed at `objects/sha256/<hash>` | `ls repo/objects/sha256/` — confirm no non-hash filenames | ☐ PASS ☐ FAIL | | |
| 1.2 | SHA-256 hash of every blob matches its storage path | `sha256sum` on each object path vs filename | ☐ PASS ☐ FAIL | | |
| 1.3 | Write-once immutability enforced — no object overwrites | Attempt overwrite; confirm `OSError` / permission denied | ☐ PASS ☐ FAIL | | |
| 1.4 | Manifest chain forms valid Merkle tree from head to genesis | `WikiRebuilder.rebuild()` full crawl returns `ok: true` | ☐ PASS ☐ FAIL | | |
| 1.5 | Sequence numbers monotonically decrease during crawl-back | Verify each hop: `parent.sequence < child.sequence` | ☐ PASS ☐ FAIL | | |
| 1.6 | Genesis hash matches configured pinned value | Confirm `verify_genesis_policy(chain[-1])` passes | ☐ PASS ☐ FAIL | | |
| 1.7 | Atomic deploy via `refs/current` pointer swap | Verify `refs/current` is a symlink/file that atomically flips | ☐ PASS ☐ FAIL | | |
| 1.8 | All manifests use RFC 8785 JCS canonicalization | Run RFC 8785 test vectors against canonicalizer | ☐ PASS ☐ FAIL | | |
| 1.9 | Detached `manifest.json.sig` exists for every manifest | `ls manifests/*/manifest.json.sig` — none missing | ☐ PASS ☐ FAIL | | |

---

## 2. Sandboxing (Spec 02)

| # | Criterion | Verification Method | Status | Sign-Off | Evidence |
|---|-----------|-------------------|--------|----------|----------|
| 2.1 | Source allowlist enforced with explicit domains (no wildcards) | `validate_source()` test with allowlisted + blocked domains | ☐ PASS ☐ FAIL | | |
| 2.2 | Redirect re-validation enforced during fetch | Test with redirect to disallowed domain — must reject | ☐ PASS ☐ FAIL | | |
| 2.3 | MIME validation enforces both declared and sniffed types | Test mismatch scenarios — must reject | ☐ PASS ☐ FAIL | | |
| 2.4 | Size limits enforced (inbound 8 MiB, normalized 16 MiB) | Test with oversized content — must reject | ☐ PASS ☐ FAIL | | |
| 2.5 | Quarantine buffer stages untrusted content before validation | Verify content moves through quarantine → validation gate → raw | ☐ PASS ☐ FAIL | | |
| 2.6 | Parser sandbox runs containerized (non-root, no-network, seccomp) | Inspect container runtime config | ☐ PASS ☐ FAIL | | |
| 2.7 | Parser images are signed and digest-pinned | Verify image signature and digest match | ☐ PASS ☐ FAIL | | |
| 2.8 | CPU/memory/PID/time limits enforced on parser containers | Inspect cgroup/resource limit configuration | ☐ PASS ☐ FAIL | | |

---

## 3. Determinism (Spec 03)

| # | Criterion | Verification Method | Status | Sign-Off | Evidence |
|---|-----------|-------------------|--------|----------|----------|
| 3.1 | AGENT generation uses pinned hyperparameters (temperature=0.0, seed=0) | Inspect `compile_page()` call — confirm deterministic params | ☐ PASS ☐ FAIL | | |
| 3.2 | Environment digest captured (SHA-256 of Python, platform, runtimes) | Verify `CompileResult.reproducibility_envelope` | ☐ PASS ☐ FAIL | | |
| 3.3 | Identical inputs produce identical AGENT output | Run compile twice with same inputs; compare hashes | ☐ PASS ☐ FAIL | | |
| 3.4 | Reproducibility envelope logged per `CompileResult` | Inspect envelope fields: python version, platform, runtime versions | ☐ PASS ☐ FAIL | | |

---

## 4. Ownership (Spec 03)

| # | Criterion | Verification Method | Status | Sign-Off | Evidence |
|---|-----------|-------------------|--------|----------|----------|
| 4.1 | HUMAN blocks preserved byte-for-byte (including whitespace, line endings) | `diff` pre-compile and post-compile HUMAN block content | ☐ PASS ☐ FAIL | | |
| 4.2 | AGENT blocks clearly demarcated with spec-defined markers | Verify marker syntax matches spec tokens (flat, no nesting) | ☐ PASS ☐ FAIL | | |
| 4.3 | `human_override: true` protects full page body from agent rewrite | Test: set override on a page, recompile — content unchanged | ☐ PASS ☐ FAIL | | |
| 4.4 | Ownership markers survive compilation without corruption | Compile page with markers; verify markers intact in output | ☐ PASS ☐ FAIL | | |

---

## 5. Sync Security (Spec 04 / Spec 05)

| # | Criterion | Verification Method | Status | Sign-Off | Evidence |
|---|-----------|-------------------|--------|----------|----------|
| 5.1 | Tamper detection — manifest hash mismatch fails verification | Mutate manifest; verify `WikiRebuilder` rejects | ☐ PASS ☐ FAIL | | |
| 5.2 | Rollback resistance — non-monotonic sequence fails | Inject out-of-order sequence; verify rejection | ☐ PASS ☐ FAIL | | |
| 5.3 | Fork detection — sibling manifests at same sequence fail | Create parallel chain; verify detection | ☐ PASS ☐ FAIL | | |
| 5.4 | Marker corruption — altered ownership markers fail | Mutate HUMAN/AGENT markers; verify detection | ☐ PASS ☐ FAIL | | |
| 5.5 | Non-deterministic rebuild — diverging output detected | Compare two rebuilds of same manifest — must be identical | ☐ PASS ☐ FAIL | | |
| 5.6 | Sandbox escape / resource abuse rejected | Test with malicious parser input; verify container kills | ☐ PASS ☐ FAIL | | |
| 5.7 | CI conformance attestation signed with Ed25519 by permitted key | Verify attestation signature and key_id in CI output | ☐ PASS ☐ FAIL | | |
| 5.8 | Every normative MUST in Specs 01-04 has a mapped control_id in traceability matrix | Run matrix closure verification (`must_statement_count_discovered == must_statement_count_mapped`) | ☐ PASS ☐ FAIL | | |
| 5.9 | Every mapped control has valid signed `PASS` evidence artifact | Verify each evidence artifact signature and `verification_result` | ☐ PASS ☐ FAIL | | |
| 5.10 | SLSA Level 4 provenance verifiable for all admitted artifacts | Run `admit_artifact()` logic — must return `ADMIT` | ☐ PASS ☐ FAIL | | |
| 5.11 | Evidence artifacts retained per 7-year minimum policy | Verify `retain_until` timestamps on all evidence artifacts | ☐ PASS ☐ FAIL | | |
| 5.12 | Three-plane architecture (Data/Control/Verification) enforced | Verify plane isolation: no control-plane operation in data-plane code | ☐ PASS ☐ FAIL | | |

---

## Summary

| Section | Total Items | PASS | FAIL | Sign-Off Date | Sign-Off By |
|---------|-------------|------|------|---------------|-------------|
| 1. Immutability | 9 | | | | |
| 2. Sandboxing | 8 | | | | |
| 3. Determinism | 4 | | | | |
| 4. Ownership | 4 | | | | |
| 5. Sync Security | 12 | | | | |
| **Total** | **37** | | | | |

---

## Sign-Off Declaration

I confirm that all checked items have been verified and meet the required standards. Any items marked FAIL are accompanied by documented remediation plans with associated evidence artifact links.

**Control Plane Authority:** _________________________ **Date:** ____________

**Verification Plane Authority:** _____________________ **Date:** ____________

**Independent Assessor (if applicable):** ______________ **Date:** ____________
